import aiosqlite
import os

DB_PATH = "db/users.db"

# Типы оповещений (синхрон с core.roles)
ALERT_TRIGGER = "trigger"
ALERT_BANNED = "banned_channel"
ALERT_SYSTEM = "system"
ALL_ALERT_TYPES = (ALERT_TRIGGER, ALERT_BANNED, ALERT_SYSTEM)


async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                api_id INTEGER,
                api_hash TEXT,
                session_data TEXT,
                phone TEXT,
                auto_suggest_cleanup INTEGER DEFAULT 0
            )
        """)
        try:
            await db.execute(
                "ALTER TABLE users ADD COLUMN auto_suggest_cleanup INTEGER DEFAULT 0"
            )
        except Exception:
            pass

        await db.execute("""
            CREATE TABLE IF NOT EXISTS trigger_words (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                word TEXT UNIQUE NOT NULL,
                added_by INTEGER,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # Менеджеры (назначаются админом)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS managers (
                user_id INTEGER PRIMARY KEY,
                display_name TEXT,
                added_by INTEGER,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # Какие оповещения получает менеджер
        await db.execute("""
            CREATE TABLE IF NOT EXISTS manager_alert_assignments (
                manager_id INTEGER,
                alert_type TEXT,
                assigned_by INTEGER,
                PRIMARY KEY (manager_id, alert_type)
            )
        """)

        # Настройки оповещений главного админа (по умолчанию выкл)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS super_admin_alert_prefs (
                user_id INTEGER,
                alert_type TEXT,
                enabled INTEGER DEFAULT 0,
                PRIMARY KEY (user_id, alert_type)
            )
        """)

        await _migrate_legacy_recipients(db)
        await db.commit()


async def _migrate_legacy_recipients(db):
    """Перенос старой таблицы alert_recipients → managers + все типы."""
    try:
        async with db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='alert_recipients'"
        ) as c:
            if not await c.fetchone():
                return
        async with db.execute("SELECT user_id, added_by FROM alert_recipients") as c:
            rows = await c.fetchall()
        for row in rows:
            uid, added_by = row[0], row[1]
            await db.execute(
                "INSERT OR IGNORE INTO managers (user_id, added_by) VALUES (?, ?)",
                (uid, added_by),
            )
            for atype in ALL_ALERT_TYPES:
                await db.execute(
                    """INSERT OR IGNORE INTO manager_alert_assignments
                       (manager_id, alert_type, assigned_by) VALUES (?, ?, ?)""",
                    (uid, atype, added_by or 0),
                )
    except Exception:
        pass


async def add_user_if_not_exists(user_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR IGNORE INTO users (user_id) VALUES (?)", (user_id,)
        )
        await db.commit()


async def get_all_users():
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM users") as cursor:
            rows = await cursor.fetchall()
            return [dict(row) for row in rows]


async def get_registered_users():
    users = await get_all_users()
    return [u for u in users if u.get('session_data')]


async def get_auto_suggest_cleanup(user_id: int) -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT auto_suggest_cleanup FROM users WHERE user_id = ?",
            (user_id,),
        ) as cursor:
            row = await cursor.fetchone()
            return bool(row and row[0])


async def set_auto_suggest_cleanup(user_id: int, enabled: bool):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE users SET auto_suggest_cleanup = ? WHERE user_id = ?",
            (1 if enabled else 0, user_id),
        )
        await db.commit()


# --- Триггеры ---

async def get_all_trigger_words() -> list[str]:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT word FROM trigger_words ORDER BY word"
        ) as cursor:
            rows = await cursor.fetchall()
            return [row[0] for row in rows]


async def add_trigger_word(word: str, added_by: int) -> bool:
    word = word.strip().lower()
    if not word or len(word) < 2:
        return False
    async with aiosqlite.connect(DB_PATH) as db:
        try:
            await db.execute(
                "INSERT INTO trigger_words (word, added_by) VALUES (?, ?)",
                (word, added_by),
            )
            await db.commit()
            return True
        except Exception:
            return False


async def remove_trigger_word(word_id: int) -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM trigger_words WHERE id = ?", (word_id,))
        await db.commit()
        return True


async def get_triggers_with_ids() -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT id, word FROM trigger_words ORDER BY word"
        ) as cursor:
            rows = await cursor.fetchall()
            return [dict(row) for row in rows]


# --- Менеджеры ---

async def is_manager_in_db(user_id: int) -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT 1 FROM managers WHERE user_id = ?", (user_id,)
        ) as c:
            return await c.fetchone() is not None


async def add_manager(user_id: int, added_by: int, display_name: str = None) -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        try:
            await db.execute(
                """INSERT OR REPLACE INTO managers (user_id, display_name, added_by)
                   VALUES (?, ?, ?)""",
                (user_id, display_name, added_by),
            )
            await db.commit()
            return True
        except Exception:
            return False


async def remove_manager(user_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM managers WHERE user_id = ?", (user_id,))
        await db.execute(
            "DELETE FROM manager_alert_assignments WHERE manager_id = ?",
            (user_id,),
        )
        await db.commit()


async def get_all_managers() -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT user_id, display_name, added_by FROM managers ORDER BY user_id"
        ) as c:
            return [dict(r) for r in await c.fetchall()]


async def get_manager_assignments(manager_id: int) -> set[str]:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT alert_type FROM manager_alert_assignments WHERE manager_id = ?",
            (manager_id,),
        ) as c:
            return {row[0] for row in await c.fetchall()}


async def set_manager_alert(manager_id: int, alert_type: str, enabled: bool, assigned_by: int):
    async with aiosqlite.connect(DB_PATH) as db:
        if enabled:
            await db.execute(
                """INSERT OR REPLACE INTO manager_alert_assignments
                   (manager_id, alert_type, assigned_by) VALUES (?, ?, ?)""",
                (manager_id, alert_type, assigned_by),
            )
        else:
            await db.execute(
                """DELETE FROM manager_alert_assignments
                   WHERE manager_id = ? AND alert_type = ?""",
                (manager_id, alert_type),
            )
        await db.commit()


async def get_managers_for_alert_type(alert_type: str) -> list[int]:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT manager_id FROM manager_alert_assignments WHERE alert_type = ?",
            (alert_type,),
        ) as c:
            return [row[0] for row in await c.fetchall()]


# --- Настройки главного админа ---

async def get_super_admin_pref(user_id: int, alert_type: str) -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            """SELECT enabled FROM super_admin_alert_prefs
               WHERE user_id = ? AND alert_type = ?""",
            (user_id, alert_type),
        ) as c:
            row = await c.fetchone()
            return bool(row and row[0])


async def set_super_admin_pref(user_id: int, alert_type: str, enabled: bool):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """INSERT OR REPLACE INTO super_admin_alert_prefs
               (user_id, alert_type, enabled) VALUES (?, ?, ?)""",
            (user_id, alert_type, 1 if enabled else 0),
        )
        await db.commit()


async def get_all_super_admin_prefs(user_id: int) -> dict[str, bool]:
    result = {t: False for t in ALL_ALERT_TYPES}
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT alert_type, enabled FROM super_admin_alert_prefs WHERE user_id = ?",
            (user_id,),
        ) as c:
            async for row in c:
                result[row[0]] = bool(row[1])
    return result


# --- Совместимость (удалить использование) ---

def get_env_admin_ids() -> set[int]:
    return {
        int(x.strip())
        for x in os.getenv('ADMIN_IDS', '').split(',')
        if x.strip().isdigit()
    }
