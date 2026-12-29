import json
import random
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, datetime


@dataclass(slots=True)
class RaffleRecord:
    message_id: int
    guild_id: int
    channel_id: int
    host_id: int
    prize: str
    winner_count: int
    ends_at: int
    required_role_id: int | None = None
    min_account_days: int = 0
    min_server_days: int = 0
    bonus_role_id: int | None = None
    bonus_multiplier: int = 2
    booster_multiplier: int = 2
    ended: bool = False
    winners: list[int] = field(default_factory=list)


class RaffleStore:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS raffles (
                message_id         INTEGER PRIMARY KEY,
                guild_id           INTEGER NOT NULL,
                channel_id         INTEGER NOT NULL,
                host_id            INTEGER NOT NULL,
                prize              TEXT NOT NULL,
                winner_count       INTEGER NOT NULL DEFAULT 1,
                ends_at            INTEGER NOT NULL,
                required_role_id   INTEGER,
                min_account_days   INTEGER NOT NULL DEFAULT 0,
                min_server_days    INTEGER NOT NULL DEFAULT 0,
                bonus_role_id      INTEGER,
                bonus_multiplier   INTEGER NOT NULL DEFAULT 2,
                booster_multiplier INTEGER NOT NULL DEFAULT 2,
                ended              INTEGER NOT NULL DEFAULT 0,
                winners            TEXT NOT NULL DEFAULT '[]'
            );
            CREATE TABLE IF NOT EXISTS raffle_entries (
                message_id INTEGER NOT NULL,
                user_id    INTEGER NOT NULL,
                weight     INTEGER NOT NULL DEFAULT 1,
                PRIMARY KEY (message_id, user_id),
                FOREIGN KEY (message_id) REFERENCES raffles(message_id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_raffles_due
                ON raffles (ended, ends_at);
            """
        )
        self.conn.commit()

    def _row(self, r: tuple) -> RaffleRecord:
        return RaffleRecord(
            message_id=int(r[0]),
            guild_id=int(r[1]),
            channel_id=int(r[2]),
            host_id=int(r[3]),
            prize=r[4],
            winner_count=int(r[5]),
            ends_at=int(r[6]),
            required_role_id=r[7],
            min_account_days=int(r[8]),
            min_server_days=int(r[9]),
            bonus_role_id=r[10],
            bonus_multiplier=int(r[11]),
            booster_multiplier=int(r[12]),
            ended=bool(r[13]),
            winners=json.loads(r[14] or "[]"),
        )

    def create(
        self,
        *,
        message_id: int,
        guild_id: int,
        channel_id: int,
        host_id: int,
        prize: str,
        winner_count: int,
        ends_at: int,
        required_role_id: int | None = None,
        min_account_days: int = 0,
        min_server_days: int = 0,
        bonus_role_id: int | None = None,
        bonus_multiplier: int = 2,
        booster_multiplier: int = 2,
    ) -> RaffleRecord:
        self.conn.execute(
            """
            INSERT INTO raffles
            (message_id, guild_id, channel_id, host_id, prize, winner_count, ends_at,
             required_role_id, min_account_days, min_server_days, bonus_role_id,
             bonus_multiplier, booster_multiplier, ended, winners)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, '[]')
            """,
            (
                message_id,
                guild_id,
                channel_id,
                host_id,
                prize.strip()[:200],
                max(1, min(20, winner_count)),
                ends_at,
                required_role_id,
                max(0, min_account_days),
                max(0, min_server_days),
                bonus_role_id,
                max(1, min(10, bonus_multiplier)),
                max(1, min(10, booster_multiplier)),
            ),
        )
        self.conn.commit()
        return self.get(message_id)  # type: ignore[return-value]

    def get(self, message_id: int | None) -> RaffleRecord | None:
        if not message_id:
            return None
        row = self.conn.execute(
            "SELECT message_id, guild_id, channel_id, host_id, prize, winner_count, ends_at, "
            "required_role_id, min_account_days, min_server_days, bonus_role_id, "
            "bonus_multiplier, booster_multiplier, ended, winners FROM raffles WHERE message_id = ?",
            (message_id,),
        ).fetchone()
        return self._row(row) if row else None

    def list_active(self, guild_id: int) -> list[RaffleRecord]:
        rows = self.conn.execute(
            "SELECT message_id, guild_id, channel_id, host_id, prize, winner_count, ends_at, "
            "required_role_id, min_account_days, min_server_days, bonus_role_id, "
            "bonus_multiplier, booster_multiplier, ended, winners FROM raffles "
            "WHERE guild_id = ? AND ended = 0 ORDER BY ends_at ASC",
            (guild_id,),
        ).fetchall()
        return [self._row(r) for r in rows]

    def get_due(self) -> list[RaffleRecord]:
        now = int(datetime.now(UTC).timestamp())
        rows = self.conn.execute(
            "SELECT message_id, guild_id, channel_id, host_id, prize, winner_count, ends_at, "
            "required_role_id, min_account_days, min_server_days, bonus_role_id, "
            "bonus_multiplier, booster_multiplier, ended, winners FROM raffles "
            "WHERE ended = 0 AND ends_at <= ? ORDER BY ends_at ASC",
            (now,),
        ).fetchall()
        return [self._row(r) for r in rows]

    def toggle_entry(self, message_id: int, user_id: int, weight: int) -> tuple[bool, int, int]:
        """Return (entered, unique_entrants, total_tickets)."""
        exists = self.conn.execute(
            "SELECT 1 FROM raffle_entries WHERE message_id = ? AND user_id = ?",
            (message_id, user_id),
        ).fetchone()
        if exists:
            self.conn.execute(
                "DELETE FROM raffle_entries WHERE message_id = ? AND user_id = ?",
                (message_id, user_id),
            )
            entered = False
        else:
            self.conn.execute(
                "INSERT INTO raffle_entries (message_id, user_id, weight) VALUES (?, ?, ?)",
                (message_id, user_id, max(1, min(20, weight))),
            )
            entered = True
        self.conn.commit()
        uniq, total = self.stats(message_id)
        return entered, uniq, total

    def stats(self, message_id: int | None) -> tuple[int, int]:
        if not message_id:
            return 0, 0
        row = self.conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(weight), 0) FROM raffle_entries WHERE message_id = ?",
            (message_id,),
        ).fetchone()
        return (int(row[0]), int(row[1])) if row else (0, 0)

    def entries(self, message_id: int) -> list[tuple[int, int]]:
        rows = self.conn.execute(
            "SELECT user_id, weight FROM raffle_entries WHERE message_id = ?",
            (message_id,),
        ).fetchall()
        return [(int(r[0]), int(r[1])) for r in rows]

    def finish(self, message_id: int) -> tuple[RaffleRecord | None, list[int]]:
        rec = self.get(message_id)
        if not rec:
            return None, []
        pool = self.entries(message_id)
        winners: list[int] = []
        remaining = list(pool)
        for _ in range(min(rec.winner_count, len(remaining))):
            users = [u for u, _ in remaining]
            weights = [w for _, w in remaining]
            picked = random.choices(users, weights=weights, k=1)[0]
            winners.append(picked)
            remaining = [(u, w) for u, w in remaining if u != picked]

        self.conn.execute(
            "UPDATE raffles SET ended = 1, winners = ? WHERE message_id = ?",
            (json.dumps(winners), message_id),
        )
        self.conn.commit()
        return self.get(message_id), winners


def get_raffle_store(bot) -> RaffleStore:
    if not hasattr(bot, "_raffle_store"):
        bot._raffle_store = RaffleStore(bot.db.conn)
    return bot._raffle_store
