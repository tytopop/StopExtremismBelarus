from flask import Blueprint, request, render_template, redirect, url_for
from telethon import TelegramClient
from telethon.sessions import StringSession
from telethon.errors import SessionPasswordNeededError
import asyncio
import json
import os
import re
import secrets
import time
import traceback
from dotenv import load_dotenv
from utils.crypto import encrypt_session, encrypt_field
from utils.security import (
    DELETE_SALT,
    REGISTRATION_SALT,
    RateLimiter,
    read_user_token,
)
from db.database import DB_PATH
from utils.logger import main_logger
from telegram import Bot

load_dotenv()
bp = Blueprint('main', __name__)

VIOLATIONS_FILE = "downloads/user_violations.json"
PENDING_TTL_SECONDS = 10 * 60

setup_limiter = RateLimiter(limit=6, window_seconds=10 * 60)
verify_limiter = RateLimiter(limit=10, window_seconds=10 * 60)
code_limiter = RateLimiter(limit=2, window_seconds=60)

# Данные незавершённой регистрации живут только на сервере.
# В HTML уходит лишь случайный pid, а не api_hash/temp_session.
_pending: dict[str, dict] = {}


def _client_ip() -> str:
    return request.remote_addr or "unknown"


def _purge_pending():
    now = time.time()
    for pid in [p for p, data in _pending.items() if data["expires"] < now]:
        _pending.pop(pid, None)


def _put_pending(data: dict) -> str:
    _purge_pending()
    pid = secrets.token_urlsafe(24)
    _pending[pid] = {**data, "expires": time.time() + PENDING_TTL_SECONDS}
    return pid


def _get_pending(pid: str) -> dict | None:
    _purge_pending()
    return _pending.get(pid or "")


def _bot_name() -> str:
    return os.getenv("TELEGRAM_BOT_NAME", "StopExtremismBot").lstrip("@")


def _template_context(extra: dict = None) -> dict:
    name = _bot_name()
    ctx = {
        "bot_name": name,
        "bot_url": f"https://t.me/{name}",
        "prefill_user_id": "",
    }
    if extra:
        ctx.update(extra)
    return ctx


@bp.context_processor
def inject_globals():
    return _template_context()


def get_db_connection():
    import sqlite3
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _valid_api_hash(value: str) -> bool:
    return bool(re.fullmatch(r"[0-9a-fA-F]{32}", value or ""))


def _valid_phone(value: str) -> bool:
    return bool(re.fullmatch(r"\+\d{8,15}", value or ""))


def _save_user(user_id: int, api_id: int, api_hash: str, session_str: str, phone: str):
    conn = get_db_connection()
    conn.execute(
        "INSERT OR REPLACE INTO users (user_id, api_id, api_hash, session_data, phone) VALUES (?, ?, ?, ?, ?)",
        (user_id, api_id, encrypt_field(api_hash), encrypt_session(session_str), encrypt_field(phone)),
    )
    conn.commit()
    conn.close()


async def send_user_message(user_id: int, text: str):
    try:
        bot = Bot(token=os.getenv("BOT_TOKEN"))
        await bot.send_message(chat_id=user_id, text=text)
    except Exception as e:
        main_logger.error(f"Ошибка отправки сообщения пользователю {user_id}: {e}")


def run_async(coro):
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        return loop.run_until_complete(coro)
    finally:
        try:
            loop.close()
        except Exception:
            pass


def _error_page(text: str, status: int = 400):
    return f"<h2>❌ {text}</h2><br><a href='/'>← Назад</a>", status


# ================== ROUTES ==================

@bp.route('/')
def index():
    token = request.args.get("t", "").strip()
    user_id = read_user_token(token, REGISTRATION_SALT)
    return render_template(
        "index.html",
        **_template_context({
            "reg_token": token if user_id else "",
            "prefill_user_id": str(user_id or ""),
            "reg_error": user_id is None,
        }),
    )


