#!/usr/bin/env python3
"""
Telegram бот для управления и мониторинга системы StopExtremism
"""
import html
import os
from datetime import datetime
from dotenv import load_dotenv
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ContextTypes,
    filters,
)
from db.database import (
    get_all_users,
    add_user_if_not_exists,
    get_triggers_with_ids,
    add_trigger_word,
    remove_trigger_word,
    get_all_managers,
    add_manager,
    remove_manager,
    get_manager_assignments,
    set_manager_alert,
    get_all_super_admin_prefs,
    set_super_admin_pref,
)
from core.banned_resources import get_banned_set
from core.roles import (
    is_admin,
    is_super_admin,
    ALERT_BANNED,
    ALERT_TRIGGER,
    ALERT_TYPES,
    get_super_admin_ids,
    get_admin_ids,
)
from utils.crypto import decrypt_field
from utils.security import DELETE_SALT, REGISTRATION_SALT, create_user_token
from utils.logger import main_logger
import aiofiles

load_dotenv()

BOT_TOKEN = os.getenv('BOT_TOKEN')
REGISTRATION_URL = os.getenv('REGISTRATION_URL', 'http://127.0.0.1:5000').rstrip('/')
TELEGRAM_BOT_NAME = os.getenv('TELEGRAM_BOT_NAME', 'StopExtremismBot').lstrip('@')

# Эти типы доставляются главному админу всегда, независимо от переключателей
ALWAYS_ON_ALERTS = {ALERT_TRIGGER, ALERT_BANNED}


def get_registration_url(user_id: int | None = None) -> str:
    if user_id:
        token = create_user_token(user_id, REGISTRATION_SALT)
        return f"{REGISTRATION_URL}/?t={token}"
    return REGISTRATION_URL


def get_delete_url(user_id: int) -> str:
    token = create_user_token(user_id, DELETE_SALT)
    return f"{REGISTRATION_URL}/delete?t={token}"


def get_admin_panel_url() -> str:
    return f"{REGISTRATION_URL.rstrip('/')}/admin/"


def build_registration_guide_text(user_id: int) -> str:
    reg_url = get_registration_url(user_id)
    return f"""
📖 <b>Пошаговая регистрация</b>

<b>Шаг 1 — Telegram ID</b>
1. Откройте <a href="https://t.me/userinfobot">@userinfobot</a>
2. Нажмите /start
3. Скопируйте число из строки <b>Id:</b>
Ваш ID для проверки: <code>{user_id}</code>

<b>Шаг 2 — API ID и API Hash</b>
1. Сайт <a href="https://my.telegram.org">my.telegram.org</a>
2. Войдите по номеру телефона (код из Telegram)
3. <b>API development tools</b> → создайте приложение
4. Скопируйте <b>api_id</b> и <b>api_hash</b>

<b>Шаг 3 — Форма на сайте</b>
Откройте ссылку регистрации — ваш ID уже подставлен:
<a href="{reg_url}">Перейти к регистрации</a>

<b>Шаг 4 — Код</b>
Если попросит — введите код из сообщения <b>Telegram</b> (5 цифр).

<b>Шаг 5 — Готово</b>
Вернитесь сюда и нажмите /start.

❓ Подробные картинки и подсказки — на странице регистрации по ссылке выше.
"""


def build_unregistered_welcome(user_id: int) -> str:
    return f"""
🛡 <b>Добро пожаловать в StopExtremism!</b>

Бот помогает следить за подписками на запрещённые Telegram-ресурсы РБ и предупреждает вас вовремя.

<b>👤 Ваш Telegram ID:</b> <code>{user_id}</code>
<i>(сохраните — понадобится при регистрации)</i>

<b>Как подключиться (5 шагов):</b>

1️⃣ Узнать ID — уже показан выше ✓
   (проверить: @userinfobot)

2️⃣ Получить API на <a href="https://my.telegram.org">my.telegram.org</a>
   → API development tools

3️⃣ Заполнить форму на сайте (кнопка ниже)
   Ваш ID подставится автоматически

4️⃣ Ввести код из Telegram (если попросит)

5️⃣ Вернуться сюда → /start

👇 Нажмите <b>«Начать регистрацию»</b> — откроется сайт с подробными подсказками к каждому полю.

🔒 Данные шифруются. Бот только проверяет подписки.
"""

BACK_KB = InlineKeyboardMarkup([
    [InlineKeyboardButton("🔙 На главную", callback_data="back_to_start")]
])


def main_keyboard(
    user_registered: bool,
    is_admin_user: bool,
    is_super: bool = False,
    user_id: int | None = None,
) -> InlineKeyboardMarkup:
    keyboard = []
    if user_registered:
        keyboard.append([
            InlineKeyboardButton("🔍 Проверить сейчас", callback_data="check_now"),
            InlineKeyboardButton("🔎 Расширенная", callback_data="check_extended"),
        ])
    else:
        reg_url = get_registration_url(user_id)
        keyboard.append([
            InlineKeyboardButton("🚀 Начать регистрацию", url=reg_url),
        ])
        keyboard.append([
            InlineKeyboardButton("📖 Пошаговая инструкция", callback_data="registration_guide"),
        ])

    row2 = [InlineKeyboardButton("❓ Помощь", callback_data="show_help")]
    if user_registered:
        row2.insert(0, InlineKeyboardButton("⚙️ Настройки", callback_data="show_settings"))
    keyboard.append(row2)

    if is_super:
        keyboard.append([
            InlineKeyboardButton("👥 Пользователи", callback_data="show_users"),
            InlineKeyboardButton("🔔 Мои оповещения", callback_data="super_alerts_menu"),
        ])
    if is_admin_user:
        keyboard.append([
            InlineKeyboardButton("📊 Статистика", callback_data="show_stats"),
            InlineKeyboardButton("📢 Рассылка", callback_data="broadcast_start"),
        ])
        keyboard.append([
            InlineKeyboardButton("🎯 Триггеры", callback_data="triggers_menu"),
            InlineKeyboardButton("👥 Менеджеры", callback_data="managers_menu"),
        ])

    return InlineKeyboardMarkup(keyboard)


