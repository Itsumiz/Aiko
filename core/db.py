import json
import sqlite3
from pathlib import Path

from core import config

MAX_PREFIXES = 10
MAX_PREFIX_LEN = 12


class Database:
    """Lightweight SQLite store with in-memory cache for fast prefix lookups."""

    def __init__(self, path: Path = config.DB_PATH):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path)
        self._closed = False
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.execute("PRAGMA busy_timeout=5000")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self._prefixes: dict[int, list[str]] = {}
        self._init_schema()
        self._load_cache()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS guild_prefixes (
                guild_id INTEGER NOT NULL,
                prefix   TEXT NOT NULL,
                PRIMARY KEY (guild_id, prefix)
            );
            CREATE TABLE IF NOT EXISTS live_views (
                message_id INTEGER PRIMARY KEY,
                channel_id INTEGER NOT NULL,
                view_key   TEXT NOT NULL,
                state      TEXT NOT NULL DEFAULT '{}'
            );
            CREATE INDEX IF NOT EXISTS idx_live_views_channel
                ON live_views (channel_id);
            """
        )
        cols = {
            row[1]
            for row in self.conn.execute("PRAGMA table_info(live_views)").fetchall()
        }
        if "state" not in cols:
            self.conn.execute("ALTER TABLE live_views ADD COLUMN state TEXT NOT NULL DEFAULT '{}'")
        self.conn.commit()

    def _load_cache(self) -> None:
        rows = self.conn.execute(
            "SELECT guild_id, prefix FROM guild_prefixes ORDER BY length(prefix) DESC, prefix ASC"
        ).fetchall()
        for guild_id, prefix in rows:
            self._prefixes.setdefault(guild_id, []).append(prefix)

    def _sorted(self, items: list[str]) -> list[str]:
        return sorted(set(items), key=lambda p: (-len(p), p))

    def get_prefixes(self, guild_id: int | None) -> list[str]:
        if guild_id is None:
            return [config.DEFAULT_PREFIX]
        saved = self._prefixes.get(guild_id)
        return list(saved) if saved else [config.DEFAULT_PREFIX]

    def add_prefix(self, guild_id: int, prefix: str) -> list[str]:
        prefix = prefix.strip()
        if not prefix or len(prefix) > MAX_PREFIX_LEN:
            raise ValueError(f"Prefix must be 1–{MAX_PREFIX_LEN} characters.")

        current = self.get_prefixes(guild_id)
        if prefix in current:
            raise ValueError(f"`{prefix}` is already a prefix.")
        if len(current) >= MAX_PREFIXES:
            raise ValueError(f"Maximum of {MAX_PREFIXES} prefixes per server.")

        # Seed default prefix on first customization so existing commands keep working
        to_save = self._sorted([*current, prefix])
        self.conn.executemany(
            "INSERT OR IGNORE INTO guild_prefixes (guild_id, prefix) VALUES (?, ?)",
            [(guild_id, p) for p in to_save],
        )
        self.conn.commit()
        self._prefixes[guild_id] = to_save
        return list(to_save)

    def remove_prefix(self, guild_id: int, prefix: str) -> list[str]:
        prefix = prefix.strip()
        current = self.get_prefixes(guild_id)
        if prefix not in current:
            raise ValueError(f"`{prefix}` is not set for this server.")

        remaining = [p for p in current if p != prefix]
        self.conn.execute("DELETE FROM guild_prefixes WHERE guild_id = ?", (guild_id,))

        if remaining:
            remaining = self._sorted(remaining)
            self.conn.executemany(
                "INSERT INTO guild_prefixes (guild_id, prefix) VALUES (?, ?)",
                [(guild_id, p) for p in remaining],
            )
            self._prefixes[guild_id] = remaining
        else:
            self._prefixes.pop(guild_id, None)

        self.conn.commit()
        return self.get_prefixes(guild_id)

    def reset_prefixes(self, guild_id: int) -> list[str]:
        self.conn.execute("DELETE FROM guild_prefixes WHERE guild_id = ?", (guild_id,))
        self.conn.commit()
        self._prefixes.pop(guild_id, None)
        return [config.DEFAULT_PREFIX]

    def track_view(
        self,
        message_id: int,
        channel_id: int,
        view_key: str,
        state: dict | None = None,
    ) -> None:
        payload = json.dumps(state or {})
        self.conn.execute(
            """
            INSERT INTO live_views (message_id, channel_id, view_key, state)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(message_id) DO UPDATE SET
                channel_id = excluded.channel_id,
                view_key = excluded.view_key,
                state = excluded.state
            """,
            (message_id, channel_id, view_key, payload),
        )
        self.conn.commit()

    def is_view_tracked(self, message_id: int) -> bool:
        row = self.conn.execute(
            "SELECT 1 FROM live_views WHERE message_id = ?",
            (message_id,),
        ).fetchone()
        return row is not None

    def untrack_view(self, message_id: int) -> None:
        self.conn.execute("DELETE FROM live_views WHERE message_id = ?", (message_id,))
        self.conn.commit()

    def untrack_channel(self, channel_id: int) -> None:
        self.conn.execute("DELETE FROM live_views WHERE channel_id = ?", (channel_id,))
        self.conn.commit()

    def get_live_views(self) -> list[tuple[int, int, str, dict]]:
        rows = self.conn.execute(
            "SELECT message_id, channel_id, view_key, state FROM live_views"
        ).fetchall()
        result: list[tuple[int, int, str, dict]] = []
        for msg_id, ch_id, key, raw in rows:
            try:
                state = json.loads(raw) if raw else {}
            except json.JSONDecodeError:
                state = {}
            result.append((msg_id, ch_id, key, state))
        return result

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.Error:
            pass
        self.conn.close()
