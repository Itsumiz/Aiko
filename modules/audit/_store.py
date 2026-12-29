import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime


@dataclass(slots=True)
class AuditConfig:
    guild_id: int
    channel_id: int | None = None
    track_invites: bool = True
    track_audit: bool = True


class AuditStore:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS audit_config (
                guild_id      INTEGER PRIMARY KEY,
                channel_id    INTEGER,
                track_invites INTEGER NOT NULL DEFAULT 1,
                track_audit   INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE IF NOT EXISTS invite_joins (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id    INTEGER NOT NULL,
                member_id   INTEGER NOT NULL,
                inviter_id  INTEGER,
                code        TEXT NOT NULL,
                joined_at   INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_invite_joins_guild
                ON invite_joins (guild_id, inviter_id);
            """
        )
        self.conn.commit()

    def get_config(self, guild_id: int | None) -> AuditConfig:
        if not guild_id:
            return AuditConfig(0)
        row = self.conn.execute(
            "SELECT guild_id, channel_id, track_invites, track_audit FROM audit_config WHERE guild_id = ?",
            (guild_id,),
        ).fetchone()
        if not row:
            return AuditConfig(guild_id)
        return AuditConfig(int(row[0]), row[1], bool(row[2]), bool(row[3]))

    def update_config(self, guild_id: int, **kwargs) -> AuditConfig:
        cfg = self.get_config(guild_id)
        for k, v in kwargs.items():
            if hasattr(cfg, k):
                setattr(cfg, k, v)
        self.conn.execute(
            """
            INSERT INTO audit_config (guild_id, channel_id, track_invites, track_audit)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET
                channel_id = excluded.channel_id,
                track_invites = excluded.track_invites,
                track_audit = excluded.track_audit
            """,
            (guild_id, cfg.channel_id, int(cfg.track_invites), int(cfg.track_audit)),
        )
        self.conn.commit()
        return cfg

    def record_join(self, guild_id: int, member_id: int, inviter_id: int | None, code: str) -> None:
        now = int(datetime.now(UTC).timestamp())
        self.conn.execute(
            "INSERT INTO invite_joins (guild_id, member_id, inviter_id, code, joined_at) VALUES (?, ?, ?, ?, ?)",
            (guild_id, member_id, inviter_id, code[:32], now),
        )
        self.conn.commit()

    def top_inviters(self, guild_id: int, *, limit: int = 10) -> list[tuple[int, int]]:
        rows = self.conn.execute(
            "SELECT inviter_id, COUNT(*) AS cnt FROM invite_joins "
            "WHERE guild_id = ? AND inviter_id IS NOT NULL "
            "GROUP BY inviter_id ORDER BY cnt DESC LIMIT ?",
            (guild_id, limit),
        ).fetchall()
        return [(int(r[0]), int(r[1])) for r in rows]


def get_audit_store(bot) -> AuditStore:
    if not hasattr(bot, "_audit_store"):
        bot._audit_store = AuditStore(bot.db.conn)
    return bot._audit_store
