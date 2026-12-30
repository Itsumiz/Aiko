import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime


@dataclass(slots=True)
class ScheduleRecord:
    sched_id: int
    guild_id: int
    channel_id: int
    author_id: int
    title: str
    content: str
    color: int
    interval_sec: int  # 0 = one-shot
    next_run: int
    enabled: bool = True
    runs: int = 0


class ScheduleStore:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS scheduled_posts (
                sched_id     INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id     INTEGER NOT NULL,
                channel_id   INTEGER NOT NULL,
                author_id    INTEGER NOT NULL,
                title        TEXT NOT NULL,
                content      TEXT NOT NULL,
                color        INTEGER NOT NULL DEFAULT 5793266,
                interval_sec INTEGER NOT NULL DEFAULT 0,
                next_run     INTEGER NOT NULL,
                enabled      INTEGER NOT NULL DEFAULT 1,
                runs         INTEGER NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS idx_scheduled_due
                ON scheduled_posts (enabled, next_run);
            """
        )
        self.conn.commit()

    def _row(self, r: tuple) -> ScheduleRecord:
        return ScheduleRecord(
            sched_id=int(r[0]),
            guild_id=int(r[1]),
            channel_id=int(r[2]),
            author_id=int(r[3]),
            title=r[4],
            content=r[5],
            color=int(r[6]),
            interval_sec=int(r[7]),
            next_run=int(r[8]),
            enabled=bool(r[9]),
            runs=int(r[10]),
        )

    def create(
        self,
        *,
        guild_id: int,
        channel_id: int,
        author_id: int,
        title: str,
        content: str,
        color: int,
        interval_sec: int,
        next_run: int,
    ) -> ScheduleRecord:
        cur = self.conn.execute(
            """
            INSERT INTO scheduled_posts
            (guild_id, channel_id, author_id, title, content, color, interval_sec, next_run, enabled, runs)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, 0)
            """,
            (
                guild_id,
                channel_id,
                author_id,
                title.strip()[:120],
                content.strip()[:2000],
                color,
                max(0, interval_sec),
                next_run,
            ),
        )
        self.conn.commit()
        return self.get(int(cur.lastrowid))  # type: ignore[return-value]

    def get(self, sched_id: int | None) -> ScheduleRecord | None:
        if not sched_id:
            return None
        row = self.conn.execute(
            "SELECT sched_id, guild_id, channel_id, author_id, title, content, color, "
            "interval_sec, next_run, enabled, runs FROM scheduled_posts WHERE sched_id = ?",
            (sched_id,),
        ).fetchone()
        return self._row(row) if row else None

    def list_guild(self, guild_id: int | None) -> list[ScheduleRecord]:
        if not guild_id:
            return []
        rows = self.conn.execute(
            "SELECT sched_id, guild_id, channel_id, author_id, title, content, color, "
            "interval_sec, next_run, enabled, runs FROM scheduled_posts "
            "WHERE guild_id = ? ORDER BY next_run ASC LIMIT 25",
            (guild_id,),
        ).fetchall()
        return [self._row(r) for r in rows]

    def get_due(self) -> list[ScheduleRecord]:
        now = int(datetime.now(UTC).timestamp())
        rows = self.conn.execute(
            "SELECT sched_id, guild_id, channel_id, author_id, title, content, color, "
            "interval_sec, next_run, enabled, runs FROM scheduled_posts "
            "WHERE enabled = 1 AND next_run <= ? ORDER BY next_run ASC",
            (now,),
        ).fetchall()
        return [self._row(r) for r in rows]

    def mark_ran(self, rec: ScheduleRecord) -> None:
        now = int(datetime.now(UTC).timestamp())
        if rec.interval_sec <= 0:
            self.conn.execute(
                "UPDATE scheduled_posts SET enabled = 0, runs = runs + 1 WHERE sched_id = ?",
                (rec.sched_id,),
            )
        else:
            nxt = rec.next_run
            while nxt <= now:
                nxt += rec.interval_sec
            self.conn.execute(
                "UPDATE scheduled_posts SET next_run = ?, runs = runs + 1 WHERE sched_id = ?",
                (nxt, rec.sched_id),
            )
        self.conn.commit()

    def toggle(self, guild_id: int, sched_id: int) -> ScheduleRecord | None:
        rec = self.get(sched_id)
        if not rec or rec.guild_id != guild_id:
            return None
        new_en = not rec.enabled
        now = int(datetime.now(UTC).timestamp())
        nxt = rec.next_run
        if new_en and nxt <= now and rec.interval_sec > 0:
            nxt = now + rec.interval_sec
        self.conn.execute(
            "UPDATE scheduled_posts SET enabled = ?, next_run = ? WHERE sched_id = ?",
            (int(new_en), nxt, sched_id),
        )
        self.conn.commit()
        return self.get(sched_id)

    def set_channel(self, guild_id: int, sched_id: int, channel_id: int) -> ScheduleRecord | None:
        rec = self.get(sched_id)
        if not rec or rec.guild_id != guild_id:
            return None
        self.conn.execute(
            "UPDATE scheduled_posts SET channel_id = ? WHERE sched_id = ?",
            (channel_id, sched_id),
        )
        self.conn.commit()
        return self.get(sched_id)

    def delete(self, guild_id: int, sched_id: int) -> bool:
        cur = self.conn.execute(
            "DELETE FROM scheduled_posts WHERE guild_id = ? AND sched_id = ?",
            (guild_id, sched_id),
        )
        self.conn.commit()
        return cur.rowcount > 0


def get_schedule_store(bot) -> ScheduleStore:
    if not hasattr(bot, "_schedule_store"):
        bot._schedule_store = ScheduleStore(bot.db.conn)
    return bot._schedule_store
