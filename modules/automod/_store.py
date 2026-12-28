import json
import sqlite3
from dataclasses import dataclass, field

AUTOMOD_RULES: tuple[tuple[str, str, str], ...] = (
    ("invites", "Invite Blocker", "Block Discord server invite links"),
    ("links", "Link Filter", "Block external http/https URLs"),
    ("mass_mentions", "Mass Mentions", "Block 5+ user/role pings in one message"),
    ("spam", "Spam Throttle", "Catch 5+ messages within 6 seconds"),
    ("caps", "Excessive Caps", "Block 75%+ ALL-CAPS messages (12+ letters)"),
)

ACTIONS: tuple[str, ...] = ("delete", "warn", "timeout")


@dataclass(slots=True)
class AutoModConfig:
    guild_id: int
    invites: bool = False
    links: bool = False
    mass_mentions: bool = False
    spam: bool = False
    caps: bool = False
    action: str = "delete"
    ignored_channels: list[int] = field(default_factory=list)
    ignored_roles: list[int] = field(default_factory=list)

    @property
    def any_enabled(self) -> bool:
        return self.invites or self.links or self.mass_mentions or self.spam or self.caps


class AutoModStore:
    """SQLite store with in-memory cache so on_message never hits disk."""

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self._cache: dict[int, AutoModConfig] = {}
        self._init_schema()
        self._load_cache()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS automod_config (
                guild_id         INTEGER PRIMARY KEY,
                invites          INTEGER NOT NULL DEFAULT 0,
                links            INTEGER NOT NULL DEFAULT 0,
                mass_mentions    INTEGER NOT NULL DEFAULT 0,
                spam             INTEGER NOT NULL DEFAULT 0,
                caps             INTEGER NOT NULL DEFAULT 0,
                action           TEXT NOT NULL DEFAULT 'delete',
                ignored_channels TEXT NOT NULL DEFAULT '[]',
                ignored_roles    TEXT NOT NULL DEFAULT '[]'
            );
            """
        )
        self.conn.commit()

    def _load_cache(self) -> None:
        rows = self.conn.execute(
            "SELECT guild_id, invites, links, mass_mentions, spam, caps, action, "
            "ignored_channels, ignored_roles FROM automod_config"
        ).fetchall()
        for r in rows:
            self._cache[r[0]] = AutoModConfig(
                guild_id=r[0],
                invites=bool(r[1]),
                links=bool(r[2]),
                mass_mentions=bool(r[3]),
                spam=bool(r[4]),
                caps=bool(r[5]),
                action=r[6] if r[6] in ACTIONS else "delete",
                ignored_channels=json.loads(r[7] or "[]"),
                ignored_roles=json.loads(r[8] or "[]"),
            )

    def get(self, guild_id: int | None) -> AutoModConfig:
        if not guild_id:
            return AutoModConfig(guild_id=0)
        return self._cache.get(guild_id) or AutoModConfig(guild_id=guild_id)

    def _save(self, cfg: AutoModConfig) -> AutoModConfig:
        self.conn.execute(
            """
            INSERT INTO automod_config (
                guild_id, invites, links, mass_mentions, spam, caps,
                action, ignored_channels, ignored_roles
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET
                invites = excluded.invites,
                links = excluded.links,
                mass_mentions = excluded.mass_mentions,
                spam = excluded.spam,
                caps = excluded.caps,
                action = excluded.action,
                ignored_channels = excluded.ignored_channels,
                ignored_roles = excluded.ignored_roles
            """,
            (
                cfg.guild_id,
                int(cfg.invites),
                int(cfg.links),
                int(cfg.mass_mentions),
                int(cfg.spam),
                int(cfg.caps),
                cfg.action,
                json.dumps(cfg.ignored_channels),
                json.dumps(cfg.ignored_roles),
            ),
        )
        self.conn.commit()
        self._cache[cfg.guild_id] = cfg
        return cfg

    def toggle_rule(self, guild_id: int, rule: str) -> AutoModConfig:
        cfg = self.get(guild_id)
        if rule in ("invites", "links", "mass_mentions", "spam", "caps"):
            setattr(cfg, rule, not getattr(cfg, rule))
        return self._save(cfg)

    def cycle_action(self, guild_id: int) -> AutoModConfig:
        cfg = self.get(guild_id)
        idx = ACTIONS.index(cfg.action) if cfg.action in ACTIONS else 0
        cfg.action = ACTIONS[(idx + 1) % len(ACTIONS)]
        return self._save(cfg)

    def set_ignored_channels(self, guild_id: int, ids: list[int]) -> AutoModConfig:
        cfg = self.get(guild_id)
        cfg.ignored_channels = sorted(set(ids))[:25]
        return self._save(cfg)

    def set_ignored_roles(self, guild_id: int, ids: list[int]) -> AutoModConfig:
        cfg = self.get(guild_id)
        cfg.ignored_roles = sorted(set(ids))[:25]
        return self._save(cfg)


def get_automod_store(bot) -> AutoModStore:
    if not hasattr(bot, "_automod_store"):
        bot._automod_store = AutoModStore(bot.db.conn)
    return bot._automod_store
