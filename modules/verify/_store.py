import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime


@dataclass(slots=True)
class VerifyConfig:
    guild_id: int
    verified_role_id: int | None = None
    unverified_role_id: int | None = None
    log_channel_id: int | None = None
    mode: str = "button"  # button | rules | code
    title: str = "Server Verification"
    description: str = "Verify below to unlock full access to the server."
    verified_count: int = 0


class VerifyStore:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS verify_config (
                guild_id           INTEGER PRIMARY KEY,
                verified_role_id   INTEGER,
                unverified_role_id INTEGER,
                log_channel_id     INTEGER,
                mode               TEXT NOT NULL DEFAULT 'button',
                title              TEXT NOT NULL DEFAULT 'Server Verification',
                description        TEXT NOT NULL DEFAULT 'Verify below to unlock full access to the server.',
                verified_count     INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS verify_logs (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id    INTEGER NOT NULL,
                user_id     INTEGER NOT NULL,
                verified_at INTEGER NOT NULL
            );
            """
        )
        self.conn.commit()

    def get(self, guild_id: int | None) -> VerifyConfig:
        if not guild_id:
            return VerifyConfig(0)
        row = self.conn.execute(
            "SELECT guild_id, verified_role_id, unverified_role_id, log_channel_id, "
            "mode, title, description, verified_count FROM verify_config WHERE guild_id = ?",
            (guild_id,),
        ).fetchone()
        if not row:
            return VerifyConfig(guild_id)
        return VerifyConfig(
            guild_id=int(row[0]),
            verified_role_id=row[1],
            unverified_role_id=row[2],
            log_channel_id=row[3],
            mode=row[4],
            title=row[5],
            description=row[6],
            verified_count=int(row[7]),
        )

    def update(self, guild_id: int, **kwargs) -> VerifyConfig:
        cfg = self.get(guild_id)
        for k, v in kwargs.items():
            if hasattr(cfg, k):
                setattr(cfg, k, v)
        self.conn.execute(
            """
            INSERT INTO verify_config
            (guild_id, verified_role_id, unverified_role_id, log_channel_id, mode, title, description, verified_count)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET
                verified_role_id = excluded.verified_role_id,
                unverified_role_id = excluded.unverified_role_id,
                log_channel_id = excluded.log_channel_id,
                mode = excluded.mode,
                title = excluded.title,
                description = excluded.description,
                verified_count = excluded.verified_count
            """,
            (
                guild_id,
                cfg.verified_role_id,
                cfg.unverified_role_id,
                cfg.log_channel_id,
                cfg.mode,
                cfg.title[:100],
                cfg.description[:1200],
                cfg.verified_count,
            ),
        )
        self.conn.commit()
        return cfg

    def record_verified(self, guild_id: int, user_id: int) -> int:
        now = int(datetime.now(UTC).timestamp())
        cfg = self.get(guild_id)
        new_count = cfg.verified_count + 1
        self.update(guild_id, verified_count=new_count)
        self.conn.execute(
            "INSERT INTO verify_logs (guild_id, user_id, verified_at) VALUES (?, ?, ?)",
            (guild_id, user_id, now),
        )
        self.conn.commit()
        return new_count


def get_verify_store(bot) -> VerifyStore:
    if not hasattr(bot, "_verify_store"):
        bot._verify_store = VerifyStore(bot.db.conn)
    return bot._verify_store
