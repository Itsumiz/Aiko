import sqlite3
from dataclasses import dataclass


@dataclass(slots=True)
class BoostConfig:
    guild_id: int
    channel_id: int | None = None
    enabled: bool = True
    allow_custom_roles: bool = True
    anchor_role_id: int | None = None
    message: str = "Thank you {user} for boosting **{server}**! We now have **{boosts}** boosts (Tier {tier})!"


class BoostStore:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS boost_config (
                guild_id           INTEGER PRIMARY KEY,
                channel_id         INTEGER,
                enabled            INTEGER NOT NULL DEFAULT 1,
                allow_custom_roles INTEGER NOT NULL DEFAULT 1,
                anchor_role_id     INTEGER,
                message            TEXT NOT NULL DEFAULT 'Thank you {user} for boosting **{server}**! We now have **{boosts}** boosts (Tier {tier})!'
            );
            CREATE TABLE IF NOT EXISTS booster_roles (
                guild_id INTEGER NOT NULL,
                user_id  INTEGER NOT NULL,
                role_id  INTEGER NOT NULL,
                PRIMARY KEY (guild_id, user_id)
            );
            """
        )
        self.conn.commit()

    def get_config(self, guild_id: int | None) -> BoostConfig:
        if not guild_id:
            return BoostConfig(0)
        row = self.conn.execute(
            "SELECT guild_id, channel_id, enabled, allow_custom_roles, anchor_role_id, message "
            "FROM boost_config WHERE guild_id = ?",
            (guild_id,),
        ).fetchone()
        if not row:
            return BoostConfig(guild_id)
        return BoostConfig(
            guild_id=int(row[0]),
            channel_id=row[1],
            enabled=bool(row[2]),
            allow_custom_roles=bool(row[3]),
            anchor_role_id=row[4],
            message=row[5],
        )

    def update_config(self, guild_id: int, **kwargs) -> BoostConfig:
        cfg = self.get_config(guild_id)
        for k, v in kwargs.items():
            if hasattr(cfg, k):
                setattr(cfg, k, v)
        self.conn.execute(
            """
            INSERT INTO boost_config
            (guild_id, channel_id, enabled, allow_custom_roles, anchor_role_id, message)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET
                channel_id = excluded.channel_id,
                enabled = excluded.enabled,
                allow_custom_roles = excluded.allow_custom_roles,
                anchor_role_id = excluded.anchor_role_id,
                message = excluded.message
            """,
            (
                guild_id,
                cfg.channel_id,
                int(cfg.enabled),
                int(cfg.allow_custom_roles),
                cfg.anchor_role_id,
                cfg.message[:1000],
            ),
        )
        self.conn.commit()
        return cfg

    def get_booster_role(self, guild_id: int, user_id: int) -> int | None:
        row = self.conn.execute(
            "SELECT role_id FROM booster_roles WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        ).fetchone()
        return int(row[0]) if row else None

    def set_booster_role(self, guild_id: int, user_id: int, role_id: int) -> None:
        self.conn.execute(
            """
            INSERT INTO booster_roles (guild_id, user_id, role_id)
            VALUES (?, ?, ?)
            ON CONFLICT(guild_id, user_id) DO UPDATE SET role_id = excluded.role_id
            """,
            (guild_id, user_id, role_id),
        )
        self.conn.commit()

    def clear_booster_role(self, guild_id: int, user_id: int) -> int | None:
        rid = self.get_booster_role(guild_id, user_id)
        if rid is not None:
            self.conn.execute(
                "DELETE FROM booster_roles WHERE guild_id = ? AND user_id = ?",
                (guild_id, user_id),
            )
            self.conn.commit()
        return rid


def get_boost_store(bot) -> BoostStore:
    if not hasattr(bot, "_boost_store"):
        bot._boost_store = BoostStore(bot.db.conn)
    return bot._boost_store
