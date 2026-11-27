"""
Мониторинг сообщений зарегистрированных пользователей по словам-триггерам.
"""
import asyncio
import time
from datetime import datetime

from dotenv import load_dotenv
from telethon import TelegramClient, events
from telethon.tl.types import Channel, Chat, User
from db.database import get_registered_users, get_all_trigger_words
from core.alert_delivery import send_staff_alert
from core.roles import ALERT_TRIGGER
from core.trigger_matching import find_matching_triggers
from core.telethon_pool import (
    disconnect_user,
    get_pooled_client,
    get_user_client,
    set_keep_alive,
)
from utils.logger import monitor_logger

load_dotenv()

_active_clients: dict[int, TelegramClient] = {}
_client_tasks: dict[int, asyncio.Task] = {}
_triggers_cache: list[str] = []
_triggers_cache_time: float = 0
TRIGGERS_CACHE_TTL = 60

_recent_alerts: dict[tuple[int, int], float] = {}
ALERT_DEDUP_SECONDS = 120

_owner_enabled = False


def enable_owner() -> None:
    """Слушатели живут только в процессе worker: одну Telethon-сессию
    нельзя одновременно держать в боте и worker."""
    global _owner_enabled
    _owner_enabled = True


async def _load_triggers() -> list[str]:
    global _triggers_cache, _triggers_cache_time
    now = time.time()
    if now - _triggers_cache_time > TRIGGERS_CACHE_TTL:
        _triggers_cache = await get_all_trigger_words()
        _triggers_cache_time = now
    return _triggers_cache


def _cleanup_dedup_cache():
    now = time.time()
    expired = [k for k, t in _recent_alerts.items() if now - t > ALERT_DEDUP_SECONDS]
    for k in expired:
        del _recent_alerts[k]


