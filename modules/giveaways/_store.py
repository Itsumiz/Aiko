import json
import random
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, datetime


@dataclass(slots=True)
class GiveawayRecord:
    message_id: int
    guild_id: int
    channel_id: int
    host_id: int
    prize: str
    winner_count: int
    ends_at: int
    ended: bool = False
    winners: list[int] = field(default_factory=list)


class GiveawayStore:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS giveaways (
                message_id   INTEGER PRIMARY KEY,
                guild_id     INTEGER NOT NULL,
                channel_id   INTEGER NOT NULL,
                host_id      INTEGER NOT NULL,
                prize        TEXT NOT NULL,
                winner_count INTEGER NOT NULL DEFAULT 1,
                ends_at      INTEGER NOT NULL,
                ended        INTEGER NOT NULL DEFAULT 0,
                winners      TEXT NOT NULL DEFAULT '[]'
            );
            CREATE TABLE IF NOT EXISTS giveaway_entries (
                message_id INTEGER NOT NULL,
                user_id    INTEGER NOT NULL,
                PRIMARY KEY (message_id, user_id),
                FOREIGN KEY (message_id) REFERENCES giveaways(message_id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_giveaways_due
                ON giveaways (ended, ends_at);
            """
        )
        self.conn.commit()

    def _row(self, r: tuple) -> GiveawayRecord:
        return GiveawayRecord(
            message_id=r[0],
            guild_id=r[1],
            channel_id=r[2],
            host_id=r[3],
            prize=r[4],
            winner_count=int(r[5]),
            ends_at=int(r[6]),
            ended=bool(r[7]),
            winners=json.loads(r[8] or "[]"),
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
    ) -> GiveawayRecord:
        rec = GiveawayRecord(
            message_id=message_id,
            guild_id=guild_id,
            channel_id=channel_id,
            host_id=host_id,
            prize=prize.strip()[:200],
            winner_count=max(1, min(20, winner_count)),
            ends_at=ends_at,
        )
        self.conn.execute(
            "INSERT INTO giveaways "
            "(message_id, guild_id, channel_id, host_id, prize, winner_count, ends_at, ended, winners) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 0, '[]')",
            (
                rec.message_id,
                rec.guild_id,
                rec.channel_id,
                rec.host_id,
                rec.prize,
                rec.winner_count,
                rec.ends_at,
            ),
        )
        self.conn.commit()
        return rec

    def get(self, message_id: int | None) -> GiveawayRecord | None:
        if not message_id:
            return None
        row = self.conn.execute(
            "SELECT message_id, guild_id, channel_id, host_id, prize, winner_count, ends_at, ended, winners "
            "FROM giveaways WHERE message_id = ?",
            (message_id,),
        ).fetchone()
        return self._row(row) if row else None

    def list_active(self, guild_id: int) -> list[GiveawayRecord]:
        rows = self.conn.execute(
            "SELECT message_id, guild_id, channel_id, host_id, prize, winner_count, ends_at, ended, winners "
            "FROM giveaways WHERE guild_id = ? AND ended = 0 ORDER BY ends_at ASC",
            (guild_id,),
        ).fetchall()
        return [self._row(r) for r in rows]

    def get_due(self) -> list[GiveawayRecord]:
        now = int(datetime.now(UTC).timestamp())
        rows = self.conn.execute(
            "SELECT message_id, guild_id, channel_id, host_id, prize, winner_count, ends_at, ended, winners "
            "FROM giveaways WHERE ended = 0 AND ends_at <= ? ORDER BY ends_at ASC",
            (now,),
        ).fetchall()
        return [self._row(r) for r in rows]

    def toggle_entry(self, message_id: int, user_id: int) -> tuple[bool, int]:
        """Return (is_now_entered, total_entries)."""
        exists = self.conn.execute(
            "SELECT 1 FROM giveaway_entries WHERE message_id = ? AND user_id = ?",
            (message_id, user_id),
        ).fetchone()
        if exists:
            self.conn.execute(
                "DELETE FROM giveaway_entries WHERE message_id = ? AND user_id = ?",
                (message_id, user_id),
            )
            entered = False
        else:
            self.conn.execute(
                "INSERT INTO giveaway_entries (message_id, user_id) VALUES (?, ?)",
                (message_id, user_id),
            )
            entered = True
        self.conn.commit()
        return entered, self.entry_count(message_id)

    def entry_count(self, message_id: int | None) -> int:
        if not message_id:
            return 0
        row = self.conn.execute(
            "SELECT COUNT(*) FROM giveaway_entries WHERE message_id = ?",
            (message_id,),
        ).fetchone()
        return int(row[0]) if row else 0

    def entries(self, message_id: int) -> list[int]:
        rows = self.conn.execute(
            "SELECT user_id FROM giveaway_entries WHERE message_id = ?",
            (message_id,),
        ).fetchall()
        return [int(r[0]) for r in rows]

    def finish(self, message_id: int) -> tuple[GiveawayRecord | None, list[int]]:
        rec = self.get(message_id)
        if not rec:
            return None, []
        pool = self.entries(message_id)
        k = min(rec.winner_count, len(pool))
        winners = random.sample(pool, k) if k > 0 else []
        self.conn.execute(
            "UPDATE giveaways SET ended = 1, winners = ? WHERE message_id = ?",
            (json.dumps(winners), message_id),
        )
        self.conn.commit()
        return self.get(message_id), winners


def get_giveaway_store(bot) -> GiveawayStore:
    if not hasattr(bot, "_giveaway_store"):
        bot._giveaway_store = GiveawayStore(bot.db.conn)
    return bot._giveaway_store
