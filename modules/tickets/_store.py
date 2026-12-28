import io
import sqlite3
from dataclasses import dataclass

import discord


@dataclass(slots=True)
class TicketConfig:
    guild_id: int
    category_id: int | None = None
    staff_role_id: int | None = None
    log_channel_id: int | None = None
    counter: int = 0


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
                counter        INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS tickets (
                channel_id INTEGER PRIMARY KEY,
                guild_id   INTEGER NOT NULL,
                owner_id   INTEGER NOT NULL,
                number     INTEGER NOT NULL,
                reason     TEXT NOT NULL DEFAULT '',
                claimed_by INTEGER,
                closed_by  INTEGER,
                status     TEXT NOT NULL DEFAULT 'open'
            );
            CREATE INDEX IF NOT EXISTS idx_tickets_guild_owner_status
                ON tickets (guild_id, owner_id, status);
            """
        )
        self.conn.commit()

    def get_config(self, guild_id: int | None) -> TicketConfig:
        if guild_id is None:
            return TicketConfig(guild_id=0)
        row = self.conn.execute(
            "SELECT guild_id, category_id, staff_role_id, log_channel_id, counter "
            "FROM ticket_config WHERE guild_id = ?",
            (guild_id,),
        ).fetchone()
        return TicketConfig(*row) if row else TicketConfig(guild_id=guild_id)

    def update_config(
        self,
        guild_id: int,
        *,
        category_id: int | None = ...,  # type: ignore[assignment]
        staff_role_id: int | None = ...,  # type: ignore[assignment]
        log_channel_id: int | None = ...,  # type: ignore[assignment]
    ) -> TicketConfig:
        cfg = self.get_config(guild_id)
        if category_id is not ...:
            cfg.category_id = category_id
        if staff_role_id is not ...:
            cfg.staff_role_id = staff_role_id
        if log_channel_id is not ...:
            cfg.log_channel_id = log_channel_id

        self.conn.execute(
            """
            INSERT INTO ticket_config (guild_id, category_id, staff_role_id, log_channel_id, counter)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET
                category_id = excluded.category_id,
                staff_role_id = excluded.staff_role_id,
                log_channel_id = excluded.log_channel_id
            """,
            (cfg.guild_id, cfg.category_id, cfg.staff_role_id, cfg.log_channel_id, cfg.counter),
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

    def create_ticket(
        self,
        *,
        channel_id: int,
        guild_id: int,
        owner_id: int,
        number: int,
        reason: str,
    ) -> TicketRecord:
        record = TicketRecord(
            channel_id=channel_id,
            guild_id=guild_id,
            owner_id=owner_id,
            number=number,
            reason=reason,
        )
        self.conn.execute(
            "INSERT INTO tickets (channel_id, guild_id, owner_id, number, reason) "
            "VALUES (?, ?, ?, ?, ?)",
            (channel_id, guild_id, owner_id, number, reason),
        )
        self.conn.commit()
        return record

    def get_ticket(self, channel_id: int | None) -> TicketRecord | None:
        if channel_id is None:
            return None
        row = self.conn.execute(
            "SELECT channel_id, guild_id, owner_id, number, reason, claimed_by, closed_by, status "
            "FROM tickets WHERE channel_id = ?",
            (channel_id,),
        ).fetchone()
        return TicketRecord(*row) if row else None

    def get_open_ticket_for_user(self, guild_id: int, owner_id: int) -> TicketRecord | None:
        row = self.conn.execute(
            "SELECT channel_id, guild_id, owner_id, number, reason, claimed_by, closed_by, status "
            "FROM tickets WHERE guild_id = ? AND owner_id = ? AND status = 'open' LIMIT 1",
            (guild_id, owner_id),
        ).fetchone()
        return TicketRecord(*row) if row else None

    def set_claimed(self, channel_id: int, user_id: int | None) -> TicketRecord | None:
        self.conn.execute(
            "UPDATE tickets SET claimed_by = ? WHERE channel_id = ?",
            (user_id, channel_id),
        )
        self.conn.commit()
        return self.get_ticket(channel_id)

    def set_status(
        self,
        channel_id: int,
        status: str,
        *,
        closed_by: int | None = None,
    ) -> TicketRecord | None:
        self.conn.execute(
            "UPDATE tickets SET status = ?, closed_by = ? WHERE channel_id = ?",
            (status, closed_by, channel_id),
        )
        self.conn.commit()
        return self.get_ticket(channel_id)

    def delete_ticket(self, channel_id: int) -> None:
        self.conn.execute("DELETE FROM tickets WHERE channel_id = ?", (channel_id,))
        self.conn.commit()


async def build_transcript(channel: discord.TextChannel, ticket: TicketRecord) -> discord.File:
    """Export recent ticket messages as a clean readable text file."""
    lines = [
        f"Ticket #{ticket.number:04d} — #{channel.name}",
        f"Owner ID: {ticket.owner_id}",
        f"Reason: {ticket.reason or 'No reason provided'}",
        "-" * 48,
        "",
    ]

    async for msg in channel.history(limit=500, oldest_first=True):
        if msg.author.bot and not msg.content and not msg.attachments:
            continue
        ts = msg.created_at.strftime("%Y-%m-%d %H:%M")
        body = msg.content or ""
        if msg.attachments:
            urls = " ".join(a.url for a in msg.attachments)
            body = f"{body} {urls}".strip()
        lines.append(f"[{ts}] {msg.author}: {body}")

    buf = io.BytesIO("\n".join(lines).encode("utf-8"))
    return discord.File(buf, filename=f"ticket-{ticket.number:04d}.txt")
