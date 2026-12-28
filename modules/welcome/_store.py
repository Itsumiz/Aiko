import sqlite3
from dataclasses import dataclass

DEFAULT_WELCOME = "Welcome {user} to **{server}**! You are member `#{count}`."
DEFAULT_LEAVE = "**{username}** left **{server}** (`{count}` members left)."


@dataclass(slots=True)
class WelcomeConfig:
    guild_id: int
    welcome_channel_id: int | None = None
    leave_channel_id: int | None = None
    welcome_msg: str = DEFAULT_WELCOME
    leave_msg: str = DEFAULT_LEAVE
    autorole_human_id: int | None = None
    autorole_bot_id: int | None = None
    enabled_welcome: bool = True
    enabled_leave: bool = False


class WelcomeStore:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS welcome_config (
                guild_id           INTEGER PRIMARY KEY,
                welcome_channel_id INTEGER,
                leave_channel_id   INTEGER,
                welcome_msg        TEXT NOT NULL DEFAULT '',
                leave_msg          TEXT NOT NULL DEFAULT '',
                autorole_human_id  INTEGER,
                autorole_bot_id    INTEGER,
                enabled_welcome    INTEGER NOT NULL DEFAULT 1,
                enabled_leave      INTEGER NOT NULL DEFAULT 0
            );
            """
        )
        self.conn.commit()

    def get(self, guild_id: int | None) -> WelcomeConfig:
        if not guild_id:
            return WelcomeConfig(guild_id=0)
        row = self.conn.execute(
            "SELECT guild_id, welcome_channel_id, leave_channel_id, welcome_msg, leave_msg, "
            "autorole_human_id, autorole_bot_id, enabled_welcome, enabled_leave "
            "FROM welcome_config WHERE guild_id = ?",
            (guild_id,),
        ).fetchone()
        if not row:
            return WelcomeConfig(guild_id=guild_id)
        return WelcomeConfig(
            guild_id=row[0],
            welcome_channel_id=row[1],
            leave_channel_id=row[2],
            welcome_msg=row[3] or DEFAULT_WELCOME,
            leave_msg=row[4] or DEFAULT_LEAVE,
            autorole_human_id=row[5],
            autorole_bot_id=row[6],
            enabled_welcome=bool(row[7]),
            enabled_leave=bool(row[8]),
        )

    def update(
        self,
        guild_id: int,
        *,
        welcome_channel_id: int | None = ...,  # type: ignore[assignment]
        leave_channel_id: int | None = ...,  # type: ignore[assignment]
        welcome_msg: str | None = None,
        leave_msg: str | None = None,
        autorole_human_id: int | None = ...,  # type: ignore[assignment]
        autorole_bot_id: int | None = ...,  # type: ignore[assignment]
        enabled_welcome: bool | None = None,
        enabled_leave: bool | None = None,
    ) -> WelcomeConfig:
        cfg = self.get(guild_id)
        if welcome_channel_id is not ...:
            cfg.welcome_channel_id = welcome_channel_id
        if leave_channel_id is not ...:
            cfg.leave_channel_id = leave_channel_id
        if welcome_msg is not None:
            cfg.welcome_msg = (welcome_msg.strip() or DEFAULT_WELCOME)[:500]
        if leave_msg is not None:
            cfg.leave_msg = (leave_msg.strip() or DEFAULT_LEAVE)[:500]
        if autorole_human_id is not ...:
            cfg.autorole_human_id = autorole_human_id
        if autorole_bot_id is not ...:
            cfg.autorole_bot_id = autorole_bot_id
        if enabled_welcome is not None:
            cfg.enabled_welcome = bool(enabled_welcome)
        if enabled_leave is not None:
            cfg.enabled_leave = bool(enabled_leave)

        self.conn.execute(
            """
            INSERT INTO welcome_config (
                guild_id, welcome_channel_id, leave_channel_id, welcome_msg, leave_msg,
                autorole_human_id, autorole_bot_id, enabled_welcome, enabled_leave
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET
                welcome_channel_id = excluded.welcome_channel_id,
                leave_channel_id = excluded.leave_channel_id,
                welcome_msg = excluded.welcome_msg,
                leave_msg = excluded.leave_msg,
                autorole_human_id = excluded.autorole_human_id,
                autorole_bot_id = excluded.autorole_bot_id,
                enabled_welcome = excluded.enabled_welcome,
                enabled_leave = excluded.enabled_leave
            """,
            (
                cfg.guild_id,
                cfg.welcome_channel_id,
                cfg.leave_channel_id,
                cfg.welcome_msg,
                cfg.leave_msg,
                cfg.autorole_human_id,
                cfg.autorole_bot_id,
                int(cfg.enabled_welcome),
                int(cfg.enabled_leave),
            ),
        )
        self.conn.commit()
        return cfg


def get_welcome_store(bot) -> WelcomeStore:
    if not hasattr(bot, "_welcome_store"):
        bot._welcome_store = WelcomeStore(bot.db.conn)
    return bot._welcome_store
