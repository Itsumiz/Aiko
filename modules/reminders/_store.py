import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime

MAX_REMINDERS_PER_USER = 25


@dataclass(slots=True)
class ReminderRecord:
    id: int
    user_id: int
    channel_id: int | None
    guild_id: int | None
    note: str
    due_at: int
    created_at: int


class ReminderStore:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS reminders (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id    INTEGER NOT NULL,
                channel_id INTEGER,
                guild_id   INTEGER,
                note       TEXT NOT NULL,
                due_at     INTEGER NOT NULL,
                created_at INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_reminders_due ON reminders (due_at);
            CREATE INDEX IF NOT EXISTS idx_reminders_user ON reminders (user_id, due_at);
            """
        )
        self.conn.commit()

    def create(
        self,
        *,
        user_id: int,
        channel_id: int | None,
        guild_id: int | None,
        note: str,
        due_at: int,
    ) -> ReminderRecord:
        count = self.conn.execute(
            "SELECT COUNT(*) FROM reminders WHERE user_id = ?",
            (user_id,),
        ).fetchone()[0]
        if count >= MAX_REMINDERS_PER_USER:
            raise ValueError(f"You can have at most `{MAX_REMINDERS_PER_USER}` active reminders.")

        clean = note.strip()[:500]
        if not clean:
            raise ValueError("Reminder note cannot be empty.")

        now = int(datetime.now(UTC).timestamp())
        cur = self.conn.execute(
            "INSERT INTO reminders (user_id, channel_id, guild_id, note, due_at, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (user_id, channel_id, guild_id, clean, due_at, now),
        )
        self.conn.commit()
        return ReminderRecord(cur.lastrowid, user_id, channel_id, guild_id, clean, due_at, now)

    def list_for_user(self, user_id: int | None) -> list[ReminderRecord]:
        if not user_id:
            return []
        rows = self.conn.execute(
            "SELECT id, user_id, channel_id, guild_id, note, due_at, created_at "
            "FROM reminders WHERE user_id = ? ORDER BY due_at ASC",
            (user_id,),
        ).fetchall()
        return [ReminderRecord(*r) for r in rows]

    def get_due(self) -> list[ReminderRecord]:
        now = int(datetime.now(UTC).timestamp())
        rows = self.conn.execute(
            "SELECT id, user_id, channel_id, guild_id, note, due_at, created_at "
            "FROM reminders WHERE due_at <= ? ORDER BY due_at ASC LIMIT 50",
            (now,),
        ).fetchall()
        return [ReminderRecord(*r) for r in rows]

    def delete(self, reminder_id: int, *, user_id: int | None = None) -> bool:
        if user_id is not None:
            cur = self.conn.execute(
                "DELETE FROM reminders WHERE id = ? AND user_id = ?",
                (reminder_id, user_id),
            )
        else:
            cur = self.conn.execute("DELETE FROM reminders WHERE id = ?", (reminder_id,))
        self.conn.commit()
        return cur.rowcount > 0


def get_reminder_store(bot) -> ReminderStore:
    if not hasattr(bot, "_reminder_store"):
        bot._reminder_store = ReminderStore(bot.db.conn)
    return bot._reminder_store
