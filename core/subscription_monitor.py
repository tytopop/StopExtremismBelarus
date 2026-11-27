"""
Модуль мониторинга подписок пользователей на запрещённые Telegram-ресурсы
С ПОДТВЕРЖДЕНИЕМ ОТПИСКИ и INLINE-КНОПКАМИ
"""
from telethon import TelegramClient
from core.telethon_pool import disconnect_user, get_user_client, is_keep_alive
from telegram import Bot, InlineKeyboardButton, InlineKeyboardMarkup
from db.database import get_all_users
from core.banned_resources import get_banned_set
from core.parser import normalize_title
from utils.logger import monitor_logger
import asyncio
import os
import json
from datetime import datetime, timedelta
from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.getenv('BOT_TOKEN')
REMINDER_INTERVAL_HOURS = int(os.getenv('REMINDER_INTERVAL_HOURS', '24'))

# Хранилище нарушений и времени последнего напоминания
VIOLATIONS_FILE = "downloads/user_violations.json"


def load_violations():
    """Загружает данные о нарушениях по пользователям"""
    if os.path.exists(VIOLATIONS_FILE):
        with open(VIOLATIONS_FILE, 'r') as f:
            return json.load(f)
    return {}


def save_violations(violations):
    with open(VIOLATIONS_FILE, 'w') as f:
        json.dump(violations, f, indent=2)


def _get_user_record(all_data: dict, user_id: int) -> dict:
    """Формат: { violations: [...], last_reminder: ISO или null }"""
    raw = all_data.get(str(user_id))
    if isinstance(raw, list):
        return {"violations": raw, "last_reminder": None}
    if isinstance(raw, dict):
        return {
            "violations": raw.get("violations", []),
            "last_reminder": raw.get("last_reminder"),
        }
    return {"violations": [], "last_reminder": None}


def _should_send_daily_reminder(last_reminder: str | None) -> bool:
    if not last_reminder:
        return True
    try:
        last_dt = datetime.fromisoformat(last_reminder)
        return datetime.now() - last_dt >= timedelta(hours=REMINDER_INTERVAL_HOURS)
    except ValueError:
        return True


def _match_entity_against_banned(entity, banned_set: set) -> dict | None:
    """Возвращает данные о нарушении или None."""
    username = getattr(entity, 'username', None)
    username_lower = username.lower() if username else None
    title = getattr(entity, 'title', None)
    entity_id = str(entity.id)

    if username_lower and username_lower in banned_set:
        return {
            'name': f"@{username}",
            'type': 'username',
            'title': title,
            'id': entity_id,
            'username': username,
        }

    # Каналы: в реестре ID записан как в Bot API — с префиксом «100»
    # (1001437388631), а Telethon отдаёт только внутренний id (1437388631).
    is_channel = bool(getattr(entity, 'broadcast', None) or getattr(entity, 'megagroup', None))
    if f"id_{entity_id}" in banned_set or (is_channel and f"id_100{entity_id}" in banned_set):
        return {
            'name': f"ID: {entity_id}",
            'type': 'id',
            'title': title,
            'id': entity_id,
            'username': username,
        }

    # Названия из реестра: только достаточно специфичные, чтобы не ловить
    # обычные слова вроде «Партизаны».
    title_norm = normalize_title(title) if title else ""
    if title_norm and f"title:{title_norm}" in banned_set:
        words = title_norm.split()
        if len(title_norm) >= 12 or (len(title_norm) >= 8 and len(words) >= 2):
            return {
                'name': f"«{title}»",
                'type': 'title',
                'title': title,
                'id': entity_id,
                'username': username,
            }

    return None


async def collect_user_chats(client: TelegramClient) -> list:
    """
    Собирает каналы и группы из всех диалогов, включая архив.
  Для чатов с историей сообщений пользователя помечает участие.
    """
    chats = []
    seen_ids = set()

    for archived in (False, True):
        try:
            async for dialog in client.iter_dialogs(archived=archived):
                if not (dialog.is_channel or dialog.is_group):
                    continue
                entity = dialog.entity
                if entity.id in seen_ids:
                    continue
                seen_ids.add(entity.id)

                participated = False
                try:
                    async for _ in client.iter_messages(entity, from_user='me', limit=1):
                        participated = True
                        break
                except Exception:
                    participated = True

                chats.append({
                    'dialog': dialog,
                    'entity': entity,
                    'participated': participated,
                    'archived': archived,
                })
        except TypeError:
            if archived:
                continue
            async for dialog in client.iter_dialogs():
                if not (dialog.is_channel or dialog.is_group):
                    continue
                entity = dialog.entity
                if entity.id in seen_ids:
                    continue
                seen_ids.add(entity.id)
                chats.append({
                    'dialog': dialog,
                    'entity': entity,
                    'participated': True,
                    'archived': False,
                })

    return chats