def build_main_message(
    user_registered: bool,
    diagnostics: dict,
    is_admin_user: bool,
    is_super: bool = False,
) -> str:
    status = "✅ Зарегистрирован" if user_registered else "❌ Не зарегистрирован"

    if is_super:
        return f"""
🤖 <b>StopExtremism Bot</b> · главный администратор

👤 <b>Ваш статус:</b> {status}

<i>Оповещения настраиваются в «🔔 Мои оповещения» — только то, что включите.</i>

📊 <b>Статус системы:</b>

<b>🗄️ База запрещённых ресурсов:</b>
{diagnostics['resources_status']}
📦 Всего ресурсов: <b>{diagnostics['resources_count']}</b>
📅 Последнее обновление: <b>{diagnostics['last_update']}</b>

<b>🔍 Мониторинг подписок:</b>
{diagnostics['worker_status']}
⏱️ Последняя проверка: <b>{diagnostics['last_check']}</b>
👥 Пользователей в системе: <b>{diagnostics['users_count']}</b>

<b>💾 Система:</b>
{diagnostics['db_status']}
{diagnostics['parser_status']}
"""

    if is_admin_user:
        return f"""
🤖 <b>StopExtremism Bot</b> · панель администратора

👤 <b>Ваш статус:</b> {status}

📊 <b>Статус системы:</b>

<b>🗄️ База запрещённых ресурсов:</b>
{diagnostics['resources_status']}
📦 Всего ресурсов: <b>{diagnostics['resources_count']}</b>
📅 Последнее обновление: <b>{diagnostics['last_update']}</b>

<b>🔍 Мониторинг подписок:</b>
{diagnostics['worker_status']}
⏱️ Последняя проверка: <b>{diagnostics['last_check']}</b>
👥 Пользователей в системе: <b>{diagnostics['users_count']}</b>

<b>💾 Система:</b>
{diagnostics['db_status']}
{diagnostics['parser_status']}
"""

    if user_registered:
        return f"""
🤖 <b>StopExtremism Bot</b>

👤 <b>Ваш статус:</b> {status}

Система автоматически проверяет ваши Telegram-подписки на запрещённые ресурсы РБ.

При обнаружении совпадения вы получите уведомление с кнопками для действий.

Используйте кнопки ниже — всё управление через меню.
"""
    return (
        "🤖 <b>StopExtremism Bot</b>\n\n"
        "Нажмите /start для инструкции по регистрации."
    )


async def get_user_context(user_id: int):
    users = await get_all_users()
    user_registered = any(
        u['user_id'] == user_id and u.get('session_data') for u in users
    )
    return users, user_registered


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    await add_user_if_not_exists(user_id)
    _, user_registered = await get_user_context(user_id)
    diagnostics = await run_diagnostics()
    admin_user = await is_admin(user_id)
    super_user = is_super_admin(user_id)

    if not user_registered and not admin_user:
        message = build_unregistered_welcome(user_id)
    else:
        message = build_main_message(
            user_registered, diagnostics, admin_user, super_user
        )

    await update.message.reply_text(
        message,
        parse_mode='HTML',
        reply_markup=main_keyboard(
            user_registered, admin_user, super_user, user_id
        ),
        disable_web_page_preview=True,
    )


async def registration_guide_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user_id = query.from_user.id
    text = build_registration_guide_text(user_id)
    keyboard = [
        [InlineKeyboardButton("🚀 Открыть регистрацию", url=get_registration_url(user_id))],
        [InlineKeyboardButton("🔙 На главную", callback_data="back_to_start")],
    ]
    await query.edit_message_text(
        text,
        parse_mode='HTML',
        reply_markup=InlineKeyboardMarkup(keyboard),
        disable_web_page_preview=True,
    )


