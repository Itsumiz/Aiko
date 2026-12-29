import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime


@dataclass(slots=True)
class TempBanRecord:
    guild_id: int
    user_id: int
    mod_id: int
    reason: str
    expires_at: int
    created_at: int


@dataclass(slots=True)
class ModNoteRecord:
    note_id: int
    guild_id: int
    user_id: int
    mod_id: int
    content: str
    created_at: int


class ModPlusStore:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS tempbans (
                guild_id   INTEGER NOT NULL,
                user_id    INTEGER NOT NULL,
                mod_id     INTEGER NOT NULL,
                reason     TEXT NOT NULL DEFAULT '',
                expires_at INTEGER NOT NULL,
                created_at INTEGER NOT NULL,
                PRIMARY KEY (guild_id, user_id)
            );
            CREATE TABLE IF NOT EXISTS mod_notes (
                note_id    INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id   INTEGER NOT NULL,
                user_id    INTEGER NOT NULL,
                mod_id     INTEGER NOT NULL,
                content    TEXT NOT NULL,
                created_at INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_tempbans_exp ON tempbans (expires_at);
            CREATE INDEX IF NOT EXISTS idx_mod_notes_target ON mod_notes (guild_id, user_id, created_at DESC);
            """
        )
        self.conn.commit()

    def set_tempban(
        self,
        guild_id: int,
        user_id: int,
        mod_id: int,
        reason: str,
        expires_at: int,
    ) -> TempBanRecord:
        now = int(datetime.now(UTC).timestamp())
        clean = (reason.strip() or "No reason provided")[:400]
        self.conn.execute(
            """
            INSERT INTO tempbans (guild_id, user_id, mod_id, reason, expires_at, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, user_id) DO UPDATE SET
                mod_id = excluded.mod_id,
                reason = excluded.reason,
                expires_at = excluded.expires_at,
                created_at = excluded.created_at
            """,
            (guild_id, user_id, mod_id, clean, expires_at, now),
        )
        self.conn.commit()
        return TempBanRecord(guild_id, user_id, mod_id, clean, expires_at, now)

    def get_tempban(self, guild_id: int, user_id: int) -> TempBanRecord | None:
        row = self.conn.execute(
            "SELECT guild_id, user_id, mod_id, reason, expires_at, created_at "
            "FROM tempbans WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        ).fetchone()
        return TempBanRecord(*row) if row else None

    def get_due_tempbans(self) -> list[TempBanRecord]:
        now = int(datetime.now(UTC).timestamp())
        rows = self.conn.execute(
            "SELECT guild_id, user_id, mod_id, reason, expires_at, created_at "
            "FROM tempbans WHERE expires_at <= ? ORDER BY expires_at ASC",
            (now,),
        ).fetchall()
        return [TempBanRecord(*r) for r in rows]

    def clear_tempban(self, guild_id: int, user_id: int) -> bool:
        cur = self.conn.execute(
            "DELETE FROM tempbans WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        )
        self.conn.commit()
        return cur.rowcount > 0

    def add_note(self, guild_id: int, user_id: int, mod_id: int, content: str) -> ModNoteRecord:
        now = int(datetime.now(UTC).timestamp())
        clean = content.strip()[:600]
        cur = self.conn.execute(
            "INSERT INTO mod_notes (guild_id, user_id, mod_id, content, created_at) VALUES (?, ?, ?, ?, ?)",
            (guild_id, user_id, mod_id, clean, now),
        )
        self.conn.commit()
        return ModNoteRecord(int(cur.lastrowid), guild_id, user_id, mod_id, clean, now)

    def list_notes(self, guild_id: int, user_id: int, *, limit: int = 25) -> list[ModNoteRecord]:
        rows = self.conn.execute(
            "SELECT note_id, guild_id, user_id, mod_id, content, created_at "
            "FROM mod_notes WHERE guild_id = ? AND user_id = ? ORDER BY created_at DESC LIMIT ?",
            (guild_id, user_id, limit),
        ).fetchall()
        return [ModNoteRecord(*r) for r in rows]

    def delete_note(self, guild_id: int, note_id: int) -> bool:
        cur = self.conn.execute(
            "DELETE FROM mod_notes WHERE guild_id = ? AND note_id = ?",
            (guild_id, note_id),
        )
        self.conn.commit()
        return cur.rowcount > 0


def get_modplus_store(bot) -> ModPlusStore:
    if not hasattr(bot, "_modplus_store"):
        bot._modplus_store = ModPlusStore(bot.db.conn)
    return bot._modplus_store