async def check_user_subscriptions(client: TelegramClient, banned_set: set, user_id: int) -> list:
    """
    Проверяет подписки пользователя и возвращает список запрещённых.
    ТОЛЬКО ТОЧНЫЕ СОВПАДЕНИЯ!
    """
    forbidden = []
    seen_violation_ids = set()
    try:
        async for dialog in client.iter_dialogs():
            if dialog.is_channel or dialog.is_group:
                match = _match_entity_against_banned(dialog.entity, banned_set)
                if match and match['id'] not in seen_violation_ids:
                    seen_violation_ids.add(match['id'])
                    forbidden.append(match)
                    monitor_logger.warning(f"🚨 Запрещён: {match['name']}")

    except Exception as e:
        monitor_logger.error(f"❌ Ошибка проверки подписок: {e}")

    return forbidden


async def check_user_subscriptions_extended(
    client: TelegramClient, banned_set: set, user_id: int
) -> tuple[list, int, int]:
    """
    Расширенная проверка: все диалоги (включая архив) и чаты с активностью пользователя.
    Возвращает (forbidden, scanned_count, participated_count).
    """
    forbidden = []
    seen_violation_ids = set()
    participated_count = 0

    try:
        chats = await collect_user_chats(client)
        for chat in chats:
            if chat['participated']:
                participated_count += 1

            match = _match_entity_against_banned(chat['entity'], banned_set)
            if match and match['id'] not in seen_violation_ids:
                seen_violation_ids.add(match['id'])
                match['archived'] = chat['archived']
                match['participated'] = chat['participated']
                forbidden.append(match)
                monitor_logger.warning(
                    f"🚨 [расшир.] Запрещён: {match['name']} "
                    f"(архив={chat['archived']}, активность={chat['participated']})"
                )

        return forbidden, len(chats), participated_count

    except Exception as e:
        monitor_logger.error(f"❌ Ошибка расширенной проверки: {e}")
        return forbidden, 0, 0


def _violation_keyboard(user_id: int, res: dict) -> InlineKeyboardMarkup:
    """Только проверка и переход в канал (выход — вручную пользователем)."""
    keyboard = []
    username = res.get('username')
    if username:
        keyboard.append([
            InlineKeyboardButton("📱 Открыть канал", url=f"https://t.me/{username}"),
        ])
    keyboard.append([
        InlineKeyboardButton(
            "🔄 Я вышел, проверить снова",
            callback_data=f"recheck_{user_id}",
        ),
    ])
    return InlineKeyboardMarkup(keyboard)


def _violation_message_text(res: dict, is_reminder: bool = False) -> str:
    title_display = res.get('title') or 'Без названия'
    header = "🔔 <b>НАПОМИНАНИЕ</b>" if is_reminder else "🚨 <b>ОБНАРУЖЕН ЗАПРЕЩЁННЫЙ РЕСУРС!</b>"
    return (
        f"{header}\n\n"
        f"📝 Название: <b>{title_display}</b>\n"
        f"🔗 {res['name']}\n\n"
        f"⚠️ <b>Срочно покиньте этот канал/группу вручную!</b>\n\n"
        f"1. Откройте канал в Telegram\n"
        f"2. Нажмите «Покинуть канал» / «Выйти из группы»\n"
        f"3. Вернитесь сюда и нажмите «Я вышел, проверить снова»\n\n"
        f"<i>Бот не может выйти за вас — только напоминает.</i>"
        + (
            f"\n\n<i>Повторное напоминание (не реже чем раз в {REMINDER_INTERVAL_HOURS} ч).</i>"
            if is_reminder
            else ""
        )
    )


async def _notify_staff_banned(user_id: int, forbidden: list):
    """Оповещение админов/менеджеров о новой запрещённой подписке."""
    try:
        from core.alert_delivery import send_staff_alert
        from core.roles import ALERT_BANNED

        for res in forbidden:
            title = res.get('title') or 'Без названия'
            text = (
                f"🚨 <b>Запрещённая подписка</b>\n\n"
                f"👤 Пользователь ID: <code>{user_id}</code>\n"
                f"📝 Канал: <b>{title}</b>\n"
                f"🔗 {res['name']}"
            )
            await send_staff_alert(ALERT_BANNED, text)
    except Exception as e:
        monitor_logger.error(f"Ошибка staff-алерта banned: {e}")


async def send_notification_with_buttons(
    user_id: int, forbidden: list, is_reminder: bool = False
):
    """Уведомление: нужно вручную покинуть канал."""
    try:
        bot = Bot(token=BOT_TOKEN)

        for res in forbidden:
            await bot.send_message(
                chat_id=user_id,
                text=_violation_message_text(res, is_reminder=is_reminder),
                parse_mode='HTML',
                reply_markup=_violation_keyboard(user_id, res),
            )
            await asyncio.sleep(1)

        kind = "напоминания" if is_reminder else "уведомления"
        monitor_logger.info(f"✅ {kind} отправлены пользователю {user_id}")
        return True

    except Exception as e:
        monitor_logger.error(f"❌ Ошибка отправки через бота: {e}")
        return False