@bp.route('/setup', methods=['POST'])
def setup():
    try:
        api_id = int(request.form.get('api_id', ''))
    except (TypeError, ValueError):
        return _error_page("Проверьте данные — API ID должен быть числом.")

    api_hash = (request.form.get('api_hash') or '').strip()
    phone = (request.form.get('phone') or '').replace(' ', '')

    if not (0 < api_id < 10**10) or not _valid_api_hash(api_hash):
        return _error_page("Проверьте API ID и API Hash (32 символа).")
    if not _valid_phone(phone):
        return _error_page("Телефон укажите в формате +375291234567.")

    # Личность определяет подписанный ботом токен, а не поле формы.
    user_id = read_user_token(request.form.get('t', ''), REGISTRATION_SALT)
    if not user_id:
        return _error_page("Ссылка устарела. Откройте бота и нажмите /start.")

    if not setup_limiter.allow(_client_ip()):
        return _error_page("Слишком много попыток. Повторите через 10 минут.", 429)
    if not code_limiter.allow(phone):
        return _error_page("Код уже отправляли. Подождите минуту.", 429)

    async def do_setup():
        client = TelegramClient(StringSession(), api_id, api_hash)
        await client.connect()
        try:
            if not await client.is_user_authorized():
                sent_code = await client.send_code_request(phone)
                temp_session = client.session.save()
                await client.disconnect()
                pid = _put_pending({
                    "user_id": user_id,
                    "api_id": api_id,
                    "api_hash": api_hash,
                    "phone": phone,
                    "phone_code_hash": sent_code.phone_code_hash,
                    "temp_session": temp_session,
                    "code": "",
                })
                return render_template('verify.html', pid=pid, phone=phone)

            session_str = client.session.save()
        finally:
            if client.is_connected():
                await client.disconnect()

        _save_user(user_id, api_id, api_hash, session_str, phone)
        await send_user_message(user_id, "✅ Ваш аккаунт подключён к системе мониторинга!")
        return redirect(url_for('main.success_page'))

    try:
        return run_async(do_setup())
    except Exception as e:
        main_logger.error(f"Ошибка в /setup: {e}")
        traceback.print_exc()
        return _error_page("Не удалось подключиться. Проверьте данные и попробуйте снова.", 500)


@bp.route('/verify', methods=['POST'])
def verify():
    if not verify_limiter.allow(_client_ip()):
        return _error_page("Слишком много попыток. Повторите через 10 минут.", 429)

    pid = (request.form.get('pid') or '').strip()
    pending = _get_pending(pid)
    if not pending:
        return _error_page("Сессия подтверждения истекла. Начните регистрацию заново.")

    code = (request.form.get('code') or '').strip()
    password = request.form.get('password')

    async def do_verify():
        client = TelegramClient(
            StringSession(pending['temp_session']),
            pending['api_id'],
            pending['api_hash'],
        )
        await client.connect()
        try:
            if password:
                await client.sign_in(password=password)
            else:
                await client.sign_in(
                    phone=pending['phone'],
                    code=code,
                    phone_code_hash=pending['phone_code_hash'],
                )
            session_str = client.session.save()
        finally:
            if client.is_connected():
                await client.disconnect()

        _save_user(
            pending['user_id'],
            pending['api_id'],
            pending['api_hash'],
            session_str,
            pending['phone'],
        )
        _pending.pop(pid, None)
        await send_user_message(pending['user_id'], "✅ Ваш аккаунт подключён к системе мониторинга!")
        return redirect(url_for('main.success_page'))

    try:
        return run_async(do_verify())
    except SessionPasswordNeededError:
        pending['code'] = code
        return render_template('password.html', pid=pid)
    except Exception as e:
        main_logger.error(f"Ошибка в /verify: {e}")
        traceback.print_exc()
        return _error_page("Код не подошёл. Проверьте и попробуйте снова.", 400)


@bp.route('/success')
def success_page():
    return render_template('success.html')


@bp.route('/delete', methods=['GET', 'POST'])
def delete():
    token = request.values.get('t', '').strip()
    user_id = read_user_token(token, DELETE_SALT)

    if request.method == 'POST':
        if not user_id:
            return _error_page("Ссылка устарела. Откройте бота и нажмите /start.")
        conn = get_db_connection()
        conn.execute("DELETE FROM users WHERE user_id = ?", (user_id,))
        conn.commit()
        conn.close()
        _purge_violations(user_id)
        return "<h2>✅ Ваш аккаунт удалён из системы.</h2><br><a href='/'>На главную</a>"

    return render_template(
        'delete.html',
        delete_token=token if user_id else "",
        prefill_user_id=str(user_id or ""),
        reg_error=user_id is None,
    )


def _purge_violations(user_id: int):
    try:
        with open(VIOLATIONS_FILE, 'r', encoding='utf-8') as f:
            data = json.load(f)
        if data.pop(str(user_id), None) is not None:
            with open(VIOLATIONS_FILE, 'w', encoding='utf-8') as f:
                json.dump(data, f, indent=2)
    except (FileNotFoundError, ValueError):
        pass