def _escape_html(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _build_chat_context(chat, event) -> dict:
    """Куда ушло сообщение: личка, группа, канал, ссылки и ID."""
    chat_id = getattr(event, "chat_id", None)
    ctx = {
        "chat_type": "неизвестно",
        "chat_title": "Неизвестный чат",
        "chat_id": chat_id,
        "chat_username": None,
        "chat_link": None,
        "recipient_name": None,
        "recipient_username": None,
    }

    if chat is None:
        return ctx

    if isinstance(chat, User):
        name = f"{chat.first_name or ''} {chat.last_name or ''}".strip() or str(chat.id)
        ctx["chat_type"] = "личный чат"
        ctx["chat_title"] = name
        ctx["recipient_name"] = name
        ctx["recipient_username"] = chat.username
        ctx["chat_username"] = chat.username
        if chat.username:
            ctx["chat_link"] = f"https://t.me/{chat.username}"
        return ctx

    if isinstance(chat, Channel):
        ctx["chat_title"] = chat.title or "Без названия"
        ctx["chat_username"] = chat.username
        if getattr(chat, "megagroup", False) or getattr(chat, "gigagroup", False):
            ctx["chat_type"] = "супергруппа"
        elif getattr(chat, "broadcast", False):
            ctx["chat_type"] = "канал"
        else:
            ctx["chat_type"] = "группа"
        if chat.username:
            ctx["chat_link"] = f"https://t.me/{chat.username}"
        return ctx

    if isinstance(chat, Chat):
        ctx["chat_type"] = "группа"
        ctx["chat_title"] = chat.title or "Без названия"
        return ctx

    title = getattr(chat, "title", None) or getattr(chat, "first_name", None)
    if title:
        ctx["chat_title"] = title
    return ctx


def _format_chat_block(ctx: dict) -> str:
    lines = [f"📍 <b>Куда отправлено</b> ({ctx['chat_type']})"]
    lines.append(f"• Название: <b>{_escape_html(ctx['chat_title'])}</b>")

    if ctx["chat_type"] == "личный чат" and ctx.get("recipient_name"):
        who = _escape_html(ctx["recipient_name"])
        if ctx.get("recipient_username"):
            lines.append(f"• Кому: {who} (@{ctx['recipient_username']})")
        else:
            lines.append(f"• Кому: {who}")

    if ctx.get("chat_username"):
        lines.append(f"• Username чата: @{ctx['chat_username']}")

    if ctx.get("chat_id") is not None:
        lines.append(f"• ID чата: <code>{ctx['chat_id']}</code>")

    if ctx.get("chat_link"):
        lines.append(
            f"• Ссылка на чат: <a href=\"{ctx['chat_link']}\">{ctx['chat_link']}</a>"
        )

    return "\n".join(lines)


async def send_trigger_alert(
    monitored_user_id: int,
    display_name: str,
    username: str | None,
    phone: str | None,
    trigger_words: list[str],
    message_text: str,
    chat_context: dict,
    message_link: str | None,
    message_date: datetime | None,
):
    username_line = f"@{username}" if username else "без username"
    phone_line = phone or "не указан"
    triggers_str = ", ".join(f"<code>{t}</code>" for t in trigger_words)
    date_str = message_date.strftime("%d.%m.%Y %H:%M") if message_date else "—"
    preview = message_text[:1500] + ("…" if len(message_text) > 1500 else "")

    alert = (
        f"🎯 <b>Срабатывание триггера</b>\n\n"
        f"👤 <b>Пользователь:</b> {display_name}\n"
        f"🆔 ID: <code>{monitored_user_id}</code>\n"
        f"📱 Username: {username_line}\n"
        f"☎️ Телефон: <code>{phone_line}</code>\n\n"
        f"🔤 <b>Триггер(ы):</b> {triggers_str}\n\n"
        f"{_format_chat_block(chat_context)}\n\n"
        f"🕐 <b>Время:</b> {date_str}\n\n"
        f"<b>Сообщение:</b>\n<pre>{_escape_html(preview)}</pre>"
    )
    if message_link:
        alert += f"\n\n🔗 <a href=\"{message_link}\">Перейти к сообщению</a>"

    sent = await send_staff_alert(ALERT_TRIGGER, alert)
    monitor_logger.info(f"🎯 Алерт триггера отправлен {sent} получателям")


async def _run_client_loop(client: TelegramClient, user_id: int):
    """Держит соединение и доставляет события Telethon."""
    try:
        await client.run_until_disconnected()
    except asyncio.CancelledError:
        pass
    except Exception as e:
        monitor_logger.error(f"Цикл клиента триггеров {user_id}: {e}")


def _register_handlers(client: TelegramClient, user: dict):
    from utils.crypto import decrypt_field

    user_id = user['user_id']
    phone = decrypt_field(user.get('phone'))

    async def process_message(event, is_edit: bool = False):
        try:
            if not event.out:
                return

            triggers = await _load_triggers()
            if not triggers:
                return

            text = event.message.message or ""
            if not text and event.message.media:
                text = "[медиа без текста]"

            matched = find_matching_triggers(text, triggers)
            if not matched:
                return

            # Дедупликация: message.id может совпадать в разных чатах,
            # поэтому учитываем chat_id/peer в ключе.
            chat_key = getattr(event, "chat_id", None) or str(getattr(event, "peer_id", ""))
            key = (user_id, chat_key, event.message.id)
            _cleanup_dedup_cache()
            if key in _recent_alerts:
                return
            _recent_alerts[key] = time.time()

            me = await client.get_me()
            display_name = f"{me.first_name or ''} {me.last_name or ''}".strip() or str(user_id)
            username = me.username

            chat = None
            try:
                chat = await event.get_chat()
            except Exception:
                pass
            chat_context = _build_chat_context(chat, event)

            message_link = None
            try:
                message_link = event.message.get_link()
            except Exception:
                pass

            edit_note = " (ред.)" if is_edit else ""
            monitor_logger.warning(
                f"🎯 Триггер{edit_note} user={user_id} слова={matched} "
                f"куда={chat_context['chat_type']}: {chat_context['chat_title']}"
            )

            await send_trigger_alert(
                monitored_user_id=user_id,
                display_name=display_name,
                username=username,
                phone=phone,
                trigger_words=matched,
                message_text=text,
                chat_context=chat_context,
                message_link=message_link,
                message_date=event.message.date,
            )
        except Exception as e:
            monitor_logger.error(f"Ошибка обработки триггера {user_id}: {e}", exc_info=True)

    @client.on(events.NewMessage(outgoing=True))
    async def on_new_message(event):
        await process_message(event, is_edit=False)

    @client.on(events.MessageEdited(outgoing=True))
    async def on_edited_message(event):
        await process_message(event, is_edit=True)


async def attach_user_listener(user: dict) -> bool:
    user_id = user['user_id']

    task = _client_tasks.get(user_id)
    if task and not task.done() and get_pooled_client(user_id):
        return True

    if user_id in _active_clients:
        await detach_user_listener(user_id)

    try:
        client = await get_user_client(user)

        if not await client.is_user_authorized():
            monitor_logger.warning(f"Триггеры: {user_id} не авторизован")
            await disconnect_user(user_id, force=True)
            return False

        set_keep_alive(user_id, True)
        _register_handlers(client, user)
        _active_clients[user_id] = client
        _client_tasks[user_id] = asyncio.create_task(_run_client_loop(client, user_id))

        monitor_logger.info(f"🎯 Слушатель триггеров активен для {user_id}")
        return True

    except Exception as e:
        monitor_logger.error(f"Не удалось подключить слушатель {user_id}: {e}", exc_info=True)
        return False


async def detach_user_listener(user_id: int):
    task = _client_tasks.pop(user_id, None)
    if task and not task.done():
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    _active_clients.pop(user_id, None)
    set_keep_alive(user_id, False)
    await disconnect_user(user_id, force=True)
    monitor_logger.info(f"🎯 Слушатель отключён для {user_id}")


async def start_trigger_listeners():
    if not _owner_enabled:
        return

    users = await get_registered_users()
    triggers = await get_all_trigger_words()

    if not triggers:
        for uid in list(_active_clients.keys()):
            await detach_user_listener(uid)
        monitor_logger.info("🎯 Триггеры не заданы — мониторинг сообщений остановлен")
        return

    from core.alert_delivery import get_recipients_for_alert
    recipients = await get_recipients_for_alert(ALERT_TRIGGER)
    monitor_logger.info(
        f"🎯 Триггеры: {len(triggers)} слов, {len(users)} пользователей, "
        f"получателей алертов: {len(recipients)} {list(recipients)}"
    )

    registered_ids = {u['user_id'] for u in users}
    for uid in list(_active_clients.keys()):
        if uid not in registered_ids:
            await detach_user_listener(uid)

    for user in users:
        await attach_user_listener(user)
        await asyncio.sleep(0.5)


async def refresh_trigger_listeners():
    if not _owner_enabled:
        return
    await start_trigger_listeners()


async def stop_all_trigger_listeners():
    for uid in list(_active_clients.keys()):
        await detach_user_listener(uid)

    from core.telethon_pool import disconnect_all
    await disconnect_all()