async def send_all_clear_notification(user_id: int):
    """
    Отправляет подтверждение что все запрещённые каналы покинуты
    """
    try:
        bot = Bot(token=BOT_TOKEN)
        
        message = (
            "✅ <b>ОТЛИЧНО!</b>\n\n"
            "🎉 Вы больше не подписаны на запрещённые ресурсы!\n\n"
            "Система продолжает автоматический мониторинг каждые 10 минут."
        )
        
        await bot.send_message(
            chat_id=user_id,
            text=message,
            parse_mode='HTML'
        )
        
        monitor_logger.info(f"✅ Подтверждение 'всё чисто' отправлено пользователю {user_id}")
        return True
        
    except Exception as e:
        monitor_logger.error(f"❌ Ошибка отправки подтверждения: {e}")
        return False


async def monitor_single_user(user: dict, extended: bool = False):
    """
    Проверяет подписки одного пользователя.
    Отслеживает изменения и подтверждает отписки.
    extended=True — проверка всех диалогов включая архив и чаты с активностью.
    """
    client = None
    user_id = user['user_id']
    
    try:
        client = await get_user_client(user)

        if not await client.is_user_authorized():
            monitor_logger.warning(f"⚠️ Пользователь {user_id} не авторизован")
            return

        banned_set = get_banned_set()

        if not banned_set:
            monitor_logger.warning("⚠️ Список запрещённых ресурсов пуст!")
            return

        # Проверяем подписки
        if extended:
            forbidden, scanned, participated = await check_user_subscriptions_extended(
                client, banned_set, user_id
            )
            monitor_logger.info(
                f"📋 Расширенная проверка {user_id}: чатов {scanned}, "
                f"с активностью {participated}, нарушений {len(forbidden)}"
            )
        else:
            forbidden = await check_user_subscriptions(client, banned_set, user_id)
        
        all_violations = load_violations()
        user_record = _get_user_record(all_violations, user_id)
        prev_violations = set(user_record["violations"])

        current_violations = set(f"{res['type']}:{res['id']}" for res in forbidden)
        new_violations = current_violations - prev_violations
        fixed_violations = prev_violations - current_violations
        ongoing_violations = current_violations & prev_violations

        if new_violations:
            new_forbidden = [
                res for res in forbidden
                if f"{res['type']}:{res['id']}" in new_violations
            ]
            monitor_logger.info(
                f"🔔 У пользователя {user_id} найдено {len(new_forbidden)} НОВЫХ запрещённых подписок"
            )
            await send_notification_with_buttons(user_id, new_forbidden, is_reminder=False)
            await _notify_staff_banned(user_id, new_forbidden)
            user_record["last_reminder"] = datetime.now().isoformat()

        elif ongoing_violations and _should_send_daily_reminder(user_record.get("last_reminder")):
            ongoing_forbidden = [
                res for res in forbidden
                if f"{res['type']}:{res['id']}" in ongoing_violations
            ]
            monitor_logger.info(
                f"🔁 Ежедневное напоминание пользователю {user_id}: "
                f"{len(ongoing_forbidden)} подписок"
            )
            await send_notification_with_buttons(
                user_id, ongoing_forbidden, is_reminder=True
            )
            user_record["last_reminder"] = datetime.now().isoformat()

        if prev_violations and not current_violations:
            monitor_logger.info(f"🎉 Пользователь {user_id} исправил ВСЕ нарушения!")
            await send_all_clear_notification(user_id)
            user_record["last_reminder"] = None

        user_record["violations"] = list(current_violations)
        all_violations[str(user_id)] = user_record
        save_violations(all_violations)
        
        if not forbidden:
            monitor_logger.info(f"✅ У пользователя {user_id} запрещённых подписок не найдено")

    except Exception as e:
        monitor_logger.error(f"❌ Ошибка мониторинга пользователя {user_id}: {e}")
    finally:
        if client and not is_keep_alive(user_id):
            await disconnect_user(user_id)


async def monitor_all_users_once():
    """
    Однократная проверка всех пользователей (вызывается планировщиком).
    """
    monitor_logger.info("🔍 Начало проверки подписок всех пользователей...")

    from db.database import get_registered_users

    users = await get_registered_users()

    if not users:
        monitor_logger.info("ℹ️ Нет зарегистрированных пользователей")
        return

    monitor_logger.info(f"👥 Найдено пользователей: {len(users)}")

    for user in users:
        await monitor_single_user(user)
        await asyncio.sleep(2)

    monitor_logger.info("✅ Проверка подписок завершена")