async def run_diagnostics():
    """Запускает полную диагностику системы"""
    diag = {}

    try:
        resources = get_banned_set()
        diag['resources_count'] = len(resources)
        diag['resources_status'] = "✅ Загружена"
        resources_file = "downloads/resources.txt"
        if os.path.exists(resources_file):
            file_time = datetime.fromtimestamp(os.path.getmtime(resources_file))
            diag['last_update'] = file_time.strftime("%d.%m.%Y %H:%M")
            age_hours = (datetime.now() - file_time).total_seconds() / 3600
            if age_hours > 24:
                diag['resources_status'] = f"⚠️ Устаревшая ({int(age_hours)}ч назад)"
        else:
            diag['last_update'] = "Никогда"
            diag['resources_status'] = "❌ Файл не найден"
    except Exception:
        diag['resources_count'] = 0
        diag['resources_status'] = "❌ Ошибка загрузки"
        diag['last_update'] = "Н/Д"

    try:
        log_file = "logs/monitor.log"
        if os.path.exists(log_file):
            async with aiofiles.open(log_file, 'r') as f:
                lines = await f.readlines()
                for line in reversed(lines[-100:]):
                    if "Начало проверки подписок" in line:
                        time_str = line.split()[0] + " " + line.split()[1]
                        check_time = datetime.strptime(time_str, "%Y-%m-%d %H:%M:%S,%f")
                        diag['last_check'] = check_time.strftime("%d.%m.%Y %H:%M")
                        age_min = (datetime.now() - check_time).total_seconds() / 60
                        if age_min < 15:
                            diag['worker_status'] = "✅ Работает"
                        else:
                            diag['worker_status'] = f"⚠️ Не проверял {int(age_min)}мин"
                        break
                else:
                    diag['last_check'] = "Не найдено"
                    diag['worker_status'] = "❌ Не работает"
        else:
            diag['last_check'] = "Нет логов"
            diag['worker_status'] = "❌ Логов нет"
    except Exception:
        diag['last_check'] = "Ошибка"
        diag['worker_status'] = "❌ Ошибка"

    try:
        users = await get_all_users()
        diag['users_count'] = len(users)
    except Exception:
        diag['users_count'] = 0

    if os.path.exists("db/users.db"):
        db_size = os.path.getsize("db/users.db") / 1024
        diag['db_status'] = f"✅ БД: {db_size:.1f} KB"
    else:
        diag['db_status'] = "❌ БД не найдена"

    if (
        os.path.exists('/usr/bin/antiword')
        and os.path.exists('downloads/resources.txt')
        and os.path.getsize('downloads/resources.txt') > 0
    ):
        diag['parser_status'] = "✅ Парсер готов (antiword)"
    elif os.path.exists('/usr/bin/antiword'):
        diag['parser_status'] = "⚠️ Парсер есть, но база пуста"
    else:
        diag['parser_status'] = "❌ antiword не найден"

    return diag


async def _run_user_check(query, user_id: int, extended: bool = False):
    from core.subscription_monitor import monitor_single_user

    label = "расширенную" if extended else ""
    await query.edit_message_text(
        f"🔍 Запускаю {label} проверку...\n⏳ Это может занять до 60 секунд"
    )
    users = await get_all_users()
    user_data = next(
        (u for u in users if u['user_id'] == user_id and u.get('session_data')),
        None,
    )
    if not user_data:
        await query.edit_message_text(
            "❌ Вы не зарегистрированы в системе",
            reply_markup=BACK_KB,
        )
        return

    await monitor_single_user(user_data, extended=extended)
    extra = (
        "\n\n<i>Расширенная проверка включает архивные чаты и каналы, "
        "где есть ваша активность. Покинутые чаты Telegram API не отдаёт.</i>"
        if extended
        else ""
    )
    await query.edit_message_text(
        "✅ Проверка завершена!\n\n"
        "Если найдены запрещённые подписки, вы получите отдельное уведомление."
        + extra,
        parse_mode='HTML',
        reply_markup=BACK_KB,
    )


async def check_now_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    try:
        await _run_user_check(query, query.from_user.id, extended=False)
    except Exception as e:
        await query.edit_message_text(
            f"❌ Ошибка при проверке: {str(e)}",
            reply_markup=BACK_KB,
        )


async def check_extended_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    try:
        await _run_user_check(query, query.from_user.id, extended=True)
    except Exception as e:
        await query.edit_message_text(
            f"❌ Ошибка при проверке: {str(e)}",
            reply_markup=BACK_KB,
        )


async def check_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    users = await get_all_users()
    user_data = next(
        (u for u in users if u['user_id'] == user_id and u.get('session_data')),
        None,
    )
    if not user_data:
        await update.message.reply_text(
            "❌ Сначала зарегистрируйтесь через /start",
            reply_markup=BACK_KB,
        )
        return
    msg = await update.message.reply_text("🔍 Запускаю проверку...")
    try:
        from core.subscription_monitor import monitor_single_user
        await monitor_single_user(user_data)
        await msg.edit_text(
            "✅ Проверка завершена!",
            reply_markup=BACK_KB,
        )
    except Exception as e:
        await msg.edit_text(f"❌ Ошибка: {e}", reply_markup=BACK_KB)


async def show_stats_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    if not await is_admin(query.from_user.id):
        await query.answer("Доступно только администраторам", show_alert=True)
        return

    message = await _admin_stats_text()
    keyboard = [[InlineKeyboardButton("🔙 Назад", callback_data="back_to_start")]]
    await query.edit_message_text(
        message, parse_mode='HTML', reply_markup=InlineKeyboardMarkup(keyboard)
    )


async def _admin_stats_text() -> str:
    diagnostics = await run_diagnostics()
    resources = get_banned_set()
    usernames = [r for r in resources if not r.startswith(('id_', 'title:'))]
    ids = [r for r in resources if r.startswith('id_')]
    names = [r for r in resources if r.startswith('title:')]
    return f"""
📊 <b>Подробная статистика</b>

<b>🗄️ База запрещённых:</b>
📦 Всего ресурсов: {len(resources)}
  • @username: {len(usernames)}
  • ID каналов: {len(ids)}
  • Названия: {len(names)}

<b>📅 Актуальность:</b>
Последнее обновление: {diagnostics['last_update']}
Последняя проверка: {diagnostics['last_check']}

<b>👥 Пользователи:</b>
Зарегистрировано: {diagnostics['users_count']}

<b>💾 Система:</b>
{diagnostics['db_status']}
{diagnostics['parser_status']}
{diagnostics['worker_status']}
"""


