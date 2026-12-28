import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime


@dataclass(slots=True)
class WarningRecord:
    warn_id: int
    guild_id: int
    user_id: int
    mod_id: int
    reason: str
    created_at: int


@dataclass(slots=True)
class ModCase:
    guild_id: int
    case_id: int
    action: str
    target_id: int | None
    mod_id: int
    reason: str
    duration: str | None
    created_at: int
    log_channel_id: int | None = None
    log_message_id: int | None = None
    channel_id: int | None = None
    proof_url: str | None = None


class ModStore:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS warnings (
                warn_id    INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id   INTEGER NOT NULL,
                user_id    INTEGER NOT NULL,
                mod_id     INTEGER NOT NULL,
                reason     TEXT NOT NULL,
                created_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS mod_config (
                guild_id          INTEGER PRIMARY KEY,
                modlog_channel_id INTEGER,
                case_counter      INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS mod_cases (
                guild_id       INTEGER NOT NULL,
                case_id        INTEGER NOT NULL,
                action         TEXT NOT NULL,
                target_id      INTEGER,
                mod_id         INTEGER NOT NULL,
                reason         TEXT NOT NULL,
                duration       TEXT,
                created_at     INTEGER NOT NULL,
                log_channel_id INTEGER,
                log_message_id INTEGER,
                channel_id     INTEGER,
                proof_url      TEXT,
                PRIMARY KEY (guild_id, case_id)
            );
            """
        )
        cols = {
            row[1]
            for row in self.conn.execute("PRAGMA table_info(mod_cases)").fetchall()
        }
        if "channel_id" not in cols:
            self.conn.execute("ALTER TABLE mod_cases ADD COLUMN channel_id INTEGER")
        if "proof_url" not in cols:
            self.conn.execute("ALTER TABLE mod_cases ADD COLUMN proof_url TEXT")
        self.conn.executescript(
            """
            CREATE INDEX IF NOT EXISTS idx_warnings_guild_user ON warnings (guild_id, user_id);
            CREATE INDEX IF NOT EXISTS idx_mod_cases_guild_target ON mod_cases (guild_id, target_id);
            """
        )
        self.conn.commit()

    # --- Mod log config ---

    def get_modlog_channel(self, guild_id: int | None) -> int | None:
        if guild_id is None:
            return None
        row = self.conn.execute(
            "SELECT modlog_channel_id FROM mod_config WHERE guild_id = ?",
            (guild_id,),
        ).fetchone()
        return row[0] if row else None

    def set_modlog_channel(self, guild_id: int, channel_id: int | None) -> None:
        self.conn.execute(
            """
            INSERT INTO mod_config (guild_id, modlog_channel_id, case_counter)
            VALUES (?, ?, 0)
            ON CONFLICT(guild_id) DO UPDATE SET modlog_channel_id = excluded.modlog_channel_id
            """,
            (guild_id, channel_id),
        )
        self.conn.commit()

    # --- Cases ---

    def _next_case_id(self, guild_id: int) -> int:
        row = self.conn.execute(
            "SELECT case_counter FROM mod_config WHERE guild_id = ?",
            (guild_id,),
        ).fetchone()
        num = (row[0] if row else 0) + 1
        self.conn.execute(
            """
            INSERT INTO mod_config (guild_id, modlog_channel_id, case_counter)
            VALUES (?, NULL, ?)
            ON CONFLICT(guild_id) DO UPDATE SET case_counter = excluded.case_counter
            """,
            (guild_id, num),
        )
        return num

    def create_case(
        self,
        *,
        guild_id: int,
        action: str,
        target_id: int | None,
        mod_id: int,
        reason: str,
        duration: str | None = None,
        channel_id: int | None = None,
        proof_url: str | None = None,
    ) -> ModCase:
        case_id = self._next_case_id(guild_id)
        ts = int(datetime.now(UTC).timestamp())
        self.conn.execute(
            """
            INSERT INTO mod_cases
                (guild_id, case_id, action, target_id, mod_id, reason, duration,
                 created_at, channel_id, proof_url)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (guild_id, case_id, action, target_id, mod_id, reason, duration, ts, channel_id, proof_url),
        )
        self.conn.commit()
        return ModCase(
            guild_id,
            case_id,
            action,
            target_id,
            mod_id,
            reason,
            duration,
            ts,
            channel_id=channel_id,
            proof_url=proof_url,
        )

    def set_case_log_message(
        self,
        guild_id: int,
        case_id: int,
        channel_id: int,
        message_id: int,
        proof_url: str | None = None,
    ) -> None:
        if proof_url is not None:
            self.conn.execute(
                "UPDATE mod_cases SET log_channel_id = ?, log_message_id = ?, proof_url = ? "
                "WHERE guild_id = ? AND case_id = ?",
                (channel_id, message_id, proof_url, guild_id, case_id),
            )
        else:
            self.conn.execute(
                "UPDATE mod_cases SET log_channel_id = ?, log_message_id = ? "
                "WHERE guild_id = ? AND case_id = ?",
                (channel_id, message_id, guild_id, case_id),
            )
        self.conn.commit()

    def get_case(self, guild_id: int, case_id: int) -> ModCase | None:
        row = self.conn.execute(
            """
            SELECT guild_id, case_id, action, target_id, mod_id, reason, duration,
                   created_at, log_channel_id, log_message_id, channel_id, proof_url
            FROM mod_cases WHERE guild_id = ? AND case_id = ?
            """,
            (guild_id, case_id),
        ).fetchone()
        return ModCase(*row) if row else None

    def list_cases(
        self,
        guild_id: int,
        *,
        target_id: int | None = None,
        limit: int = 15,
    ) -> list[ModCase]:
        if target_id is not None:
            rows = self.conn.execute(
                """
                SELECT guild_id, case_id, action, target_id, mod_id, reason, duration,
                       created_at, log_channel_id, log_message_id, channel_id, proof_url
                FROM mod_cases WHERE guild_id = ? AND target_id = ?
                ORDER BY case_id DESC LIMIT ?
                """,
                (guild_id, target_id, limit),
            ).fetchall()
        else:
            rows = self.conn.execute(
                """
                SELECT guild_id, case_id, action, target_id, mod_id, reason, duration,
                       created_at, log_channel_id, log_message_id, channel_id, proof_url
                FROM mod_cases WHERE guild_id = ?
                ORDER BY case_id DESC LIMIT ?
                """,
                (guild_id, limit),
            ).fetchall()
        return [ModCase(*row) for row in rows]

    def update_case_reason(self, guild_id: int, case_id: int, reason: str) -> ModCase | None:
        cur = self.conn.execute(
            "UPDATE mod_cases SET reason = ? WHERE guild_id = ? AND case_id = ?",
            (reason, guild_id, case_id),
        )
        self.conn.commit()
        if cur.rowcount == 0:
            return None
        return self.get_case(guild_id, case_id)

    def delete_case(self, guild_id: int, case_id: int) -> bool:
        cur = self.conn.execute(
            "DELETE FROM mod_cases WHERE guild_id = ? AND case_id = ?",
            (guild_id, case_id),
        )
        self.conn.commit()
        return cur.rowcount > 0

    # --- Warnings ---

    def add_warning(self, guild_id: int, user_id: int, mod_id: int, reason: str) -> WarningRecord:
        ts = int(datetime.now(UTC).timestamp())
        cur = self.conn.execute(
            "INSERT INTO warnings (guild_id, user_id, mod_id, reason, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (guild_id, user_id, mod_id, reason, ts),
        )
        self.conn.commit()
        return WarningRecord(cur.lastrowid, guild_id, user_id, mod_id, reason, ts)

    def list_warnings(self, guild_id: int, user_id: int) -> list[WarningRecord]:
        rows = self.conn.execute(
            "SELECT warn_id, guild_id, user_id, mod_id, reason, created_at "
            "FROM warnings WHERE guild_id = ? AND user_id = ? ORDER BY warn_id DESC",
            (guild_id, user_id),
        ).fetchall()
        return [WarningRecord(*row) for row in rows]

    def delete_warning(self, guild_id: int, warn_id: int) -> bool:
        cur = self.conn.execute(
            "DELETE FROM warnings WHERE guild_id = ? AND warn_id = ?",
            (guild_id, warn_id),
        )
        self.conn.commit()
        return cur.rowcount > 0

    def clear_warnings(self, guild_id: int, user_id: int) -> int:
        cur = self.conn.execute(
            "DELETE FROM warnings WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        )
        self.conn.commit()
        return cur.rowcount


def get_mod_store(bot) -> ModStore:
    if not hasattr(bot, "_mod_store"):
        bot._mod_store = ModStore(bot.db.conn)
    return bot._mod_store
