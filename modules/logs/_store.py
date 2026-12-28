import json
import sqlite3
from dataclasses import dataclass, field

import discord

from core import ui

LOG_EVENTS: dict[str, str] = {
    "messages": "Messages",
    "members": "Members",
    "mod": "Moderation",
    "voice": "Voice",
    "server": "Server",
}


@dataclass(slots=True)
class LogConfig:
    guild_id: int
    channel_id: int | None = None
    enabled: set[str] = field(default_factory=lambda: set(LOG_EVENTS))


class LogStore:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self._cache: dict[int, LogConfig] = {}
        self._init_schema()
        self._load_cache()

    def _init_schema(self) -> None:
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS log_config (
                guild_id   INTEGER PRIMARY KEY,
                channel_id INTEGER,
                events     TEXT NOT NULL
            )
            """
        )
        self.conn.commit()

    def _load_cache(self) -> None:
        rows = self.conn.execute(
            "SELECT guild_id, channel_id, events FROM log_config"
        ).fetchall()
        for guild_id, channel_id, raw in rows:
            try:
                events = set(json.loads(raw))
            except json.JSONDecodeError:
                events = set(LOG_EVENTS)
            self._cache[guild_id] = LogConfig(guild_id, channel_id, events)

    def get(self, guild_id: int | None) -> LogConfig:
        if guild_id is None:
            return LogConfig(0)
        cfg = self._cache.get(guild_id)
        return cfg if cfg else LogConfig(guild_id)

    def _save(self, cfg: LogConfig) -> LogConfig:
        self.conn.execute(
            """
            INSERT INTO log_config (guild_id, channel_id, events)
            VALUES (?, ?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET
                channel_id = excluded.channel_id,
                events = excluded.events
            """,
            (cfg.guild_id, cfg.channel_id, json.dumps(sorted(cfg.enabled))),
        )
        self.conn.commit()
        self._cache[cfg.guild_id] = cfg
        return cfg

    def set_channel(self, guild_id: int, channel_id: int | None) -> LogConfig:
        cfg = self.get(guild_id)
        cfg.channel_id = channel_id
        return self._save(cfg)

    def toggle_event(self, guild_id: int, event_key: str) -> LogConfig:
        cfg = self.get(guild_id)
        if event_key in cfg.enabled:
            cfg.enabled.discard(event_key)
        else:
            cfg.enabled.add(event_key)
        return self._save(cfg)


def get_log_store(bot) -> LogStore:
    if not hasattr(bot, "_log_store"):
        bot._log_store = LogStore(bot.db.conn)
    return bot._log_store


async def send_log(
    bot,
    guild: discord.Guild | None,
    event_key: str,
    title: str,
    body: str,
    *,
    color: int = ui.ACCENT,
    footer: str | None = None,
) -> None:
    """Send a compact Components V2 log entry if logging is enabled for this event."""
    if guild is None:
        return
    cfg = get_log_store(bot).get(guild.id)
    if not cfg.channel_id or event_key not in cfg.enabled:
        return

    channel = guild.get_channel(cfg.channel_id)
    if not isinstance(channel, discord.TextChannel):
        return

    try:
        await channel.send(view=ui.card(title, body, color=color, footer=footer))
    except discord.HTTPException:
        pass