async def stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_admin(update.effective_user.id):
        await update.message.reply_text(
            "📊 Подробная статистика доступна только администраторам.",
            reply_markup=BACK_KB,
        )
        return
    await update.message.reply_text(
        await _admin_stats_text(),
        parse_mode='HTML',
        reply_markup=BACK_KB,
    )


async def _admin_users_text() -> str:
    from core.subscription_monitor import load_violations

    users = sorted(
        await get_all_users(),
        key=lambda u: (not u.get('session_data'), u['user_id']),
    )
    violations = load_violations()

    lines = ["👥 <b>Пользователи бота</b>", ""]
    total = len(users)
    registered = 0
    flagged = 0
    shown = 0
    for u in users:
        uid = u['user_id']
        record = violations.get(str(uid)) or {}
        keys = record.get('violations', []) if isinstance(record, dict) else record
        if u.get('session_data'):
            registered += 1
        if keys:
            flagged += 1
        if shown >= 40:
            continue
        shown += 1
        status = "✅" if u.get('session_data') else "▫️"
        lines.append(f"{status} <code>{uid}</code>")
        if keys:
            labels = []
            for key in keys[:3]:
                kind, _, value = str(key).partition(':')
                value = html.escape(value[:40])
                if kind == 'username':
                    labels.append(f"@{value}")
                elif kind == 'id':
                    labels.append(f"ID {value}")
                else:
                    labels.append(value)
            more = f" +{len(keys) - 3}" if len(keys) > 3 else ""
            lines.append(f"   ⚠️ {', '.join(labels)}{more}")

    lines.insert(
        2,
        f"Всего: <b>{total}</b> · с регистрацией: <b>{registered}</b> · "
        f"с нарушениями: <b>{flagged}</b>",
    )
    if total > shown:
        lines.append(f"\n<i>Показаны первые {shown} из {total}.</i>")
    return "\n".join(lines)


