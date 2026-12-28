import sqlite3
from dataclasses import dataclass


@dataclass(slots=True)
class StarboardConfig:
    guild_id: int
    channel_id: int | None = None
    emoji: str = "⭐"
    threshold: int = 3
    self_star: bool = False


class StarboardStore:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS starboard_config (
                guild_id   INTEGER PRIMARY KEY,
                channel_id INTEGER,
                emoji      TEXT NOT NULL DEFAULT '⭐',
                threshold  INTEGER NOT NULL DEFAULT 3,
                self_star  INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS starboard_posts (
                source_msg_id INTEGER PRIMARY KEY,
                guild_id      INTEGER NOT NULL,
                star_msg_id   INTEGER NOT NULL,
                count         INTEGER NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS idx_starboard_posts_star
                ON starboard_posts (star_msg_id);
            """
        )
        self.conn.commit()

    def get_config(self, guild_id: int | None) -> StarboardConfig:
        if not guild_id:
            return StarboardConfig(guild_id=0)
        row = self.conn.execute(
            "SELECT guild_id, channel_id, emoji, threshold, self_star "
            "FROM starboard_config WHERE guild_id = ?",
            (guild_id,),
        ).fetchone()
        if not row:
            return StarboardConfig(guild_id=guild_id)
        return StarboardConfig(
            guild_id=row[0],
            channel_id=row[1],
            emoji=row[2] or "⭐",
            threshold=max(1, min(25, int(row[3] or 3))),
            self_star=bool(row[4]),
        )

    def update_config(
        self,
        guild_id: int,
        *,
        channel_id: int | None = ...,  # type: ignore[assignment]
        emoji: str | None = None,
        threshold: int | None = None,
        self_star: bool | None = None,
    ) -> StarboardConfig:
        cfg = self.get_config(guild_id)
        if channel_id is not ...:
            cfg.channel_id = channel_id
        if emoji is not None:
            cfg.emoji = emoji.strip()[:64] or "⭐"
        if threshold is not None:
            cfg.threshold = max(1, min(25, int(threshold)))
        if self_star is not None:
            cfg.self_star = bool(self_star)

        self.conn.execute(
            """
            INSERT INTO starboard_config (guild_id, channel_id, emoji, threshold, self_star)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET
                channel_id = excluded.channel_id,
                emoji = excluded.emoji,
                threshold = excluded.threshold,
                self_star = excluded.self_star
            """,
            (cfg.guild_id, cfg.channel_id, cfg.emoji, cfg.threshold, int(cfg.self_star)),
        )
        self.conn.commit()
        return cfg

    def get_post(self, source_msg_id: int) -> tuple[int, int] | None:
        row = self.conn.execute(
            "SELECT star_msg_id, count FROM starboard_posts WHERE source_msg_id = ?",
            (source_msg_id,),
        ).fetchone()
        return (int(row[0]), int(row[1])) if row else None

    def upsert_post(self, source_msg_id: int, guild_id: int, star_msg_id: int, count: int) -> None:
        self.conn.execute(
            """
            INSERT INTO starboard_posts (source_msg_id, guild_id, star_msg_id, count)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(source_msg_id) DO UPDATE SET
                star_msg_id = excluded.star_msg_id,
                count = excluded.count
            """,
            (source_msg_id, guild_id, star_msg_id, count),
        )
        self.conn.commit()

    def delete_post(self, source_msg_id: int) -> None:
        self.conn.execute("DELETE FROM starboard_posts WHERE source_msg_id = ?", (source_msg_id,))
        self.conn.commit()


def get_starboard_store(bot) -> StarboardStore:
    if not hasattr(bot, "_starboard_store"):
        bot._starboard_store = StarboardStore(bot.db.conn)
    return bot._starboard_store
