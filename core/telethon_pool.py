"""
Один TelegramClient на пользователя в worker-процессе.

Две отдельные сессии с одним StringSession конфликтуют в Telegram:
проверка подписок отключала клиент триггеров. Пул держит одно соединение.
"""
import asyncio

from telethon import TelegramClient
from telethon.sessions import StringSession

from utils.crypto import decrypt_field, decrypt_session
from utils.logger import monitor_logger

_clients: dict[int, TelegramClient] = {}
_keep_alive: set[int] = set()
_locks: dict[int, asyncio.Lock] = {}


def _lock_for(user_id: int) -> asyncio.Lock:
    if user_id not in _locks:
        _locks[user_id] = asyncio.Lock()
    return _locks[user_id]


def is_keep_alive(user_id: int) -> bool:
    return user_id in _keep_alive


def set_keep_alive(user_id: int, value: bool = True) -> None:
    if value:
        _keep_alive.add(user_id)
    else:
        _keep_alive.discard(user_id)


def get_pooled_client(user_id: int) -> TelegramClient | None:
    client = _clients.get(user_id)
    if client and client.is_connected():
        return client
    return None


async def get_user_client(user: dict) -> TelegramClient:
    """Подключённый клиент для user_id (создаёт или переиспользует)."""
    user_id = user["user_id"]
    async with _lock_for(user_id):
        existing = get_pooled_client(user_id)
        if existing:
            return existing

        session_data = decrypt_session(user["session_data"])
        client = TelegramClient(
            StringSession(session_data),
            user["api_id"],
            decrypt_field(user["api_hash"]),
        )
        await client.connect()
        _clients[user_id] = client
        return client


async def disconnect_user(user_id: int, *, force: bool = False) -> None:
    if user_id in _keep_alive and not force:
        return

    async with _lock_for(user_id):
        client = _clients.pop(user_id, None)
        if client and client.is_connected():
            await client.disconnect()
            monitor_logger.debug(f"Telethon отключён для {user_id}")


async def disconnect_all(*, force: bool = True) -> None:
    for uid in list(_clients.keys()):
        set_keep_alive(uid, False)
        await disconnect_user(uid, force=force)