async def show_users_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not is_super_admin(query.from_user.id):
        await query.answer("Только для главного администратора", show_alert=True)
        return
    await query.answer()

    keyboard = [[InlineKeyboardButton("🔙 Назад", callback_data="back_to_start")]]
    await query.edit_message_text(
        await _admin_users_text(),
        parse_mode='HTML',
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def show_help_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    admin_user = await is_admin(query.from_user.id)
    super_user = is_super_admin(query.from_user.id)
    message = """
❓ <b>Справка StopExtremism Bot</b>

<b>Что делает бот?</b>
Проверяет ваши Telegram-подписки на каналы из списка экстремистских материалов РБ и уведомляет вас.

<b>Как работает?</b>
1. Список обновляется 2 раза в день (00:05 и 12:05)
2. Подписки проверяются каждые 10 минут
3. При обнаружении запрещённого канала приходит уведомление

<b>Кнопки:</b>
🔍 <b>Проверить сейчас</b> — обычная проверка подписок
🔎 <b>Расширенная</b> — все чаты, включая архив и каналы с вашими сообщениями/реакциями
⚙️ <b>Настройки</b> — дополнительные действия

<b>⚠️ При запрещённом канале:</b>
• Покиньте канал/группу <b>вручную</b> в Telegram
• Нажмите «Я вышел, проверить снова»
• Напоминание повторится, если подписка останется (раз в сутки)

<b>🔒 Безопасность:</b>
• Данные зашифрованы
• Бот работает только по вашему согласию при нажатии кнопок
"""
    if super_user:
        message += "\n<b>👑 Главный админ:</b> «🔔 Мои оповещения» — только выбранные типы."
    elif admin_user:
        message += """
<b>👑 Админ:</b> статистика, рассылка, триггеры, менеджеры.
<b>Менеджеры</b> получают только делегированные оповещения.
"""
    keyboard = [[InlineKeyboardButton("🔙 Назад", callback_data="back_to_start")]]
    await query.edit_message_text(
        message, parse_mode='HTML', reply_markup=InlineKeyboardMarkup(keyboard)
    )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    await add_user_if_not_exists(user_id)
    _, user_registered = await get_user_context(user_id)
    admin_user = await is_admin(user_id)

    if not user_registered and not admin_user:
        await start_command(update, context)
        return

    keyboard = [[InlineKeyboardButton("🔙 На главную", callback_data="back_to_start")]]
    text = (
        "❓ <b>Справка</b>\n\n"
        "Всё управление — кнопками на главном экране (/start).\n"
        "❓ Помощь · ⚙️ Настройки · 🔍 Проверка подписок"
    )
    if admin_user:
        text += (
            f"\n\n<b>👑 Админ:</b> статистика, рассылка, триггеры, менеджеры.\n"
            f"🌐 Веб-панель: {get_admin_panel_url()}"
        )
    await update.message.reply_text(
        text, parse_mode='HTML', reply_markup=InlineKeyboardMarkup(keyboard)
    )


async def show_settings_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user_id = query.from_user.id
    admin_user = await is_admin(user_id)
    _, user_registered = await get_user_context(user_id)
    message = """
⚙️ <b>Настройки</b>

<b>Действия:</b>
"""
    keyboard = [
        [InlineKeyboardButton("🔍 Проверить сейчас", callback_data="check_now")],
        [InlineKeyboardButton("🔎 Расширенная проверка", callback_data="check_extended")],
        [InlineKeyboardButton("📋 Список подписок", callback_data="show_subscriptions")],
    ]
    if user_registered:
        keyboard.append([InlineKeyboardButton("🗑 Удалить мои данные", url=get_delete_url(user_id))])
    if admin_user:
        keyboard.insert(0, [InlineKeyboardButton("🔄 Обновить базу", callback_data="update_db")])
    keyboard.append([InlineKeyboardButton("🔙 Назад", callback_data="back_to_start")])
    await query.edit_message_text(
        message, parse_mode='HTML', reply_markup=InlineKeyboardMarkup(keyboard)
    )


async def _get_user_data(user_id: int):
    users = await get_all_users()
    return next(
        (u for u in users if u['user_id'] == user_id and u.get('session_data')),
        None,
    )


async def update_db_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not await is_admin(query.from_user.id):
        await query.answer("Только для администраторов", show_alert=True)
        return
    await query.answer("Запускаю обновление базы...")
    await query.edit_message_text(
        "🔄 Обновление базы запрещённых ресурсов...\n⏳ Это может занять 1-2 минуты"
    )
    try:
        from core.banned_resources import update_banned_cache
        await update_banned_cache()
        resources = get_banned_set()
        await query.edit_message_text(
            f"✅ База успешно обновлена!\n\n"
            f"📦 Всего ресурсов: <b>{len(resources)}</b>\n"
            f"📅 Обновлено: <b>{datetime.now().strftime('%d.%m.%Y %H:%M')}</b>",
            parse_mode='HTML',
            reply_markup=BACK_KB,
        )
    except Exception as e:
        await query.edit_message_text(
            f"❌ Ошибка обновления: {str(e)}",
            reply_markup=BACK_KB,
        )


async def show_subscriptions_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user_id = query.from_user.id
    await query.edit_message_text("🔍 Загружаю список ваших подписок...")
    try:
        from telethon import TelegramClient
        from telethon.sessions import StringSession
        from utils.crypto import decrypt_session

        users = await get_all_users()
        user_data = next(
            (u for u in users if u['user_id'] == user_id and u.get('session_data')),
            None,
        )
        if not user_data:
            await query.edit_message_text(
                "❌ Вы не зарегистрированы в системе",
                reply_markup=BACK_KB,
            )
            return
        session_data = decrypt_session(user_data['session_data'])
        client = TelegramClient(
            StringSession(session_data),
            user_data['api_id'],
            decrypt_field(user_data['api_hash']),
        )
        await client.connect()
        channels = []
        async for dialog in client.iter_dialogs():
            if (dialog.is_channel or dialog.is_group) and len(channels) < 50:
                entity = dialog.entity
                username = getattr(entity, 'username', None)
                title = getattr(entity, 'title', 'Без названия')
                channels.append(f"• {title}" + (f" (@{username})" if username else ""))
        await client.disconnect()
        message = f"📱 <b>Ваши подписки ({len(channels)}):</b>\n\n"
        message += "\n".join(channels[:30])
        if len(channels) > 30:
            message += f"\n\n... и ещё {len(channels) - 30}"
        keyboard = [[InlineKeyboardButton("🔙 Назад", callback_data="show_settings")]]
        await query.edit_message_text(
            message, parse_mode='HTML', reply_markup=InlineKeyboardMarkup(keyboard)
        )
    except Exception as e:
        await query.edit_message_text(
            f"❌ Ошибка: {str(e)}",
            reply_markup=BACK_KB,
        )


async def broadcast_start_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not await is_admin(query.from_user.id):
        await query.answer("Только для администраторов", show_alert=True)
        return
    await query.answer()
    users = await get_all_users()
    context.user_data['awaiting_broadcast'] = True
    keyboard = [[InlineKeyboardButton("❌ Отмена", callback_data="broadcast_cancel")]]
    await query.edit_message_text(
        f"📢 <b>Массовая рассылка</b>\n\n"
        f"Получателей в базе: <b>{len(users)}</b>\n\n"
        f"Отправьте следующим сообщением текст рассылки "
        f"(поддерживается HTML-разметка).",
        parse_mode='HTML',
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def broadcast_cancel_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    context.user_data.pop('awaiting_broadcast', None)
    await back_to_start_callback(update, context)


async def triggers_menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not await is_admin(query.from_user.id):
        await query.answer("Только для администраторов", show_alert=True)
        return
    await query.answer()

    triggers = await get_triggers_with_ids()
    lines = [f"• <code>{t['word']}</code>" for t in triggers[:20]]
    triggers_text = "\n".join(lines) if lines else "<i>не заданы</i>"

    message = f"""
🎯 <b>Триггер-слова</b>

При совпадении в <b>исходящем сообщении</b> пользователя с ботом
оповещение получают админы и менеджеры (по назначению).

<i>Учитываются склонения и словоформы (мандарин → мандарина, мандарином…).</i>

<b>Слова ({len(triggers)}):</b>
{triggers_text}

🌐 <b>Веб-панель:</b> <a href="{get_admin_panel_url()}">управление триггерами</a>
"""
    keyboard = [
        [InlineKeyboardButton("🌐 Веб-панель", url=get_admin_panel_url())],
        [InlineKeyboardButton("➕ Добавить слово", callback_data="trigger_add")],
        [InlineKeyboardButton("➖ Удалить слово", callback_data="trigger_remove_list")],
        [InlineKeyboardButton("👥 Менеджеры", callback_data="managers_menu")],
        [InlineKeyboardButton("🔙 Назад", callback_data="back_to_start")],
    ]
    await query.edit_message_text(
        message, parse_mode='HTML', reply_markup=InlineKeyboardMarkup(keyboard)
    )


async def managers_menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not await is_admin(query.from_user.id):
        await query.answer("Только для администраторов", show_alert=True)
        return
    await query.answer()

    managers = await get_all_managers()
    lines = []
    for m in managers[:15]:
        assigns = await get_manager_assignments(m['user_id'])
        types_short = ', '.join(ALERT_TYPES.get(t, t) for t in assigns) or 'ничего'
        lines.append(f"• <code>{m['user_id']}</code> → {types_short}")
    mgr_text = "\n".join(lines) if lines else "<i>не назначены</i>"

    message = f"""
👥 <b>Менеджеры</b>

Менеджеры получают только те оповещения, которые вы им включите.

<b>Список ({len(managers)}):</b>
{mgr_text}

<b>Обычные админы</b> (ADMIN_IDS) получают все типы автоматически.
<b>Главный админ</b> настраивает себя в «🔔 Мои оповещения».
"""
    keyboard = [
        [InlineKeyboardButton("➕ Добавить менеджера", callback_data="manager_add")],
        [InlineKeyboardButton("⚙️ Настроить оповещения", callback_data="manager_config_list")],
        [InlineKeyboardButton("➖ Удалить менеджера", callback_data="manager_remove_list")],
        [InlineKeyboardButton("🔙 Назад", callback_data="back_to_start")],
    ]
    await query.edit_message_text(
        message, parse_mode='HTML', reply_markup=InlineKeyboardMarkup(keyboard)
    )


async def super_alerts_menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not is_super_admin(query.from_user.id):
        await query.answer("Только для главного администратора", show_alert=True)
        return
    await query.answer()

    prefs = await get_all_super_admin_prefs(query.from_user.id)
    lines = []
    keyboard = []
    for atype, label in ALERT_TYPES.items():
        if atype in ALWAYS_ON_ALERTS:
            lines.append(f"✅ {label} — всегда включено")
            keyboard.append([InlineKeyboardButton(
                f"✅ {label} (всегда)",
                callback_data="super_alerts_menu",
            )])
            continue
        on = "✅" if prefs.get(atype) else "❌"
        lines.append(f"{on} {label}")
        keyboard.append([InlineKeyboardButton(
            f"{on} {label}",
            callback_data=f"super_pref_{atype}",
        )])

    message = (
        "🔔 <b>Мои оповещения</b>\n\n"
        "Триггеры и запрещённые подписки приходят всегда.\n"
        "Остальные типы включайте по необходимости.\n\n"
        + "\n".join(lines)
    )
    keyboard.append([InlineKeyboardButton("🔙 Назад", callback_data="back_to_start")])
    await query.edit_message_text(
        message, parse_mode='HTML', reply_markup=InlineKeyboardMarkup(keyboard)
    )


async def super_pref_toggle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not is_super_admin(query.from_user.id):
        return
    atype = query.data.replace("super_pref_", "")
    if atype not in ALERT_TYPES:
        return
    if atype in ALWAYS_ON_ALERTS:
        await query.answer("Этот тип включён всегда")
        return
    current = await get_all_super_admin_prefs(query.from_user.id)
    await set_super_admin_pref(query.from_user.id, atype, not current.get(atype))
    await query.answer("Сохранено")
    await super_alerts_menu_callback(update, context)


async def manager_add_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not await is_admin(query.from_user.id):
        return
    await query.answer()
    context.user_data['awaiting_manager_id'] = True
    await query.edit_message_text(
        "➕ Отправьте Telegram ID нового менеджера.\n(@userinfobot)",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("❌ Отмена", callback_data="managers_menu")]
        ]),
    )


