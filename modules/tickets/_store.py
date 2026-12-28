import io
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime

import discord

DEFAULT_TOPICS: tuple[tuple[str, str], ...] = (
    ("Support", "General help or questions"),
    ("Report", "Report a member or issue"),
    ("Bug", "Something is broken or acting weird"),
    ("Other", "Anything else"),
)

VALID_PRIORITIES: tuple[str, ...] = ("low", "normal", "high", "urgent")


@dataclass(slots=True)
class TicketConfig:
    guild_id: int
    category_id: int | None = None
    staff_role_id: int | None = None
    log_channel_id: int | None = None
    counter: int = 0
    max_open: int = 1
    dm_transcript: bool = True
    welcome_msg: str = ""


@dataclass(slots=True)
class TicketTopic:
    guild_id: int
    name: str
    description: str = ""
    staff_role_id: int | None = None
    category_id: int | None = None


@dataclass(slots=True)
class TicketRecord:
    channel_id: int
    guild_id: int
    owner_id: int
    number: int
    reason: str = ""
    claimed_by: int | None = None
    closed_by: int | None = None
    status: str = "open"
    topic: str = "Support"
    priority: str = "normal"
    close_reason: str = ""
    created_at: int = 0
    closed_at: int | None = None


@dataclass(slots=True)
class BlacklistEntry:
    guild_id: int
    user_id: int
    reason: str
    added_by: int
    created_at: int


@dataclass(slots=True)
class TicketStats:
    total: int
    open_count: int
    closed_count: int
    top_staff: list[tuple[int, int]]


def _now_ts() -> int:
    return int(datetime.now(UTC).timestamp())


