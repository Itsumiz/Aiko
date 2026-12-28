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
        self._conn = sqlite3.connect(self.path)
        self._prefixes: dict[int, list[str]] = {}
        self._init_schema()
        self._load_cache()

    def _init_schema(self) -> None:
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS guild_prefixes (
                guild_id INTEGER NOT NULL,
                prefix   TEXT NOT NULL,
                PRIMARY KEY (guild_id, prefix)
            )
            """
        )
        self._conn.commit()

    def _load_cache(self) -> None:
        rows = self._conn.execute(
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
        self._conn.executemany(
            "INSERT OR IGNORE INTO guild_prefixes (guild_id, prefix) VALUES (?, ?)",
            [(guild_id, p) for p in to_save],
        )
        self._conn.commit()
        self._prefixes[guild_id] = to_save
        return list(to_save)

    def remove_prefix(self, guild_id: int, prefix: str) -> list[str]:
        prefix = prefix.strip()
        current = self.get_prefixes(guild_id)
        if prefix not in current:
            raise ValueError(f"`{prefix}` is not set for this server.")

        remaining = [p for p in current if p != prefix]
        self._conn.execute("DELETE FROM guild_prefixes WHERE guild_id = ?", (guild_id,))

        if remaining:
            remaining = self._sorted(remaining)
            self._conn.executemany(
                "INSERT INTO guild_prefixes (guild_id, prefix) VALUES (?, ?)",
                [(guild_id, p) for p in remaining],
            )
            self._prefixes[guild_id] = remaining
        else:
            self._prefixes.pop(guild_id, None)

        self._conn.commit()
        return self.get_prefixes(guild_id)

    def reset_prefixes(self, guild_id: int) -> list[str]:
        self._conn.execute("DELETE FROM guild_prefixes WHERE guild_id = ?", (guild_id,))
        self._conn.commit()
        self._prefixes.pop(guild_id, None)
        return [config.DEFAULT_PREFIX]

    def close(self) -> None:
        self._conn.close()
