"""
Очистка следов пользователя в запрещённом чате и выход из него.
Работает только для чатов, где сессия ещё имеет доступ.
"""
import asyncio
from telethon import TelegramClient
from telethon.errors import ChatAdminRequiredError, MessageDeleteForbiddenError
from telethon.tl.functions.channels import LeaveChannelRequest
from telethon.tl.functions.messages import SendReactionRequest
from utils.logger import monitor_logger

BATCH_SIZE = 100
MESSAGE_SCAN_LIMIT = 500
REACTION_SCAN_LIMIT = 300


async def _delete_own_messages(client: TelegramClient, entity) -> tuple[int, int]:
    deleted = 0
    failed = 0
    batch = []

    try:
        async for msg in client.iter_messages(entity, from_user='me', limit=MESSAGE_SCAN_LIMIT):
            batch.append(msg.id)
            if len(batch) >= BATCH_SIZE:
                ok, fail = await _delete_batch(client, entity, batch)
                deleted += ok
                failed += fail
                batch = []
                await asyncio.sleep(0.5)
    except Exception as e:
        monitor_logger.warning(f"Ошибка перебора сообщений: {e}")

    if batch:
        ok, fail = await _delete_batch(client, entity, batch)
        deleted += ok
        failed += fail

    return deleted, failed


async def _delete_batch(client: TelegramClient, entity, ids: list) -> tuple[int, int]:
    try:
        await client.delete_messages(entity, ids)
        return len(ids), 0
    except MessageDeleteForbiddenError:
        return 0, len(ids)
    except Exception as e:
        monitor_logger.warning(f"Не удалось удалить пачку: {e}")
        return 0, len(ids)


async def _remove_own_reactions(client: TelegramClient, entity) -> int:
    removed = 0
    me = await client.get_me()
    my_id = me.id

    try:
        async for msg in client.iter_messages(entity, limit=REACTION_SCAN_LIMIT):
            if not msg.reactions:
                continue
            has_mine = False
            for recent in (msg.reactions.recent_reactions or []):
                peer = getattr(recent, 'peer_id', None)
                if peer and getattr(peer, 'user_id', None) == my_id:
                    has_mine = True
                    break
            if not has_mine:
                continue
            try:
                await client(SendReactionRequest(
                    peer=entity,
                    msg_id=msg.id,
                    reaction=[],
                ))
                removed += 1
                await asyncio.sleep(0.3)
            except Exception:
                pass
    except Exception as e:
        monitor_logger.warning(f"Ошибка снятия реакций: {e}")

    return removed


async def leave_chat(client: TelegramClient, entity) -> bool:
    try:
        if getattr(entity, 'broadcast', False) or getattr(entity, 'megagroup', False):
            await client(LeaveChannelRequest(entity))
        else:
            await client.delete_dialog(entity)
        return True
    except Exception as e:
        monitor_logger.error(f"Ошибка выхода из чата: {e}")
        return False


async def cleanup_chat_and_leave(client: TelegramClient, entity) -> dict:
    """Удаляет свои сообщения, снимает реакции (где возможно) и выходит из чата."""
    deleted_msgs, failed_msgs = await _delete_own_messages(client, entity)
    removed_reactions = await _remove_own_reactions(client, entity)
    left = await leave_chat(client, entity)

    return {
        'deleted_msgs': deleted_msgs,
        'failed_msgs': failed_msgs,
        'removed_reactions': removed_reactions,
        'left': left,
    }


async def run_cleanup_for_user(user: dict, chat_id: int, cleanup_messages: bool = True) -> dict:
    """
    Подключается к сессии пользователя и выполняет очистку/выход.
    cleanup_messages=False — только выход без удаления.
    """
    from telethon.sessions import StringSession
    from utils.crypto import decrypt_field, decrypt_session

    client = None
    try:
        session_data = decrypt_session(user['session_data'])
        client = TelegramClient(
            StringSession(session_data),
            user['api_id'],
            decrypt_field(user['api_hash']),
        )
        await client.connect()
        if not await client.is_user_authorized():
            return {'error': 'Сессия не авторизована'}

        entity = await client.get_entity(int(chat_id))

        if cleanup_messages:
            result = await cleanup_chat_and_leave(client, entity)
        else:
            left = await leave_chat(client, entity)
            result = {
                'deleted_msgs': 0,
                'failed_msgs': 0,
                'removed_reactions': 0,
                'left': left,
            }

        result['title'] = getattr(entity, 'title', None) or str(chat_id)
        return result

    except Exception as e:
        monitor_logger.error(f"Ошибка cleanup chat {chat_id}: {e}")
        return {'error': str(e)}
    finally:
        if client and client.is_connected():
            await client.disconnect()
