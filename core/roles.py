"""Роли: главный админ, админ, менеджер."""
import os

# Типы оповещений
ALERT_TRIGGER = "trigger"
ALERT_BANNED = "banned_channel"
ALERT_SYSTEM = "system"

ALERT_TYPES = {
    ALERT_TRIGGER: "🎯 Триггер-слова",
    ALERT_BANNED: "🚨 Запрещённые подписки",
    ALERT_SYSTEM: "⚙️ Системные события",
}


def _parse_ids(env_key: str) -> set[int]:
    return {
        int(x.strip())
        for x in os.getenv(env_key, '').split(',')
        if x.strip().isdigit()
    }


def get_super_admin_ids() -> set[int]:
    return _parse_ids('SUPER_ADMIN_IDS')


def get_admin_ids() -> set[int]:
    return _parse_ids('ADMIN_IDS')


def is_super_admin(user_id: int) -> bool:
    return user_id in get_super_admin_ids()


def is_env_admin(user_id: int) -> bool:
    return user_id in get_admin_ids()


async def is_manager(user_id: int) -> bool:
    from db.database import is_manager_in_db
    return await is_manager_in_db(user_id)


async def is_admin(user_id: int) -> bool:
    """Главный админ или обычный админ."""
    return is_super_admin(user_id) or is_env_admin(user_id)


async def can_access_admin_panel(user_id: int) -> bool:
    return await is_admin(user_id)


async def can_manage_managers(user_id: int) -> bool:
    return await is_admin(user_id)
