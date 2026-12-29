import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime


@dataclass(slots=True)
class AfkRecord:
    guild_id: int
    user_id: int
    reason: str
    since: int
    prev_nick: str | None = None


@dataclass(slots=True)
class MissedPing:
    id: int
    guild_id: int
    target_id: int
    author_id: int
    channel_id: int
    message_id: int
    snippet: str
    created_at: int


class AfkStore:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self._cache: dict[tuple[int, int], AfkRecord] = {}
        self._init_schema()
        self._load_cache()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS afk_status (
                guild_id  INTEGER NOT NULL,
                user_id   INTEGER NOT NULL,
                reason    TEXT NOT NULL DEFAULT 'AFK',
                since     INTEGER NOT NULL,
                prev_nick TEXT,
                PRIMARY KEY (guild_id, user_id)
            );
            CREATE TABLE IF NOT EXISTS afk_pings (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id   INTEGER NOT NULL,
                target_id  INTEGER NOT NULL,
                author_id  INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                snippet    TEXT NOT NULL DEFAULT '',
                created_at INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_afk_pings_target
                ON afk_pings (guild_id, target_id, created_at DESC);
            """
        )
        self.conn.commit()

    def _load_cache(self) -> None:
        rows = self.conn.execute(
            "SELECT guild_id, user_id, reason, since, prev_nick FROM afk_status"
        ).fetchall()
        for r in rows:
            rec = AfkRecord(int(r[0]), int(r[1]), r[2], int(r[3]), r[4])
            self._cache[(rec.guild_id, rec.user_id)] = rec

    def set_afk(self, guild_id: int, user_id: int, reason: str, prev_nick: str | None = None) -> AfkRecord:
        now = int(datetime.now(UTC).timestamp())
        clean = (reason.strip() or "AFK")[:200]
        rec = AfkRecord(guild_id, user_id, clean, now, prev_nick)
        self.conn.execute(
            """
            INSERT INTO afk_status (guild_id, user_id, reason, since, prev_nick)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, user_id) DO UPDATE SET
                reason = excluded.reason,
                since = excluded.since,
                prev_nick = excluded.prev_nick
            """,
            (guild_id, user_id, clean, now, prev_nick),
        )
        self.conn.commit()
        self._cache[(guild_id, user_id)] = rec
        return rec

    def get_afk(self, guild_id: int, user_id: int) -> AfkRecord | None:
        return self._cache.get((guild_id, user_id))

    def clear_afk(self, guild_id: int, user_id: int) -> tuple[AfkRecord | None, list[MissedPing]]:
        rec = self._cache.pop((guild_id, user_id), None)
        if rec is None:
            return None, []
        rows = self.conn.execute(
            "SELECT id, guild_id, target_id, author_id, channel_id, message_id, snippet, created_at "
            "FROM afk_pings WHERE guild_id = ? AND target_id = ? ORDER BY created_at DESC LIMIT 15",
            (guild_id, user_id),
        ).fetchall()
        pings = [MissedPing(*r) for r in rows]
        self.conn.execute(
            "DELETE FROM afk_status WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        )
        self.conn.execute(
            "DELETE FROM afk_pings WHERE guild_id = ? AND target_id = ?",
            (guild_id, user_id),
        )
        self.conn.commit()
        return rec, pings

    def record_ping(
        self,
        guild_id: int,
        target_id: int,
        author_id: int,
        channel_id: int,
        message_id: int,
        snippet: str,
    ) -> None:
        now = int(datetime.now(UTC).timestamp())
        self.conn.execute(
            "INSERT INTO afk_pings (guild_id, target_id, author_id, channel_id, message_id, snippet, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (guild_id, target_id, author_id, channel_id, message_id, snippet.strip()[:140], now),
        )
        self.conn.commit()


def get_afk_store(bot) -> AfkStore:
    if not hasattr(bot, "_afk_store"):
        bot._afk_store = AfkStore(bot.db.conn)
    return bot._afk_store