class TicketStore:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS ticket_config (
                guild_id       INTEGER PRIMARY KEY,
                category_id    INTEGER,
                staff_role_id  INTEGER,
                log_channel_id INTEGER,
                counter        INTEGER NOT NULL DEFAULT 0,
                max_open       INTEGER NOT NULL DEFAULT 1,
                dm_transcript  INTEGER NOT NULL DEFAULT 1,
                welcome_msg    TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS tickets (
                channel_id   INTEGER PRIMARY KEY,
                guild_id     INTEGER NOT NULL,
                owner_id     INTEGER NOT NULL,
                number       INTEGER NOT NULL,
                reason       TEXT NOT NULL DEFAULT '',
                claimed_by   INTEGER,
                closed_by    INTEGER,
                status       TEXT NOT NULL DEFAULT 'open',
                topic        TEXT NOT NULL DEFAULT 'Support',
                priority     TEXT NOT NULL DEFAULT 'normal',
                close_reason TEXT NOT NULL DEFAULT '',
                created_at   INTEGER NOT NULL DEFAULT 0,
                closed_at    INTEGER
            );
            CREATE TABLE IF NOT EXISTS ticket_topics (
                guild_id      INTEGER NOT NULL,
                name          TEXT NOT NULL,
                description   TEXT NOT NULL DEFAULT '',
                staff_role_id INTEGER,
                category_id   INTEGER,
                PRIMARY KEY (guild_id, name)
            );
            CREATE TABLE IF NOT EXISTS ticket_blacklist (
                guild_id   INTEGER NOT NULL,
                user_id    INTEGER NOT NULL,
                reason     TEXT NOT NULL DEFAULT '',
                added_by   INTEGER NOT NULL,
                created_at INTEGER NOT NULL,
                PRIMARY KEY (guild_id, user_id)
            );
            CREATE INDEX IF NOT EXISTS idx_tickets_guild_owner_status
                ON tickets (guild_id, owner_id, status);
            CREATE INDEX IF NOT EXISTS idx_tickets_guild_status
                ON tickets (guild_id, status, number DESC);
            """
        )

        # Auto-migrate existing databases safely
        cfg_cols = {
            r[1] for r in self.conn.execute("PRAGMA table_info(ticket_config)").fetchall()
        }
        if "max_open" not in cfg_cols:
            self.conn.execute("ALTER TABLE ticket_config ADD COLUMN max_open INTEGER NOT NULL DEFAULT 1")
        if "dm_transcript" not in cfg_cols:
            self.conn.execute("ALTER TABLE ticket_config ADD COLUMN dm_transcript INTEGER NOT NULL DEFAULT 1")
        if "welcome_msg" not in cfg_cols:
            self.conn.execute("ALTER TABLE ticket_config ADD COLUMN welcome_msg TEXT NOT NULL DEFAULT ''")

        tk_cols = {
            r[1] for r in self.conn.execute("PRAGMA table_info(tickets)").fetchall()
        }
        if "topic" not in tk_cols:
            self.conn.execute("ALTER TABLE tickets ADD COLUMN topic TEXT NOT NULL DEFAULT 'Support'")
        if "priority" not in tk_cols:
            self.conn.execute("ALTER TABLE tickets ADD COLUMN priority TEXT NOT NULL DEFAULT 'normal'")
        if "close_reason" not in tk_cols:
            self.conn.execute("ALTER TABLE tickets ADD COLUMN close_reason TEXT NOT NULL DEFAULT ''")
        if "created_at" not in tk_cols:
            self.conn.execute("ALTER TABLE tickets ADD COLUMN created_at INTEGER NOT NULL DEFAULT 0")
        if "closed_at" not in tk_cols:
            self.conn.execute("ALTER TABLE tickets ADD COLUMN closed_at INTEGER")

        self.conn.commit()

    # ── Config ──────────────────────────────────────────────────────────────

    def get_config(self, guild_id: int | None) -> TicketConfig:
        if guild_id is None:
            return TicketConfig(guild_id=0)
        row = self.conn.execute(
            "SELECT guild_id, category_id, staff_role_id, log_channel_id, counter, "
            "max_open, dm_transcript, welcome_msg "
            "FROM ticket_config WHERE guild_id = ?",
            (guild_id,),
        ).fetchone()
        if not row:
            return TicketConfig(guild_id=guild_id)
        return TicketConfig(
            guild_id=row[0],
            category_id=row[1],
            staff_role_id=row[2],
            log_channel_id=row[3],
            counter=row[4],
            max_open=max(1, min(5, int(row[5] or 1))),
            dm_transcript=bool(row[6]),
            welcome_msg=row[7] or "",
        )

    def update_config(
        self,
        guild_id: int,
        *,
        category_id: int | None = ...,  # type: ignore[assignment]
        staff_role_id: int | None = ...,  # type: ignore[assignment]
        log_channel_id: int | None = ...,  # type: ignore[assignment]
        max_open: int | None = None,
        dm_transcript: bool | None = None,
        welcome_msg: str | None = None,
    ) -> TicketConfig:
        cfg = self.get_config(guild_id)
        if category_id is not ...:
            cfg.category_id = category_id
        if staff_role_id is not ...:
            cfg.staff_role_id = staff_role_id
        if log_channel_id is not ...:
            cfg.log_channel_id = log_channel_id
        if max_open is not None:
            cfg.max_open = max(1, min(5, int(max_open)))
        if dm_transcript is not None:
            cfg.dm_transcript = bool(dm_transcript)
        if welcome_msg is not None:
            cfg.welcome_msg = welcome_msg.strip()[:500]

        self.conn.execute(
            """
            INSERT INTO ticket_config (
                guild_id, category_id, staff_role_id, log_channel_id, counter,
                max_open, dm_transcript, welcome_msg
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET
                category_id = excluded.category_id,
                staff_role_id = excluded.staff_role_id,
                log_channel_id = excluded.log_channel_id,
                max_open = excluded.max_open,
                dm_transcript = excluded.dm_transcript,
                welcome_msg = excluded.welcome_msg
            """,
            (
                cfg.guild_id,
                cfg.category_id,
                cfg.staff_role_id,
                cfg.log_channel_id,
                cfg.counter,
                cfg.max_open,
                int(cfg.dm_transcript),
                cfg.welcome_msg,
            ),
        )
        self.conn.commit()
        return cfg

    def next_number(self, guild_id: int) -> int:
        cfg = self.get_config(guild_id)
        num = cfg.counter + 1
        self.conn.execute(
            """
            INSERT INTO ticket_config (guild_id, category_id, staff_role_id, log_channel_id, counter)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET counter = excluded.counter
            """,
            (guild_id, cfg.category_id, cfg.staff_role_id, cfg.log_channel_id, num),
        )
        self.conn.commit()
        return num

    # ── Custom Topics ───────────────────────────────────────────────────────

    def get_topics(self, guild_id: int | None) -> list[TicketTopic]:
        if guild_id:
            rows = self.conn.execute(
                "SELECT guild_id, name, description, staff_role_id, category_id "
                "FROM ticket_topics WHERE guild_id = ? ORDER BY rowid ASC",
                (guild_id,),
            ).fetchall()
            if rows:
                return [TicketTopic(*r) for r in rows]
        return [TicketTopic(guild_id or 0, n, d) for n, d in DEFAULT_TOPICS]

    def has_custom_topics(self, guild_id: int | None) -> bool:
        if not guild_id:
            return False
        row = self.conn.execute(
            "SELECT 1 FROM ticket_topics WHERE guild_id = ? LIMIT 1",
            (guild_id,),
        ).fetchone()
        return row is not None

    def get_topic(self, guild_id: int, name: str) -> TicketTopic | None:
        low = name.strip().lower()
        for t in self.get_topics(guild_id):
            if t.name.lower() == low:
                return t
        return None

    def upsert_topic(
        self,
        guild_id: int,
        name: str,
        description: str = "",
        *,
        staff_role_id: int | None = None,
        category_id: int | None = None,
    ) -> TicketTopic:
        clean = name.strip()[:32]
        if not clean:
            raise ValueError("Topic name cannot be empty.")
        existing = self.conn.execute(
            "SELECT name FROM ticket_topics WHERE guild_id = ? AND lower(name) = lower(?)",
            (guild_id, clean),
        ).fetchone()
        if not existing:
            count = self.conn.execute(
                "SELECT COUNT(*) FROM ticket_topics WHERE guild_id = ?",
                (guild_id,),
            ).fetchone()[0]
            if count >= 8:
                raise ValueError("You can configure up to 8 custom ticket topics.")
        else:
            clean = existing[0]

        desc = description.strip()[:80]
        self.conn.execute(
            """
            INSERT INTO ticket_topics (guild_id, name, description, staff_role_id, category_id)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, name) DO UPDATE SET
                description = excluded.description,
                staff_role_id = COALESCE(excluded.staff_role_id, ticket_topics.staff_role_id),
                category_id = COALESCE(excluded.category_id, ticket_topics.category_id)
            """,
            (guild_id, clean, desc, staff_role_id, category_id),
        )
        self.conn.commit()
        return TicketTopic(guild_id, clean, desc, staff_role_id, category_id)

    def delete_topic(self, guild_id: int, name: str) -> bool:
        cur = self.conn.execute(
            "DELETE FROM ticket_topics WHERE guild_id = ? AND lower(name) = lower(?)",
            (guild_id, name.strip()),
        )
        self.conn.commit()
        return cur.rowcount > 0

    def reset_topics(self, guild_id: int) -> None:
        self.conn.execute("DELETE FROM ticket_topics WHERE guild_id = ?", (guild_id,))
        self.conn.commit()

    # ── Tickets ─────────────────────────────────────────────────────────────

    def _row_to_ticket(self, row: tuple) -> TicketRecord:
        return TicketRecord(
            channel_id=row[0],
            guild_id=row[1],
            owner_id=row[2],
            number=row[3],
            reason=row[4],
            claimed_by=row[5],
            closed_by=row[6],
            status=row[7],
            topic=row[8] or "Support",
            priority=row[9] or "normal",
            close_reason=row[10] or "",
            created_at=int(row[11] or 0),
            closed_at=row[12],
        )

    _SELECT_COLS = (
        "channel_id, guild_id, owner_id, number, reason, claimed_by, closed_by, "
        "status, topic, priority, close_reason, created_at, closed_at"
    )

    def create_ticket(
        self,
        *,
        channel_id: int,
        guild_id: int,
        owner_id: int,
        number: int,
        reason: str,
        topic: str = "Support",
        priority: str = "normal",
    ) -> TicketRecord:
        now = _now_ts()
        record = TicketRecord(
            channel_id=channel_id,
            guild_id=guild_id,
            owner_id=owner_id,
            number=number,
            reason=reason,
            topic=topic or "Support",
            priority=priority if priority in VALID_PRIORITIES else "normal",
            created_at=now,
        )
        self.conn.execute(
            "INSERT INTO tickets "
            "(channel_id, guild_id, owner_id, number, reason, topic, priority, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                channel_id,
                guild_id,
                owner_id,
                number,
                reason,
                record.topic,
                record.priority,
                now,
            ),
        )
        self.conn.commit()
        return record

    def get_ticket(self, channel_id: int | None) -> TicketRecord | None:
        if channel_id is None:
            return None
        row = self.conn.execute(
            f"SELECT {self._SELECT_COLS} FROM tickets WHERE channel_id = ?",
            (channel_id,),
        ).fetchone()
        return self._row_to_ticket(row) if row else None

    def get_open_tickets_for_user(self, guild_id: int, owner_id: int) -> list[TicketRecord]:
        rows = self.conn.execute(
            f"SELECT {self._SELECT_COLS} FROM tickets "
            "WHERE guild_id = ? AND owner_id = ? AND status = 'open' ORDER BY number ASC",
            (guild_id, owner_id),
        ).fetchall()
        return [self._row_to_ticket(r) for r in rows]

    def list_tickets(self, guild_id: int | None, *, status: str | None = None) -> list[TicketRecord]:
        if not guild_id:
            return []
        if status in ("open", "closed"):
            rows = self.conn.execute(
                f"SELECT {self._SELECT_COLS} FROM tickets "
                "WHERE guild_id = ? AND status = ? ORDER BY number DESC",
                (guild_id, status),
            ).fetchall()
        else:
            rows = self.conn.execute(
                f"SELECT {self._SELECT_COLS} FROM tickets "
                "WHERE guild_id = ? ORDER BY CASE status WHEN 'open' THEN 0 ELSE 1 END, number DESC",
                (guild_id,),
            ).fetchall()
        return [self._row_to_ticket(r) for r in rows]

    def set_claimed(self, channel_id: int, user_id: int | None) -> TicketRecord | None:
        self.conn.execute(
            "UPDATE tickets SET claimed_by = ? WHERE channel_id = ?",
            (user_id, channel_id),
        )
        self.conn.commit()
        return self.get_ticket(channel_id)

    def set_priority(self, channel_id: int, priority: str) -> TicketRecord | None:
        level = priority.strip().lower()
        if level not in VALID_PRIORITIES:
            raise ValueError(f"Priority must be one of: {', '.join(VALID_PRIORITIES)}.")
        self.conn.execute(
            "UPDATE tickets SET priority = ? WHERE channel_id = ?",
            (level, channel_id),
        )
        self.conn.commit()
        return self.get_ticket(channel_id)

    def set_status(
        self,
        channel_id: int,
        status: str,
        *,
        closed_by: int | None = None,
        close_reason: str = "",
    ) -> TicketRecord | None:
        closed_at = _now_ts() if status == "closed" else None
        self.conn.execute(
            "UPDATE tickets SET status = ?, closed_by = ?, close_reason = ?, closed_at = ? "
            "WHERE channel_id = ?",
            (status, closed_by, close_reason.strip()[:300], closed_at, channel_id),
        )
        self.conn.commit()
        return self.get_ticket(channel_id)

    def delete_ticket(self, channel_id: int) -> None:
        self.conn.execute("DELETE FROM tickets WHERE channel_id = ?", (channel_id,))
        self.conn.commit()

    # ── Blacklist ───────────────────────────────────────────────────────────

    def get_blacklist_entry(self, guild_id: int, user_id: int) -> BlacklistEntry | None:
        row = self.conn.execute(
            "SELECT guild_id, user_id, reason, added_by, created_at "
            "FROM ticket_blacklist WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        ).fetchone()
        return BlacklistEntry(*row) if row else None

    def add_blacklist(
        self,
        guild_id: int,
        user_id: int,
        *,
        reason: str = "",
        added_by: int = 0,
    ) -> BlacklistEntry:
        entry = BlacklistEntry(guild_id, user_id, reason.strip()[:200], added_by, _now_ts())
        self.conn.execute(
            """
            INSERT INTO ticket_blacklist (guild_id, user_id, reason, added_by, created_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, user_id) DO UPDATE SET
                reason = excluded.reason,
                added_by = excluded.added_by,
                created_at = excluded.created_at
            """,
            (entry.guild_id, entry.user_id, entry.reason, entry.added_by, entry.created_at),
        )
        self.conn.commit()
        return entry

    def remove_blacklist(self, guild_id: int, user_id: int) -> bool:
        cur = self.conn.execute(
            "DELETE FROM ticket_blacklist WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        )
        self.conn.commit()
        return cur.rowcount > 0

    def list_blacklist(self, guild_id: int) -> list[BlacklistEntry]:
        rows = self.conn.execute(
            "SELECT guild_id, user_id, reason, added_by, created_at "
            "FROM ticket_blacklist WHERE guild_id = ? ORDER BY created_at DESC",
            (guild_id,),
        ).fetchall()
        return [BlacklistEntry(*r) for r in rows]

    # ── Stats ───────────────────────────────────────────────────────────────

    def get_stats(self, guild_id: int) -> TicketStats:
        cfg = self.get_config(guild_id)
        counts = dict(
            self.conn.execute(
                "SELECT status, COUNT(*) FROM tickets WHERE guild_id = ? GROUP BY status",
                (guild_id,),
            ).fetchall()
        )
        staff_rows = self.conn.execute(
            "SELECT claimed_by, COUNT(*) AS cnt FROM tickets "
            "WHERE guild_id = ? AND claimed_by IS NOT NULL "
            "GROUP BY claimed_by ORDER BY cnt DESC LIMIT 5",
            (guild_id,),
        ).fetchall()
        open_count = int(counts.get("open", 0))
        closed_count = int(counts.get("closed", 0))
        total = max(cfg.counter, open_count + closed_count)
        return TicketStats(
            total=total,
            open_count=open_count,
            closed_count=closed_count,
            top_staff=[(int(uid), int(cnt)) for uid, cnt in staff_rows],
        )


async def build_transcript(channel: discord.TextChannel, ticket: TicketRecord) -> discord.File:
    """Export recent ticket messages as a structured, readable text transcript."""
    messages: list[discord.Message] = []
    participants: dict[int, str] = {}

    async for msg in channel.history(limit=500, oldest_first=True):
        if msg.author.bot and not msg.content and not msg.attachments:
            continue
        messages.append(msg)
        participants.setdefault(msg.author.id, f"{msg.author} ({msg.author.id})")

    opened_str = (
        datetime.fromtimestamp(ticket.created_at, tz=UTC).strftime("%Y-%m-%d %H:%M UTC")
        if ticket.created_at
        else "Unknown"
    )
    lines = [
        f"Server:       {channel.guild.name} ({channel.guild.id})",
        f"Ticket:       #{ticket.number:04d} — #{channel.name}",
        f"Topic:        {ticket.topic} · Priority: {ticket.priority.title()}",
        f"Owner ID:     {ticket.owner_id}",
        f"Claimed By:   {ticket.claimed_by or 'Unclaimed'}",
        f"Opened At:    {opened_str}",
        f"Reason:       {ticket.reason or 'No reason provided'}",
    ]
    if ticket.closed_by:
        lines.append(f"Closed By:    {ticket.closed_by}")
    if ticket.close_reason:
        lines.append(f"Close Reason: {ticket.close_reason}")
    lines.extend(
        [
            f"Messages:     {len(messages)} · Participants: {len(participants)}",
            "-" * 60,
            "",
        ]
    )

    for msg in messages:
        ts = msg.created_at.strftime("%Y-%m-%d %H:%M")
        body = msg.content or ""
        if msg.attachments:
            urls = " ".join(a.url for a in msg.attachments)
            body = f"{body} {urls}".strip()
        lines.append(f"[{ts}] {msg.author}: {body}")

    buf = io.BytesIO("\n".join(lines).encode("utf-8"))
    return discord.File(buf, filename=f"ticket-{ticket.number:04d}.txt")
