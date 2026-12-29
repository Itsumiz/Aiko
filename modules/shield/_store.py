import json
import sqlite3
from dataclasses import dataclass, field


@dataclass(slots=True)
class ShieldConfig:
    guild_id: int
    blocked_words: list[str] = field(default_factory=list)
    word_action: str = "delete"  # delete | warn | timeout
    dup_spam: bool = False
    dup_threshold: int = 3
    min_account_days: int = 0
    age_action: str = "alert"  # alert | timeout | kick
    alert_channel_id: int | None = None


class ShieldStore:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self._cache: dict[int, ShieldConfig] = {}
        self._init_schema()
        self._load_cache()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS shield_config (
                guild_id         INTEGER PRIMARY KEY,
                blocked_words    TEXT NOT NULL DEFAULT '[]',
                word_action      TEXT NOT NULL DEFAULT 'delete',
                dup_spam         INTEGER NOT NULL DEFAULT 0,
                dup_threshold    INTEGER NOT NULL DEFAULT 3,
                min_account_days INTEGER NOT NULL DEFAULT 0,
                age_action       TEXT NOT NULL DEFAULT 'alert',
                alert_channel_id INTEGER
            );
            CREATE TABLE IF NOT EXISTS panic_lockdown (
                guild_id    INTEGER NOT NULL,
                channel_id  INTEGER NOT NULL,
                prev_send   INTEGER,
                prev_slow   INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (guild_id, channel_id)
            );
            """
        )
        self.conn.commit()

    def _load_cache(self) -> None:
        rows = self.conn.execute(
            "SELECT guild_id, blocked_words, word_action, dup_spam, dup_threshold, "
            "min_account_days, age_action, alert_channel_id FROM shield_config"
        ).fetchall()
        for r in rows:
            self._cache[int(r[0])] = ShieldConfig(
                guild_id=int(r[0]),
                blocked_words=json.loads(r[1] or "[]"),
                word_action=r[2],
                dup_spam=bool(r[3]),
                dup_threshold=int(r[4]),
                min_account_days=int(r[5]),
                age_action=r[6],
                alert_channel_id=r[7],
            )

    def get(self, guild_id: int | None) -> ShieldConfig:
        if not guild_id:
            return ShieldConfig(0)
        return self._cache.get(guild_id) or ShieldConfig(guild_id)

    def update(self, guild_id: int, **kwargs) -> ShieldConfig:
        cfg = self.get(guild_id)
        for k, v in kwargs.items():
            if hasattr(cfg, k):
                setattr(cfg, k, v)
        cfg.blocked_words = sorted({w.strip().lower() for w in cfg.blocked_words if w.strip()})[:100]
        self.conn.execute(
            """
            INSERT INTO shield_config
            (guild_id, blocked_words, word_action, dup_spam, dup_threshold, min_account_days, age_action, alert_channel_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET
                blocked_words = excluded.blocked_words,
                word_action = excluded.word_action,
                dup_spam = excluded.dup_spam,
                dup_threshold = excluded.dup_threshold,
                min_account_days = excluded.min_account_days,
                age_action = excluded.age_action,
                alert_channel_id = excluded.alert_channel_id
            """,
            (
                guild_id,
                json.dumps(cfg.blocked_words),
                cfg.word_action,
                int(cfg.dup_spam),
                max(2, min(10, cfg.dup_threshold)),
                max(0, min(365, cfg.min_account_days)),
                cfg.age_action,
                cfg.alert_channel_id,
            ),
        )
        self.conn.commit()
        self._cache[guild_id] = cfg
        return cfg

    # --- Panic Lockdown persistence ---

    def save_lockdown_snapshot(self, guild_id: int, entries: list[tuple[int, int | None, int]]) -> None:
        self.conn.executemany(
            """
            INSERT INTO panic_lockdown (guild_id, channel_id, prev_send, prev_slow)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(guild_id, channel_id) DO NOTHING
            """,
            [(guild_id, cid, ps, psl) for cid, ps, psl in entries],
        )
        self.conn.commit()

    def get_lockdown_snapshot(self, guild_id: int) -> list[tuple[int, int | None, int]]:
        rows = self.conn.execute(
            "SELECT channel_id, prev_send, prev_slow FROM panic_lockdown WHERE guild_id = ?",
            (guild_id,),
        ).fetchall()
        return [(int(r[0]), r[1], int(r[2])) for r in rows]

    def clear_lockdown_snapshot(self, guild_id: int) -> None:
        self.conn.execute("DELETE FROM panic_lockdown WHERE guild_id = ?", (guild_id,))
        self.conn.commit()

    def is_locked_down(self, guild_id: int | None) -> bool:
        if not guild_id:
            return False
        row = self.conn.execute(
            "SELECT 1 FROM panic_lockdown WHERE guild_id = ? LIMIT 1",
            (guild_id,),
        ).fetchone()
        return row is not None


def get_shield_store(bot) -> ShieldStore:
    if not hasattr(bot, "_shield_store"):
        bot._shield_store = ShieldStore(bot.db.conn)
    return bot._shield_store
