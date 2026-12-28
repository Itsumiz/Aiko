import sqlite3
from dataclasses import dataclass


@dataclass(slots=True)
class StickyRecord:
    channel_id: int
    guild_id: int
    title: str
    content: str
    last_message_id: int | None = None
    enabled: bool = True


class StickyStore:
    """SQLite store with in-memory channel cache so on_message never queries disk."""

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self._cache: dict[int, StickyRecord] = {}
        self._init_schema()
        self._load_cache()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS sticky_messages (
                channel_id      INTEGER PRIMARY KEY,
                guild_id        INTEGER NOT NULL,
                title           TEXT NOT NULL DEFAULT 'Notice',
                content         TEXT NOT NULL,
                last_message_id INTEGER,
                enabled         INTEGER NOT NULL DEFAULT 1
            );
            CREATE INDEX IF NOT EXISTS idx_sticky_guild ON sticky_messages (guild_id);
            """
        )
        self.conn.commit()

    def _load_cache(self) -> None:
        rows = self.conn.execute(
            "SELECT channel_id, guild_id, title, content, last_message_id, enabled "
            "FROM sticky_messages"
        ).fetchall()
        for r in rows:
            self._cache[r[0]] = StickyRecord(r[0], r[1], r[2], r[3], r[4], bool(r[5]))

    def get(self, channel_id: int | None) -> StickyRecord | None:
        if not channel_id:
            return None
        return self._cache.get(channel_id)

    def list_guild(self, guild_id: int) -> list[StickyRecord]:
        return [rec for rec in self._cache.values() if rec.guild_id == guild_id]

    def set_sticky(
        self,
        *,
        channel_id: int,
        guild_id: int,
        title: str,
        content: str,
        last_message_id: int | None = None,
    ) -> StickyRecord:
        clean_title = (title.strip() or "Notice")[:80]
        clean_content = content.strip()[:1500]
        if not clean_content:
            raise ValueError("Sticky content cannot be empty.")
        rec = StickyRecord(channel_id, guild_id, clean_title, clean_content, last_message_id, True)
        self.conn.execute(
            """
            INSERT INTO sticky_messages (channel_id, guild_id, title, content, last_message_id, enabled)
            VALUES (?, ?, ?, ?, ?, 1)
            ON CONFLICT(channel_id) DO UPDATE SET
                title = excluded.title,
                content = excluded.content,
                last_message_id = excluded.last_message_id,
                enabled = 1
            """,
            (channel_id, guild_id, clean_title, clean_content, last_message_id),
        )
        self.conn.commit()
        self._cache[channel_id] = rec
        return rec

    def set_last_message(self, channel_id: int, message_id: int | None) -> None:
        rec = self._cache.get(channel_id)
        if not rec:
            return
        rec.last_message_id = message_id
        self.conn.execute(
            "UPDATE sticky_messages SET last_message_id = ? WHERE channel_id = ?",
            (message_id, channel_id),
        )
        self.conn.commit()

    def toggle(self, channel_id: int) -> StickyRecord | None:
        rec = self._cache.get(channel_id)
        if not rec:
            return None
        rec.enabled = not rec.enabled
        self.conn.execute(
            "UPDATE sticky_messages SET enabled = ? WHERE channel_id = ?",
            (int(rec.enabled), channel_id),
        )
        self.conn.commit()
        return rec

    def delete(self, channel_id: int) -> bool:
        existed = channel_id in self._cache
        self._cache.pop(channel_id, None)
        cur = self.conn.execute("DELETE FROM sticky_messages WHERE channel_id = ?", (channel_id,))
        self.conn.commit()
        return existed or cur.rowcount > 0


def get_sticky_store(bot) -> StickyStore:
    if not hasattr(bot, "_sticky_store"):
        bot._sticky_store = StickyStore(bot.db.conn)
    return bot._sticky_store
