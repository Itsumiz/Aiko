import json
import sqlite3
from datetime import UTC, datetime

PROTECTED_COGS = frozenset({"ErrorHandler", "Dev", "Help", "Prefix", "Info", "ServerCfg"})

# Tables keyed by guild_id that are safe to include in a server config backup/restore
GUILD_CONFIG_TABLES: tuple[str, ...] = (
    "guild_prefixes",
    "log_config",
    "mod_config",
    "automod_config",
    "welcome_config",
    "starboard_config",
    "tempvc_config",
    "shield_config",
    "verify_config",
    "boost_config",
    "audit_config",
    "announce_templates",
    "embed_templates",
    "guild_disabled_cogs",
)

# User-scoped tables for /privacy self-service export & erasure
USER_DATA_SCOPES: dict[str, list[tuple[str, str]]] = {
    "personal": [
        ("reminders", "user_id"),
        ("user_todos", "user_id"),
        ("afk_status", "user_id"),
        ("afk_pings", "target_id"),
    ],
    "community": [
        ("event_rsvps", "user_id"),
        ("giveaway_entries", "user_id"),
        ("raffle_entries", "user_id"),
        ("suggestion_votes", "user_id"),
        ("app_submissions", "user_id"),
    ],
}


class ServerCfgStore:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self._disabled: dict[int, set[str]] = {}
        self._init_schema()
        self._load_cache()

    def _init_schema(self) -> None:
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS guild_disabled_cogs (
                guild_id INTEGER NOT NULL,
                cog_name TEXT NOT NULL,
                PRIMARY KEY (guild_id, cog_name)
            )
            """
        )
        self.conn.commit()

    def _load_cache(self) -> None:
        rows = self.conn.execute("SELECT guild_id, cog_name FROM guild_disabled_cogs").fetchall()
        for gid, cname in rows:
            self._disabled.setdefault(int(gid), set()).add(cname)

    def get_disabled(self, guild_id: int | None) -> set[str]:
        if not guild_id:
            return set()
        return set(self._disabled.get(guild_id, ()))

    def is_disabled(self, guild_id: int | None, cog_name: str | None) -> bool:
        if not guild_id or not cog_name or cog_name in PROTECTED_COGS:
            return False
        return cog_name in self._disabled.get(guild_id, ())

    def toggle_cog(self, guild_id: int, cog_name: str) -> bool:
        """Toggle cog enabled/disabled for a guild. Returns True if now disabled."""
        if cog_name in PROTECTED_COGS:
            return False
        bucket = self._disabled.setdefault(guild_id, set())
        if cog_name in bucket:
            bucket.discard(cog_name)
            self.conn.execute(
                "DELETE FROM guild_disabled_cogs WHERE guild_id = ? AND cog_name = ?",
                (guild_id, cog_name),
            )
            disabled = False
        else:
            bucket.add(cog_name)
            self.conn.execute(
                "INSERT OR IGNORE INTO guild_disabled_cogs (guild_id, cog_name) VALUES (?, ?)",
                (guild_id, cog_name),
            )
            disabled = True
        self.conn.commit()
        return disabled

    def _table_exists(self, table: str) -> bool:
        row = self.conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
            (table,),
        ).fetchone()
        return row is not None

    def export_guild_backup(self, guild_id: int) -> dict:
        tables: dict[str, list[dict]] = {}
        for tbl in GUILD_CONFIG_TABLES:
            if not self._table_exists(tbl):
                continue
            cols = [r[1] for r in self.conn.execute(f"PRAGMA table_info({tbl})").fetchall()]
            if "guild_id" not in cols:
                continue
            rows = self.conn.execute(
                f"SELECT {', '.join(cols)} FROM {tbl} WHERE guild_id = ?",
                (guild_id,),
            ).fetchall()
            if rows:
                tables[tbl] = [dict(zip(cols, r)) for r in rows]
        return {
            "schema": "aiko-guild-backup-v1",
            "guild_id": guild_id,
            "exported_at": datetime.now(UTC).isoformat(),
            "tables": tables,
        }

    def restore_guild_backup(self, guild_id: int, payload: dict) -> tuple[int, int]:
        """Restore allowlisted guild config tables into `guild_id`. Returns (tables_restored, rows_written)."""
        if payload.get("schema") != "aiko-guild-backup-v1" or not isinstance(payload.get("tables"), dict):
            raise ValueError("Invalid Aiko backup JSON format.")

        tables_restored = 0
        rows_written = 0
        for tbl, rows in payload["tables"].items():
            if tbl not in GUILD_CONFIG_TABLES or not self._table_exists(tbl) or not isinstance(rows, list):
                continue
            valid_cols = [r[1] for r in self.conn.execute(f"PRAGMA table_info({tbl})").fetchall()]
            if "guild_id" not in valid_cols:
                continue
            self.conn.execute(f"DELETE FROM {tbl} WHERE guild_id = ?", (guild_id,))
            for row_dict in rows[:200]:
                if not isinstance(row_dict, dict):
                    continue
                cols = [c for c in valid_cols if c in row_dict]
                if "guild_id" not in cols:
                    cols.append("guild_id")
                vals = [guild_id if c == "guild_id" else row_dict[c] for c in cols]
                placeholders = ", ".join("?" for _ in cols)
                self.conn.execute(
                    f"INSERT OR REPLACE INTO {tbl} ({', '.join(cols)}) VALUES ({placeholders})",
                    vals,
                )
                rows_written += 1
            tables_restored += 1

        self.conn.commit()
        self._disabled.clear()
        self._load_cache()
        return tables_restored, rows_written

    def summarize_user_data(self, user_id: int) -> dict[str, int]:
        counts: dict[str, int] = {}
        for scope, pairs in USER_DATA_SCOPES.items():
            total = 0
            for tbl, col in pairs:
                if not self._table_exists(tbl):
                    continue
                row = self.conn.execute(f"SELECT COUNT(*) FROM {tbl} WHERE {col} = ?", (user_id,)).fetchone()
                total += int(row[0]) if row else 0
            counts[scope] = total
        return counts

    def export_user_data(self, user_id: int) -> dict:
        dump: dict[str, list[dict]] = {}
        for pairs in USER_DATA_SCOPES.values():
            for tbl, col in pairs:
                if not self._table_exists(tbl):
                    continue
                cols = [r[1] for r in self.conn.execute(f"PRAGMA table_info({tbl})").fetchall()]
                rows = self.conn.execute(
                    f"SELECT {', '.join(cols)} FROM {tbl} WHERE {col} = ?",
                    (user_id,),
                ).fetchall()
                if rows:
                    dump[tbl] = [dict(zip(cols, r)) for r in rows]
        return {
            "schema": "aiko-user-export-v1",
            "user_id": user_id,
            "exported_at": datetime.now(UTC).isoformat(),
            "records": dump,
        }

    def erase_user_data(self, user_id: int, scopes: list[str]) -> int:
        deleted = 0
        for scope in scopes:
            for tbl, col in USER_DATA_SCOPES.get(scope, ()):
                if not self._table_exists(tbl):
                    continue
                cur = self.conn.execute(f"DELETE FROM {tbl} WHERE {col} = ?", (user_id,))
                deleted += cur.rowcount
        self.conn.commit()
        return deleted


def get_servercfg_store(bot) -> ServerCfgStore:
    if not hasattr(bot, "_servercfg_store"):
        bot._servercfg_store = ServerCfgStore(bot.db.conn)
    return bot._servercfg_store
