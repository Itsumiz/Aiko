import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, datetime


@dataclass(slots=True)
class EventRecord:
    message_id: int
    guild_id: int
    channel_id: int
    host_id: int
    title: str
    description: str
    location: str
    starts_at: int
    capacity: int = 0
    banner_url: str | None = None
    reminded: bool = False
    cancelled: bool = False
    rsvps: dict[str, list[int]] = field(
        default_factory=lambda: {"going": [], "maybe": [], "declined": [], "waitlist": []}
    )


class EventStore:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS events (
                message_id  INTEGER PRIMARY KEY,
                guild_id    INTEGER NOT NULL,
                channel_id  INTEGER NOT NULL,
                host_id     INTEGER NOT NULL,
                title       TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                location    TEXT NOT NULL DEFAULT '',
                starts_at   INTEGER NOT NULL,
                capacity    INTEGER NOT NULL DEFAULT 0,
                banner_url  TEXT,
                reminded    INTEGER NOT NULL DEFAULT 0,
                cancelled   INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS event_rsvps (
                message_id INTEGER NOT NULL,
                user_id    INTEGER NOT NULL,
                status     TEXT NOT NULL,
                updated_at INTEGER NOT NULL,
                PRIMARY KEY (message_id, user_id),
                FOREIGN KEY (message_id) REFERENCES events(message_id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_events_guild_start
                ON events (guild_id, cancelled, starts_at);
            CREATE INDEX IF NOT EXISTS idx_events_remind
                ON events (cancelled, reminded, starts_at);
            """
        )
        self.conn.commit()

    def _load_rsvps(self, message_id: int) -> dict[str, list[int]]:
        buckets: dict[str, list[int]] = {"going": [], "maybe": [], "declined": [], "waitlist": []}
        rows = self.conn.execute(
            "SELECT user_id, status FROM event_rsvps WHERE message_id = ? ORDER BY updated_at ASC",
            (message_id,),
        ).fetchall()
        for uid, st in rows:
            if st in buckets:
                buckets[st].append(int(uid))
        return buckets

    def _row(self, r: tuple) -> EventRecord:
        return EventRecord(
            message_id=int(r[0]),
            guild_id=int(r[1]),
            channel_id=int(r[2]),
            host_id=int(r[3]),
            title=r[4],
            description=r[5],
            location=r[6],
            starts_at=int(r[7]),
            capacity=int(r[8]),
            banner_url=r[9],
            reminded=bool(r[10]),
            cancelled=bool(r[11]),
            rsvps=self._load_rsvps(int(r[0])),
        )

    def create(
        self,
        *,
        message_id: int,
        guild_id: int,
        channel_id: int,
        host_id: int,
        title: str,
        description: str,
        location: str,
        starts_at: int,
        capacity: int = 0,
        banner_url: str | None = None,
    ) -> EventRecord:
        cap = max(0, min(500, capacity))
        self.conn.execute(
            """
            INSERT INTO events
            (message_id, guild_id, channel_id, host_id, title, description, location, starts_at, capacity, banner_url)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                message_id,
                guild_id,
                channel_id,
                host_id,
                title.strip()[:120],
                description.strip()[:1200],
                location.strip()[:120],
                starts_at,
                cap,
                banner_url,
            ),
        )
        self.conn.commit()
        return self.get(message_id)  # type: ignore[return-value]

    def get(self, message_id: int | None) -> EventRecord | None:
        if not message_id:
            return None
        row = self.conn.execute(
            "SELECT message_id, guild_id, channel_id, host_id, title, description, "
            "location, starts_at, capacity, banner_url, reminded, cancelled "
            "FROM events WHERE message_id = ?",
            (message_id,),
        ).fetchone()
        return self._row(row) if row else None

    def list_upcoming(self, guild_id: int, *, include_past: bool = False) -> list[EventRecord]:
        now = int(datetime.now(UTC).timestamp())
        if include_past:
            rows = self.conn.execute(
                "SELECT message_id, guild_id, channel_id, host_id, title, description, "
                "location, starts_at, capacity, banner_url, reminded, cancelled "
                "FROM events WHERE guild_id = ? AND cancelled = 0 ORDER BY starts_at DESC LIMIT 25",
                (guild_id,),
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT message_id, guild_id, channel_id, host_id, title, description, "
                "location, starts_at, capacity, banner_url, reminded, cancelled "
                "FROM events WHERE guild_id = ? AND cancelled = 0 AND starts_at >= ? "
                "ORDER BY starts_at ASC LIMIT 25",
                (guild_id, now - 3600),
            ).fetchall()
        return [self._row(r) for r in rows]

    def get_due_reminders(self, lead_seconds: int = 300) -> list[EventRecord]:
        now = int(datetime.now(UTC).timestamp())
        rows = self.conn.execute(
            "SELECT message_id, guild_id, channel_id, host_id, title, description, "
            "location, starts_at, capacity, banner_url, reminded, cancelled "
            "FROM events WHERE cancelled = 0 AND reminded = 0 AND starts_at <= ? AND starts_at >= ?",
            (now + lead_seconds, now - 900),
        ).fetchall()
        return [self._row(r) for r in rows]

    def mark_reminded(self, message_id: int) -> None:
        self.conn.execute("UPDATE events SET reminded = 1 WHERE message_id = ?", (message_id,))
        self.conn.commit()

    def set_cancelled(self, message_id: int, cancelled: bool = True) -> EventRecord | None:
        self.conn.execute(
            "UPDATE events SET cancelled = ? WHERE message_id = ?",
            (1 if cancelled else 0, message_id),
        )
        self.conn.commit()
        return self.get(message_id)

    def set_rsvp(self, message_id: int, user_id: int, status: str) -> tuple[str, int | None]:
        """Set or toggle RSVP. Returns (final_status, promoted_user_id_from_waitlist)."""
        rec = self.get(message_id)
        if not rec:
            return "none", None

        now = int(datetime.now(UTC).timestamp())
        cur = self.conn.execute(
            "SELECT status FROM event_rsvps WHERE message_id = ? AND user_id = ?",
            (message_id, user_id),
        ).fetchone()
        prev_status = cur[0] if cur else None
        promoted: int | None = None

        if prev_status == status or (prev_status == "waitlist" and status == "going"):
            self.conn.execute(
                "DELETE FROM event_rsvps WHERE message_id = ? AND user_id = ?",
                (message_id, user_id),
            )
            final_status = "removed"
        else:
            target = status
            if status == "going" and rec.capacity > 0 and prev_status != "going":
                if len(rec.rsvps["going"]) >= rec.capacity:
                    target = "waitlist"
            self.conn.execute(
                """
                INSERT INTO event_rsvps (message_id, user_id, status, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(message_id, user_id) DO UPDATE SET
                    status = excluded.status,
                    updated_at = excluded.updated_at
                """,
                (message_id, user_id, target, now),
            )
            final_status = target

        # Promote first waitlisted attendee if a Going slot just freed up
        if prev_status == "going" and final_status != "going" and rec.capacity > 0:
            wl = self.conn.execute(
                "SELECT user_id FROM event_rsvps WHERE message_id = ? AND status = 'waitlist' "
                "ORDER BY updated_at ASC LIMIT 1",
                (message_id,),
            ).fetchone()
            if wl:
                promoted = int(wl[0])
                self.conn.execute(
                    "UPDATE event_rsvps SET status = 'going' WHERE message_id = ? AND user_id = ?",
                    (message_id, promoted),
                )

        self.conn.commit()
        return final_status, promoted


def get_event_store(bot) -> EventStore:
    if not hasattr(bot, "_event_store"):
        bot._event_store = EventStore(bot.db.conn)
    return bot._event_store
