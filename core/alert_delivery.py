"""Доставка оповещений с учётом ролей и настроек."""
import asyncio
import os

from dotenv import load_dotenv
from telegram import Bot

from core.roles import (
    ALERT_TYPES,
    ALERT_BANNED,
    ALERT_TRIGGER,
    get_super_admin_ids,
    get_admin_ids,
)
from db.database import (
    get_managers_for_alert_type,
    get_super_admin_pref,
)
from utils.logger import monitor_logger

load_dotenv()
BOT_TOKEN = os.getenv('BOT_TOKEN')


async def get_recipients_for_alert(alert_type: str) -> set[int]:
    """
    Кому отправить оповещение данного типа:
    - менеджеры с делегированием от админа;
    - обычные админы (все типы, кроме главного — у него свои настройки);
    - главный админ — триггеры и запрещённые подписки всегда,
      остальное — только если включил у себя.
    """
    if alert_type not in ALERT_TYPES:
        return set()

    recipients: set[int] = set()
    super_ids = get_super_admin_ids()
    admin_ids = get_admin_ids()

    # Менеджеры по делегированию
    recipients.update(await get_managers_for_alert_type(alert_type))

    # Обычные админы — все оповещения автоматически
    for aid in admin_ids:
        if aid not in super_ids:
            recipients.add(aid)

    # Главный админ — по настройкам; триггеры и запрещённые подписки
    # всегда (критичные оповещения)
    for sid in super_ids:
        if alert_type in (ALERT_TRIGGER, ALERT_BANNED) or await get_super_admin_pref(
            sid, alert_type
        ):
            recipients.add(sid)

    return recipients


async def send_staff_alert(alert_type: str, text: str, parse_mode: str = 'HTML'):
    recipients = await get_recipients_for_alert(alert_type)
    if not recipients:
        monitor_logger.warning(
            f"⚠️ Нет получателей для «{alert_type}» — проверьте SUPER_ADMIN_IDS, "
            f"ADMIN_IDS и «🔔 Мои оповещения»"
        )
        return 0

    bot = Bot(token=BOT_TOKEN)
    sent = 0
    for uid in recipients:
        try:
            await bot.send_message(
                chat_id=uid,
                text=text,
                parse_mode=parse_mode,
                disable_web_page_preview=True,
            )
            sent += 1
            await asyncio.sleep(0.25)
        except Exception as e:
            monitor_logger.error(f"Алерт {alert_type} → {uid}: {e}")
    return sent
