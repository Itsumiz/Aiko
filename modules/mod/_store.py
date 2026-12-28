import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime


@dataclass(slots=True)
class WarningRecord:
    warn_id: int
    guild_id: int
    user_id: int
    mod_id: int
    reason: str
    created_at: int


class ModStore:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS warnings (
                warn_id    INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id   INTEGER NOT NULL,
                user_id    INTEGER NOT NULL,
                mod_id     INTEGER NOT NULL,
                reason     TEXT NOT NULL,
                created_at INTEGER NOT NULL
            )
            """
        )
        self.conn.commit()

    def add_warning(self, guild_id: int, user_id: int, mod_id: int, reason: str) -> WarningRecord:
        ts = int(datetime.now(UTC).timestamp())
        cur = self.conn.execute(
            "INSERT INTO warnings (guild_id, user_id, mod_id, reason, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (guild_id, user_id, mod_id, reason, ts),
        )
        self.conn.commit()
        return WarningRecord(cur.lastrowid, guild_id, user_id, mod_id, reason, ts)

    def list_warnings(self, guild_id: int, user_id: int) -> list[WarningRecord]:
        rows = self.conn.execute(
            "SELECT warn_id, guild_id, user_id, mod_id, reason, created_at "
            "FROM warnings WHERE guild_id = ? AND user_id = ? ORDER BY warn_id DESC",
            (guild_id, user_id),
        ).fetchall()
        return [WarningRecord(*row) for row in rows]

    def delete_warning(self, guild_id: int, warn_id: int) -> bool:
        cur = self.conn.execute(
            "DELETE FROM warnings WHERE guild_id = ? AND warn_id = ?",
            (guild_id, warn_id),
        )
        self.conn.commit()
        return cur.rowcount > 0

    def clear_warnings(self, guild_id: int, user_id: int) -> int:
        cur = self.conn.execute(
            "DELETE FROM warnings WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        )
        self.conn.commit()
        return cur.rowcount


def get_mod_store(bot) -> ModStore:
    if not hasattr(bot, "_mod_store"):
        bot._mod_store = ModStore(bot.db.conn)
    return bot._mod_store