async def manager_remove_list_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not await is_admin(query.from_user.id):
        return
    await query.answer()
    managers = await get_all_managers()
    if not managers:
        await query.edit_message_text(
            "Нет менеджеров.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🔙 Назад", callback_data="managers_menu")]
            ]),
        )
        return
    keyboard = [
        [InlineKeyboardButton(f"🗑 {m['user_id']}", callback_data=f"manager_del_{m['user_id']}")]
        for m in managers[:25]
    ]
    keyboard.append([InlineKeyboardButton("🔙 Назад", callback_data="managers_menu")])
    await query.edit_message_text(
        "Выберите менеджера для удаления:",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def manager_delete_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not await is_admin(query.from_user.id):
        return
    mid = int(query.data.split('_')[-1])
    await remove_manager(mid)
    await query.answer("Удалено")
    await managers_menu_callback(update, context)


async def manager_config_list_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not await is_admin(query.from_user.id):
        return
    await query.answer()
    managers = await get_all_managers()
    if not managers:
        await query.edit_message_text(
            "Сначала добавьте менеджера.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🔙 Назад", callback_data="managers_menu")]
            ]),
        )
        return
    keyboard = [
        [InlineKeyboardButton(f"⚙️ {m['user_id']}", callback_data=f"manager_cfg_{m['user_id']}")]
        for m in managers[:25]
    ]
    keyboard.append([InlineKeyboardButton("🔙 Назад", callback_data="managers_menu")])
    await query.edit_message_text(
        "Выберите менеджера для настройки оповещений:",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def manager_config_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not await is_admin(query.from_user.id):
        return
    await query.answer()
    mid = int(query.data.split('_')[-1])
    assigns = await get_manager_assignments(mid)
    keyboard = []
    for atype, label in ALERT_TYPES.items():
        on = "✅" if atype in assigns else "❌"
        keyboard.append([InlineKeyboardButton(
            f"{on} {label}",
            callback_data=f"mgr_alert_{mid}_{atype}",
        )])
    keyboard.append([InlineKeyboardButton("🔙 Назад", callback_data="manager_config_list")])
    await query.edit_message_text(
        f"⚙️ Оповещения менеджера <code>{mid}</code>\n\nНажмите для вкл/выкл:",
        parse_mode='HTML',
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def manager_alert_toggle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not await is_admin(query.from_user.id):
        return
    parts = query.data.split('_')
    mid = int(parts[2])
    atype = parts[3]
    if atype not in ALERT_TYPES:
        return
    assigns = await get_manager_assignments(mid)
    await set_manager_alert(mid, atype, atype not in assigns, query.from_user.id)
    await query.answer("Сохранено")
    assigns = await get_manager_assignments(mid)
    keyboard = []
    for at, label in ALERT_TYPES.items():
        on = "✅" if at in assigns else "❌"
        keyboard.append([InlineKeyboardButton(
            f"{on} {label}",
            callback_data=f"mgr_alert_{mid}_{at}",
        )])
    keyboard.append([InlineKeyboardButton("🔙 Назад", callback_data="manager_config_list")])
    await query.edit_message_text(
        f"⚙️ Оповещения менеджера <code>{mid}</code>\n\nНажмите для вкл/выкл:",
        parse_mode='HTML',
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def trigger_add_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not await is_admin(query.from_user.id):
        return
    await query.answer()
    context.user_data['awaiting_trigger_word'] = True
    keyboard = [[InlineKeyboardButton("❌ Отмена", callback_data="triggers_menu")]]
    await query.edit_message_text(
        "➕ Отправьте слово-триггер одним сообщением.\n"
        "Минимум 2 символа. Регистр не важен.",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def trigger_remove_list_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not await is_admin(query.from_user.id):
        return
    await query.answer()
    triggers = await get_triggers_with_ids()
    if not triggers:
        await query.edit_message_text(
            "Список триггеров пуст.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🔙 Назад", callback_data="triggers_menu")]
            ]),
        )
        return
    keyboard = [
        [InlineKeyboardButton(f"🗑 {t['word']}", callback_data=f"trigger_del_{t['id']}")]
        for t in triggers[:25]
    ]
    keyboard.append([InlineKeyboardButton("🔙 Назад", callback_data="triggers_menu")])
    await query.edit_message_text(
        "Выберите слово для удаления:",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def trigger_delete_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not await is_admin(query.from_user.id):
        return
    await query.answer()
    word_id = int(query.data.split('_')[-1])
    await remove_trigger_word(word_id)
    try:
        from core.trigger_monitor import refresh_trigger_listeners
        await refresh_trigger_listeners()
    except Exception as e:
        main_logger.warning(f"Не удалось обновить слушатели: {e}")
    await triggers_menu_callback(update, context)


async def admin_text_input_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_admin(update.effective_user.id):
        return

    if context.user_data.get('awaiting_trigger_word'):
        context.user_data.pop('awaiting_trigger_word', None)
        word = (update.message.text or '').strip()
        if await add_trigger_word(word, update.effective_user.id):
            try:
                from core.trigger_monitor import refresh_trigger_listeners
                await refresh_trigger_listeners()
            except Exception as e:
                main_logger.warning(f"Не удалось обновить слушатели: {e}")
            await update.message.reply_text(
                f"✅ Триггер <code>{word.lower()}</code> добавлен.",
                parse_mode='HTML',
                reply_markup=BACK_KB,
            )
        else:
            await update.message.reply_text(
                "❌ Не удалось добавить (минимум 2 символа или уже есть).",
                reply_markup=BACK_KB,
            )
        return

    if context.user_data.get('awaiting_manager_id'):
        context.user_data.pop('awaiting_manager_id', None)
        try:
            manager_id = int(update.message.text.strip())
        except ValueError:
            await update.message.reply_text(
                "❌ Укажите числовой Telegram ID.",
                reply_markup=BACK_KB,
            )
            return
        await add_manager(manager_id, update.effective_user.id)
        await update.message.reply_text(
            f"✅ Менеджер <code>{manager_id}</code> добавлен.\n"
            f"Настройте оповещения: /start → 👥 Менеджеры → ⚙️",
            parse_mode='HTML',
            reply_markup=BACK_KB,
        )
        return

    if context.user_data.get('awaiting_broadcast'):
        await broadcast_message_handler(update, context)


async def broadcast_message_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.user_data.get('awaiting_broadcast'):
        return
    if not await is_admin(update.effective_user.id):
        return

    context.user_data.pop('awaiting_broadcast', None)
    text = update.message.text_html or update.message.text
    users = await get_all_users()
    sent = 0
    failed = 0

    status_msg = await update.message.reply_text(
        f"📤 Рассылка {len(users)} пользователям..."
    )

    for user in users:
        uid = user['user_id']
        try:
            await context.bot.send_message(
                chat_id=uid, text=text, parse_mode='HTML'
            )
            sent += 1
        except Exception as e:
            failed += 1
            main_logger.warning(f"Рассылка: не доставлено {uid}: {e}")

    await status_msg.edit_text(
        f"✅ <b>Рассылка завершена</b>\n\n"
        f"📤 Доставлено: <b>{sent}</b>\n"
        f"❌ Ошибок: <b>{failed}</b>",
        parse_mode='HTML',
        reply_markup=BACK_KB,
    )


async def recheck_after_unsubscribe_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer("Проверяю...")
    user_id = int(query.data.split('_')[1])
    if query.from_user.id != user_id:
        await query.answer("Ошибка: это не ваша кнопка", show_alert=True)
        return
    await query.edit_message_text(
        "🔍 Проверяю ваши подписки...\n⏳ Подождите 10-15 секунд"
    )
    try:
        from core.subscription_monitor import monitor_single_user

        users = await get_all_users()
        user_data = next((u for u in users if u['user_id'] == user_id), None)
        if user_data:
            await monitor_single_user(user_data)
            await query.edit_message_text(
                "✅ <b>Проверка завершена!</b>\n\n"
                "Если вы отписались от всех запрещённых каналов, "
                "вы получите подтверждающее сообщение.\n\n"
                "Если запрещённые подписки ещё остались, "
                "придёт новое уведомление.",
                parse_mode='HTML',
                reply_markup=BACK_KB,
            )
        else:
            await query.edit_message_text(
                "❌ Ошибка: пользователь не найден в системе",
                reply_markup=BACK_KB,
            )
    except Exception as e:
        await query.edit_message_text(
            f"❌ Ошибка при проверке: {str(e)}",
            reply_markup=BACK_KB,
        )


async def back_to_start_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user_id = query.from_user.id
    await add_user_if_not_exists(user_id)
    _, user_registered = await get_user_context(user_id)
    diagnostics = await run_diagnostics()
    admin_user = await is_admin(user_id)
    super_user = is_super_admin(user_id)

    if not user_registered and not admin_user:
        message = build_unregistered_welcome(user_id)
    else:
        message = build_main_message(
            user_registered, diagnostics, admin_user, super_user
        )

    await query.edit_message_text(
        message,
        parse_mode='HTML',
        reply_markup=main_keyboard(
            user_registered, admin_user, super_user, user_id
        ),
        disable_web_page_preview=True,
    )


def main():
    if not BOT_TOKEN:
        raise SystemExit("BOT_TOKEN не задан в .env")
    if not os.getenv('SECRET_KEY'):
        raise SystemExit("SECRET_KEY не задан в .env")
    if not get_super_admin_ids() and not get_admin_ids():
        main_logger.warning(
            "⚠️ SUPER_ADMIN_IDS / ADMIN_IDS не заданы в .env"
        )

    main_logger.info("🤖 Запуск Telegram бота...")
    application = Application.builder().token(BOT_TOKEN).build()

    application.add_handler(CommandHandler("start", start_command))
    application.add_handler(CommandHandler("register", start_command))
    application.add_handler(CallbackQueryHandler(
        registration_guide_callback, pattern="^registration_guide$"
    ))
    application.add_handler(CommandHandler("check", check_command))
    application.add_handler(CommandHandler("stats", stats_command))
    application.add_handler(CommandHandler("help", help_command))

    application.add_handler(CallbackQueryHandler(check_now_callback, pattern="^check_now$"))
    application.add_handler(CallbackQueryHandler(check_extended_callback, pattern="^check_extended$"))
    application.add_handler(CallbackQueryHandler(show_stats_callback, pattern="^show_stats$"))
    application.add_handler(CallbackQueryHandler(show_users_callback, pattern="^show_users$"))
    application.add_handler(CallbackQueryHandler(show_help_callback, pattern="^show_help$"))
    application.add_handler(CallbackQueryHandler(show_settings_callback, pattern="^show_settings$"))
    application.add_handler(CallbackQueryHandler(update_db_callback, pattern="^update_db$"))
    application.add_handler(CallbackQueryHandler(show_subscriptions_callback, pattern="^show_subscriptions$"))
    application.add_handler(CallbackQueryHandler(broadcast_start_callback, pattern="^broadcast_start$"))
    application.add_handler(CallbackQueryHandler(broadcast_cancel_callback, pattern="^broadcast_cancel$"))
    application.add_handler(CallbackQueryHandler(triggers_menu_callback, pattern="^triggers_menu$"))
    application.add_handler(CallbackQueryHandler(trigger_add_callback, pattern="^trigger_add$"))
    application.add_handler(CallbackQueryHandler(trigger_remove_list_callback, pattern="^trigger_remove_list$"))
    application.add_handler(CallbackQueryHandler(trigger_delete_callback, pattern=r"^trigger_del_\d+$"))
    application.add_handler(CallbackQueryHandler(managers_menu_callback, pattern="^managers_menu$"))
    application.add_handler(CallbackQueryHandler(super_alerts_menu_callback, pattern="^super_alerts_menu$"))
    application.add_handler(CallbackQueryHandler(super_pref_toggle_callback, pattern=r"^super_pref_"))
    application.add_handler(CallbackQueryHandler(manager_add_callback, pattern="^manager_add$"))
    application.add_handler(CallbackQueryHandler(manager_remove_list_callback, pattern="^manager_remove_list$"))
    application.add_handler(CallbackQueryHandler(manager_delete_callback, pattern=r"^manager_del_\d+$"))
    application.add_handler(CallbackQueryHandler(manager_config_list_callback, pattern="^manager_config_list$"))
    application.add_handler(CallbackQueryHandler(manager_config_callback, pattern=r"^manager_cfg_\d+$"))
    application.add_handler(CallbackQueryHandler(manager_alert_toggle_callback, pattern=r"^mgr_alert_\d+_"))
    application.add_handler(CallbackQueryHandler(recheck_after_unsubscribe_callback, pattern=r"^recheck_\d+$"))
    application.add_handler(CallbackQueryHandler(back_to_start_callback, pattern="^back_to_start$"))

    application.add_handler(MessageHandler(
        filters.TEXT & ~filters.COMMAND,
        admin_text_input_handler,
    ))

    main_logger.info("✅ Бот запущен и готов к работе")
    application.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == '__main__':
    main()
