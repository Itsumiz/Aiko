import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime


@dataclass(slots=True)
class SuggestionRecord:
    message_id: int
    guild_id: int
    channel_id: int
    number: int
    author_id: int
    content: str
    status: str = "open"
    staff_id: int | None = None
    staff_note: str = ""
    created_at: int = 0


class SuggestionStore:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS suggestion_config (
                guild_id   INTEGER PRIMARY KEY,
                channel_id INTEGER,
                counter    INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS suggestions (
                message_id INTEGER PRIMARY KEY,
                guild_id   INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                number     INTEGER NOT NULL,
                author_id  INTEGER NOT NULL,
                content    TEXT NOT NULL,
                status     TEXT NOT NULL DEFAULT 'open',
                staff_id   INTEGER,
                staff_note TEXT NOT NULL DEFAULT '',
                created_at INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS suggestion_votes (
                message_id INTEGER NOT NULL,
                user_id    INTEGER NOT NULL,
                vote       INTEGER NOT NULL,
                PRIMARY KEY (message_id, user_id),
                FOREIGN KEY (message_id) REFERENCES suggestions(message_id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_suggestions_guild_num
                ON suggestions (guild_id, number);
            """
        )
        self.conn.commit()

    def get_channel_id(self, guild_id: int | None) -> int | None:
        if not guild_id:
            return None
        row = self.conn.execute(
            "SELECT channel_id FROM suggestion_config WHERE guild_id = ?",
            (guild_id,),
        ).fetchone()
        return row[0] if row else None

    def set_channel_id(self, guild_id: int, channel_id: int | None) -> None:
        self.conn.execute(
            """
            INSERT INTO suggestion_config (guild_id, channel_id, counter)
            VALUES (?, ?, 0)
            ON CONFLICT(guild_id) DO UPDATE SET channel_id = excluded.channel_id
            """,
            (guild_id, channel_id),
        )
        self.conn.commit()

    def next_number(self, guild_id: int) -> int:
        row = self.conn.execute(
            "SELECT counter FROM suggestion_config WHERE guild_id = ?",
            (guild_id,),
        ).fetchone()
        num = (row[0] if row else 0) + 1
        self.conn.execute(
            """
            INSERT INTO suggestion_config (guild_id, channel_id, counter)
            VALUES (?, NULL, ?)
            ON CONFLICT(guild_id) DO UPDATE SET counter = excluded.counter
            """,
            (guild_id, num),
        )
        self.conn.commit()
        return num

    def create(
        self,
        *,
        message_id: int,
        guild_id: int,
        channel_id: int,
        number: int,
        author_id: int,
        content: str,
    ) -> SuggestionRecord:
        now = int(datetime.now(UTC).timestamp())
        clean = content.strip()[:1500]
        rec = SuggestionRecord(message_id, guild_id, channel_id, number, author_id, clean, "open", None, "", now)
        self.conn.execute(
            "INSERT INTO suggestions "
            "(message_id, guild_id, channel_id, number, author_id, content, status, staff_id, staff_note, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, 'open', NULL, '', ?)",
            (message_id, guild_id, channel_id, number, author_id, clean, now),
        )
        self.conn.commit()
        return rec

    def get(self, message_id: int | None) -> SuggestionRecord | None:
        if not message_id:
            return None
        row = self.conn.execute(
            "SELECT message_id, guild_id, channel_id, number, author_id, content, "
            "status, staff_id, staff_note, created_at FROM suggestions WHERE message_id = ?",
            (message_id,),
        ).fetchone()
        return SuggestionRecord(*row) if row else None

    def get_by_number(self, guild_id: int, number: int) -> SuggestionRecord | None:
        row = self.conn.execute(
            "SELECT message_id, guild_id, channel_id, number, author_id, content, "
            "status, staff_id, staff_note, created_at FROM suggestions "
            "WHERE guild_id = ? AND number = ?",
            (guild_id, number),
        ).fetchone()
        return SuggestionRecord(*row) if row else None

    def toggle_vote(self, message_id: int, user_id: int, vote: int) -> tuple[int, int]:
        """Toggle or switch a user's vote (+1 / -1) and return (upvotes, downvotes)."""
        row = self.conn.execute(
            "SELECT vote FROM suggestion_votes WHERE message_id = ? AND user_id = ?",
            (message_id, user_id),
        ).fetchone()
        if row and row[0] == vote:
            self.conn.execute(
                "DELETE FROM suggestion_votes WHERE message_id = ? AND user_id = ?",
                (message_id, user_id),
            )
        else:
            self.conn.execute(
                """
                INSERT INTO suggestion_votes (message_id, user_id, vote)
                VALUES (?, ?, ?)
                ON CONFLICT(message_id, user_id) DO UPDATE SET vote = excluded.vote
                """,
                (message_id, user_id, vote),
            )
        self.conn.commit()
        return self.vote_counts(message_id)

    def vote_counts(self, message_id: int | None) -> tuple[int, int]:
        if not message_id:
            return 0, 0
        rows = self.conn.execute(
            "SELECT vote, COUNT(*) FROM suggestion_votes WHERE message_id = ? GROUP BY vote",
            (message_id,),
        ).fetchall()
        counts = dict(rows)
        return int(counts.get(1, 0)), int(counts.get(-1, 0))

    def set_decision(
        self,
        message_id: int,
        status: str,
        *,
        staff_id: int | None,
        note: str = "",
    ) -> SuggestionRecord | None:
        self.conn.execute(
            "UPDATE suggestions SET status = ?, staff_id = ?, staff_note = ? WHERE message_id = ?",
            (status, staff_id, note.strip()[:300], message_id),
        )
        self.conn.commit()
        return self.get(message_id)


def get_suggestion_store(bot) -> SuggestionStore:
    if not hasattr(bot, "_suggestion_store"):
        bot._suggestion_store = SuggestionStore(bot.db.conn)
    return bot._suggestion_store
