import asyncio
import io
import math
import re

import discord

from core import emoji, ui
from modules.tickets._store import (
    VALID_PRIORITIES,
    TicketRecord,
    TicketStore,
    build_transcript,
)

_IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".webp")
_MAX_UPLOAD_BYTES = 8 * 1024 * 1024
_SLUG_RE = re.compile(r"[^a-z0-9]+")
TICKETS_PER_PAGE = 6

PRIORITY_META: dict[str, tuple[str, int]] = {
    "low": ("Low", ui.ACCENT),
    "normal": ("Normal", ui.GREEN),
    "high": ("High", ui.YELLOW),
    "urgent": ("Urgent", ui.RED),
}


def get_store(bot) -> TicketStore:
    if not hasattr(bot, "_ticket_store"):
        bot._ticket_store = TicketStore(bot.db.conn)
    return bot._ticket_store


def is_staff(member: discord.Member, staff_role_id: int | None) -> bool:
    if member.guild_permissions.manage_channels or member.guild_permissions.administrator:
        return True
    return bool(staff_role_id and any(r.id == staff_role_id for r in member.roles))


def _is_image(att: discord.Attachment) -> bool:
    if att.content_type and att.content_type.startswith("image/"):
        return True
    return att.filename.lower().endswith(_IMAGE_EXTS)


def _slug(text: str) -> str:
    clean = _SLUG_RE.sub("-", text.strip().lower()).strip("-")
    return (clean or "ticket")[:24]


def _next_priority(current: str) -> str:
    try:
        idx = VALID_PRIORITIES.index(current)
    except ValueError:
        idx = 1
    return VALID_PRIORITIES[(idx + 1) % len(VALID_PRIORITIES)]


def _staff_role_for_ticket(store: TicketStore, guild_id: int, topic_name: str | None) -> int | None:
    cfg = store.get_config(guild_id)
    if topic_name:
        topic = store.get_topic(guild_id, topic_name)
        if topic and topic.staff_role_id:
            return topic.staff_role_id
    return cfg.staff_role_id


async def create_ticket_channel(
    bot,
    guild: discord.Guild,
    member: discord.Member,
    reason: str = "",
    *,
    topic: str | None = None,
    uploads: list[discord.Attachment] | None = None,
) -> tuple[discord.TextChannel, TicketRecord]:
    store = get_store(bot)
    cfg = store.get_config(guild.id)

    bl = store.get_blacklist_entry(guild.id, member.id)
    if bl:
        why = f" (`{bl.reason}`)" if bl.reason else ""
        raise ValueError(f"You are blacklisted from opening tickets in this server{why}.")

    # Prune ghost open tickets whose channels were deleted, then enforce max_open
    active_channels: list[discord.TextChannel] = []
    for rec in store.get_open_tickets_for_user(guild.id, member.id):
        ch = guild.get_channel(rec.channel_id)
        if isinstance(ch, discord.TextChannel):
            active_channels.append(ch)
        else:
            store.delete_ticket(rec.channel_id)

    if len(active_channels) >= cfg.max_open:
        mentions = ", ".join(c.mention for c in active_channels)
        limit_note = (
            f"You already have an open ticket: {mentions}"
            if cfg.max_open == 1
            else f"You already have `{len(active_channels)}/{cfg.max_open}` open tickets: {mentions}"
        )
        raise ValueError(limit_note)

    topics = store.get_topics(guild.id)
    topic_obj = store.get_topic(guild.id, topic) if topic else (topics[0] if topics else None)
    topic_name = topic_obj.name if topic_obj else (topic or "Support")

    cat_id = (topic_obj.category_id if topic_obj and topic_obj.category_id else None) or cfg.category_id
    category = guild.get_channel(cat_id) if cat_id else None
    if not isinstance(category, discord.CategoryChannel):
        category = discord.utils.get(guild.categories, name="Tickets")
    if category is None:
        category = await guild.create_category("Tickets", reason="Aiko ticket system")
        store.update_config(guild.id, category_id=category.id)

    overwrites: dict[discord.Role | discord.Member, discord.PermissionOverwrite] = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        member: discord.PermissionOverwrite(
            view_channel=True,
            send_messages=True,
            read_message_history=True,
            attach_files=True,
            embed_links=True,
        ),
        guild.me: discord.PermissionOverwrite(
            view_channel=True,
            send_messages=True,
            manage_channels=True,
            manage_messages=True,
            read_message_history=True,
        ),
    }

    role_ids = {
        rid
        for rid in (cfg.staff_role_id, topic_obj.staff_role_id if topic_obj else None)
        if rid
    }
    for rid in role_ids:
        staff_role = guild.get_role(rid)
        if staff_role:
            overwrites[staff_role] = discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                manage_messages=True,
                read_message_history=True,
                attach_files=True,
            )

    number = store.next_number(guild.id)
    channel = await guild.create_text_channel(
        name=f"{_slug(topic_name)}-{number:04d}",
        category=category,
        overwrites=overwrites,
        topic=f"Ticket #{number:04d} · {topic_name} · {member} ({member.id})",
        reason=f"Ticket opened by {member}",
    )

    record = store.create_ticket(
        channel_id=channel.id,
        guild_id=guild.id,
        owner_id=member.id,
        number=number,
        reason=reason.strip()[:300],
        topic=topic_name,
    )

    view = TicketOpenView(bot, channel_id=channel.id, guild_id=guild.id)
    msg = await channel.send(view=view)
    view.track(msg)

    if cfg.welcome_msg:
        rendered = (
            cfg.welcome_msg.replace("{user}", member.mention)
            .replace("{topic}", topic_name)
            .replace("{number}", f"#{number:04d}")
        )
        await channel.send(view=ui.notice(rendered))

    if uploads:
        files: list[discord.File] = []
        gallery_items: list[discord.MediaGalleryItem] = []
        file_blocks: list[discord.ui.File] = []

        for idx, att in enumerate(uploads[:4]):
            if att.size > _MAX_UPLOAD_BYTES:
                continue
            try:
                raw = await att.read()
            except discord.HTTPException:
                continue
            fname = f"ticket_{idx}_{att.filename.replace(' ', '_')}"
            files.append(discord.File(io.BytesIO(raw), filename=fname))
            if _is_image(att):
                gallery_items.append(discord.MediaGalleryItem(f"attachment://{fname}"))
            else:
                file_blocks.append(discord.ui.File(f"attachment://{fname}"))

        if files:
            c_items: list[discord.ui.ViewItem] = [
                discord.ui.TextDisplay(f"### {emoji.get('proof')} Attached Files")
            ]
            if gallery_items:
                c_items.append(discord.ui.MediaGallery(*gallery_items))
            c_items.extend(file_blocks)
            await channel.send(
                view=discord.ui.DesignerView(discord.ui.Container(*c_items, color=ui.ACCENT)),
                files=files,
            )

    return channel, record


async def lock_ticket_channel(
    bot,
    channel: discord.TextChannel,
    closed_by: discord.Member,
    *,
    close_reason: str = "",
) -> TicketRecord:
    store = get_store(bot)
    ticket = store.get_ticket(channel.id)
    if not ticket:
        raise ValueError("This channel is not a ticket.")

    owner = channel.guild.get_member(ticket.owner_id)
    if owner:
        await channel.set_permissions(
            owner,
            view_channel=True,
            send_messages=False,
            read_message_history=True,
        )

    updated = store.set_status(
        channel.id,
        "closed",
        closed_by=closed_by.id,
        close_reason=close_reason,
    )
    assert updated is not None

    cfg = store.get_config(channel.guild.id)
    if cfg.dm_transcript and owner and not owner.bot:
        await _send_close_dm(owner, channel, updated, closed_by)

    return updated


async def _send_close_dm(
    owner: discord.Member,
    channel: discord.TextChannel,
    ticket: TicketRecord,
    closed_by: discord.Member,
) -> None:
    async def _dispatch() -> None:
        file = await build_transcript(channel, ticket)
        reason_line = f"\n**Reason** {ticket.close_reason}" if ticket.close_reason else ""
        view = discord.ui.DesignerView(
            discord.ui.Container(
                discord.ui.TextDisplay(
                    f"### {emoji.get('lock')} Ticket #{ticket.number:04d} Closed\n"
                    f"**Server** {channel.guild.name}\n"
                    f"**Topic** `{ticket.topic}` · **Closed by** `{closed_by.display_name}`"
                    f"{reason_line}"
                ),
                discord.ui.File(f"attachment://{file.filename}"),
                color=ui.YELLOW,
            )
        )
        await owner.send(view=view, file=file)

    try:
        await asyncio.wait_for(_dispatch(), timeout=2.5)
    except (TimeoutError, discord.HTTPException):
        pass


def _transcript_view(ticket: TicketRecord, filename: str) -> discord.ui.DesignerView:
    closer = f" · Closed by <@{ticket.closed_by}>" if ticket.closed_by else ""
    reason = f"\n**Close Reason** {ticket.close_reason}" if ticket.close_reason else ""
    return discord.ui.DesignerView(
        discord.ui.Container(
            discord.ui.TextDisplay(
                f"### {emoji.get('transcript')} Transcript · Ticket #{ticket.number:04d}\n"
                f"**Topic** `{ticket.topic}` · **Priority** `{ticket.priority.title()}`\n"
                f"**Owner** <@{ticket.owner_id}>{closer}{reason}"
            ),
            discord.ui.File(f"attachment://{filename}"),
            color=ui.ACCENT,
        )
    )


# ── Modals ──────────────────────────────────────────────────────────────────


class OpenTicketModal(discord.ui.DesignerModal):
    """Components V2 modal with dynamic server topics, details, and file uploads."""

    def __init__(self, bot, guild_id: int | None = None, *, default_topic: str | None = None):
        super().__init__(title="Open a Ticket")
        self.bot = bot
        topics = get_store(bot).get_topics(guild_id)[:8]

        options = [
            discord.RadioGroupOption(
                label=t.name[:100],
                value=t.name[:100],
                description=(t.description[:100] if t.description else None),
                default=(
                    t.name.lower() == default_topic.lower()
                    if default_topic
                    else idx == 0
                ),
            )
            for idx, t in enumerate(topics)
        ]

        self.topic_radio = discord.ui.RadioGroup(options=options, required=True)
        self.reason_input = discord.ui.InputText(
            style=discord.InputTextStyle.paragraph,
            placeholder="Briefly describe what you need help with...",
            max_length=300,
            required=False,
        )
        self.file_upload = discord.ui.FileUpload(
            min_values=0,
            max_values=4,
            required=False,
        )

        self.add_item(discord.ui.Label("Topic", self.topic_radio))
        self.add_item(
            discord.ui.Label(
                "Details",
                self.reason_input,
                description="Optional — helps staff help you faster",
            )
        )
        self.add_item(
            discord.ui.Label(
                "Screenshots / Files",
                self.file_upload,
                description="Optional — attach up to 4 files",
            )
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return await interaction.response.send_message(
                view=ui.err("Tickets can only be opened in a server."),
                ephemeral=True,
            )

        await interaction.response.defer(ephemeral=True)
        topic = self.topic_radio.value or "Support"
        reason = (self.reason_input.value or "").strip()
        uploads = list(self.file_upload.values) if self.file_upload.values else []

        try:
            channel, _ = await create_ticket_channel(
                self.bot,
                interaction.guild,
                interaction.user,
                reason,
                topic=topic,
                uploads=uploads,
            )
        except ValueError as err:
            return await interaction.followup.send(view=ui.warn(str(err)), ephemeral=True)
        except discord.Forbidden:
            return await interaction.followup.send(
                view=ui.err("I need `Manage Channels` permission to create tickets."),
                ephemeral=True,
            )

        await interaction.followup.send(
            view=ui.ok(f"Ticket created: {channel.mention}"),
            ephemeral=True,
        )


class CloseTicketModal(discord.ui.DesignerModal):
    """Modal for closing a ticket with an optional reason."""

    def __init__(self, bot, message: discord.Message | None):
        super().__init__(title="Close Ticket")
        self.bot = bot
        self.source_message = message
        self.reason_input = discord.ui.InputText(
            style=discord.InputTextStyle.short,
            placeholder="Resolved, duplicate, inactive... (optional)",
            max_length=250,
            required=False,
        )
        self.add_item(discord.ui.Label("Close Reason", self.reason_input))

    async def callback(self, interaction: discord.Interaction) -> None:
        if not isinstance(interaction.channel, discord.TextChannel) or not isinstance(
            interaction.user, discord.Member
        ):
            return

        store = get_store(self.bot)
        ticket = store.get_ticket(interaction.channel_id)
        if not ticket:
            return await interaction.response.send_message(
                view=ui.err("Ticket record not found."),
                ephemeral=True,
            )

        staff_role_id = _staff_role_for_ticket(store, ticket.guild_id, ticket.topic)
        if interaction.user.id != ticket.owner_id and not is_staff(interaction.user, staff_role_id):
            return await interaction.response.send_message(
                view=ui.err("Only the ticket owner or staff can close this ticket."),
                ephemeral=True,
            )

        await interaction.response.defer(ephemeral=True)
        reason = (self.reason_input.value or "").strip()
        await lock_ticket_channel(self.bot, interaction.channel, interaction.user, close_reason=reason)

        closed_view = TicketClosedView(
            self.bot,
            channel_id=interaction.channel_id,
            guild_id=interaction.guild_id,
        )
        if self.source_message:
            closed_view.track(self.source_message)
            try:
                await self.source_message.edit(view=closed_view)
            except discord.HTTPException:
                msg = await interaction.channel.send(view=closed_view)
                closed_view.track(msg)
        else:
            msg = await interaction.channel.send(view=closed_view)
            closed_view.track(msg)

        await interaction.followup.send(view=ui.ok("Ticket closed."), ephemeral=True)


class TopicAddModal(discord.ui.DesignerModal):
    """Modal for adding a custom ticket topic from setup."""

    def __init__(self, bot, guild_id: int):
        super().__init__(title="Add Ticket Topic")
        self.bot = bot
        self.guild_id = guild_id
        self.name_input = discord.ui.InputText(
            style=discord.InputTextStyle.short,
            placeholder="e.g. Billing, Staff App, Bug Report",
            max_length=32,
            required=True,
        )
        self.desc_input = discord.ui.InputText(
            style=discord.InputTextStyle.short,
            placeholder="Short description shown in the ticket modal",
            max_length=80,
            required=False,
        )
        self.add_item(discord.ui.Label("Topic Name", self.name_input))
        self.add_item(discord.ui.Label("Description", self.desc_input))

    async def callback(self, interaction: discord.Interaction) -> None:
        store = get_store(self.bot)
        try:
            topic = store.upsert_topic(
                self.guild_id,
                self.name_input.value or "",
                self.desc_input.value or "",
            )
        except ValueError as err:
            return await interaction.response.send_message(view=ui.err(str(err)), ephemeral=True)

        await interaction.response.edit_message(
            view=TicketSetupView(self.bot, guild_id=self.guild_id, status=f"added topic {topic.name}")
        )


class WelcomeMsgModal(discord.ui.DesignerModal):
    """Modal for configuring an automatic welcome message inside new tickets."""

    def __init__(self, bot, guild_id: int):
        super().__init__(title="Ticket Welcome Message")
        self.bot = bot
        self.guild_id = guild_id
        current = get_store(bot).get_config(guild_id).welcome_msg
        self.msg_input = discord.ui.InputText(
            style=discord.InputTextStyle.paragraph,
            placeholder="Hi {user}, staff will help with your {topic} ticket shortly. (Leave blank to disable)",
            value=current,
            max_length=500,
            required=False,
        )
        self.add_item(
            discord.ui.Label(
                "Message",
                self.msg_input,
                description="Placeholders: {user}, {topic}, {number}",
            )
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        get_store(self.bot).update_config(self.guild_id, welcome_msg=self.msg_input.value or "")
        await interaction.response.edit_message(
            view=TicketSetupView(self.bot, guild_id=self.guild_id, status="welcome message updated")
        )


# ── Persistent Views ────────────────────────────────────────────────────────


class TicketSetupView(ui.PersistentView):
    """Interactive server setup dashboard for tickets."""

    def build(self) -> None:
        guild_id = self.state.get("guild_id")
        store = get_store(self.bot)
        cfg = store.get_config(guild_id)
        topics = store.get_topics(guild_id)
        status = self.state.get("status")

        cat = f"<#{cfg.category_id}>" if cfg.category_id else "*auto (`Tickets`)*"
        role = f"<@&{cfg.staff_role_id}>" if cfg.staff_role_id else "*admins only*"
        logs = f"<#{cfg.log_channel_id}>" if cfg.log_channel_id else "*off*"
        dm_state = f"{emoji.get('on')} On" if cfg.dm_transcript else f"{emoji.get('off')} Off"
        topic_str = " · ".join(f"`{t.name}`" for t in topics[:6])
        if len(topics) > 6:
            topic_str += f" +{len(topics) - 6}"
        welcome = "*custom*" if cfg.welcome_msg else "*off*"

        cat_select = discord.ui.Select(
            select_type=discord.ComponentType.channel_select,
            channel_types=[discord.ChannelType.category],
            placeholder="Ticket category (optional)",
            custom_id="aiko:ticket:setup:category",
        )
        role_select = discord.ui.Select(
            select_type=discord.ComponentType.role_select,
            placeholder="Staff role (optional)",
            custom_id="aiko:ticket:setup:role",
        )
        log_select = discord.ui.Select(
            select_type=discord.ComponentType.channel_select,
            channel_types=[discord.ChannelType.text],
            placeholder="Transcript log channel (optional)",
            custom_id="aiko:ticket:setup:log",
        )

        dm_btn = discord.ui.Button(
            label=f"DM Receipt: {'On' if cfg.dm_transcript else 'Off'}",
            style=discord.ButtonStyle.success if cfg.dm_transcript else discord.ButtonStyle.secondary,
            custom_id="aiko:ticket:setup:dm",
        )
        max_btn = discord.ui.Button(
            label=f"Max/User: {cfg.max_open}",
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:ticket:setup:max",
        )
        topic_btn = discord.ui.Button(
            label="+ Topic",
            emoji=emoji.obj("add"),
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:ticket:setup:topic",
        )
        welcome_btn = discord.ui.Button(
            label="Welcome",
            emoji=emoji.obj("edit"),
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:ticket:setup:welcome",
        )
        post_btn = discord.ui.Button(
            label="Post Panel Here",
            emoji=emoji.obj("send"),
            style=discord.ButtonStyle.success,
            custom_id="aiko:ticket:setup:post",
        )

        cat_select.callback = self._on_category
        role_select.callback = self._on_role
        log_select.callback = self._on_log
        dm_btn.callback = self._on_toggle_dm
        max_btn.callback = self._on_cycle_max
        topic_btn.callback = self._on_add_topic
        welcome_btn.callback = self._on_welcome
        post_btn.callback = self._on_post

        footer = f"-# {status}" if status else "-# Changes save automatically · /ticket topic to manage topics"
        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(
                    f"### {emoji.get('settings')} Ticket Setup\n"
                    f"**Category** {cat} · **Staff** {role}\n"
                    f"**Logs** {logs} · **DM Receipt** {dm_state}\n"
                    f"**Max Open** `{cfg.max_open}` · **Welcome** {welcome}\n"
                    f"**Topics** {topic_str}"
                ),
                discord.ui.ActionRow(cat_select),
                discord.ui.ActionRow(role_select),
                discord.ui.ActionRow(log_select),
                discord.ui.ActionRow(dm_btn, max_btn, topic_btn, welcome_btn),
                discord.ui.ActionRow(post_btn),
                discord.ui.TextDisplay(footer),
                color=ui.ACCENT,
            )
        )

    async def _on_category(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        values = interaction.data.get("values", []) if interaction.data else []
        cat_id = int(values[0]) if values else None
        get_store(self.bot).update_config(interaction.guild_id, category_id=cat_id)
        await self.renew(interaction, guild_id=interaction.guild_id, status="category updated")

    async def _on_role(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        values = interaction.data.get("values", []) if interaction.data else []
        role_id = int(values[0]) if values else None
        get_store(self.bot).update_config(interaction.guild_id, staff_role_id=role_id)
        await self.renew(interaction, guild_id=interaction.guild_id, status="staff role updated")

    async def _on_log(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        values = interaction.data.get("values", []) if interaction.data else []
        log_id = int(values[0]) if values else None
        get_store(self.bot).update_config(interaction.guild_id, log_channel_id=log_id)
        await self.renew(interaction, guild_id=interaction.guild_id, status="log channel updated")

    async def _on_toggle_dm(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        store = get_store(self.bot)
        cfg = store.get_config(interaction.guild_id)
        store.update_config(interaction.guild_id, dm_transcript=not cfg.dm_transcript)
        await self.renew(interaction, guild_id=interaction.guild_id, status="DM receipt toggled")

    async def _on_cycle_max(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        store = get_store(self.bot)
        cfg = store.get_config(interaction.guild_id)
        nxt = (cfg.max_open % 5) + 1
        store.update_config(interaction.guild_id, max_open=nxt)
        await self.renew(interaction, guild_id=interaction.guild_id, status=f"max open set to {nxt}")

    async def _on_add_topic(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        await interaction.response.send_modal(TopicAddModal(self.bot, interaction.guild_id))

    async def _on_welcome(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        await interaction.response.send_modal(WelcomeMsgModal(self.bot, interaction.guild_id))

    async def _on_post(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        if isinstance(interaction.channel, discord.TextChannel):
            view = TicketPanelView(self.bot)
            msg = await interaction.channel.send(view=view)
            view.track(msg)
            await interaction.response.send_message(
                view=ui.ok("Ticket panel posted."),
                ephemeral=True,
            )


class TicketPanelView(ui.PersistentView):
    """Public panel where members click to open a ticket."""

    def build(self) -> None:
        title = self.state.get("title") or "Support Tickets"
        description = (
            self.state.get("description")
            or "Need help or have a question?\nClick the button below to open\na private ticket with staff."
        )

        open_btn = discord.ui.Button(
            label="Open Ticket",
            emoji=emoji.obj("open"),
            style=discord.ButtonStyle.success,
            custom_id="aiko:ticket:open",
        )
        open_btn.callback = self._on_open

        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(f"### {emoji.get('tickets')} {title}\n{description}"),
                discord.ui.ActionRow(open_btn),
                color=ui.ACCENT,
            )
        )

    async def _on_open(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(OpenTicketModal(self.bot, interaction.guild_id))
        msg = interaction.message
        if msg and not self.bot.db.is_view_tracked(msg.id):
            fresh = TicketPanelView(self.bot, **self.state)
            fresh.track(msg)
            try:
                await msg.edit(view=fresh)
            except discord.HTTPException:
                pass


class TicketOpenView(ui.PersistentView):
    """Persistent controls shown inside an open ticket."""

    def build(self) -> None:
        channel_id = self.state.get("channel_id")
        guild_id = self.state.get("guild_id")
        store = get_store(self.bot)
        ticket = store.get_ticket(channel_id)

        title = f"Ticket #{ticket.number:04d}" if ticket else "Ticket"
        topic = ticket.topic if ticket else "Support"
        priority_key = ticket.priority if ticket else "normal"
        prio_label, prio_color = PRIORITY_META.get(priority_key, ("Normal", ui.GREEN))
        owner = f"<@{ticket.owner_id}>" if ticket else "—"
        claimed = f"<@{ticket.claimed_by}>" if (ticket and ticket.claimed_by) else "*unclaimed*"
        reason = ticket.reason if (ticket and ticket.reason) else "*no details provided*"
        opened = f" · <t:{ticket.created_at}:R>" if (ticket and ticket.created_at) else ""

        staff_rid = (
            _staff_role_for_ticket(store, ticket.guild_id, ticket.topic) if ticket else None
        )
        staff_ping = f" · <@&{staff_rid}>" if staff_rid else ""

        guild = (
            self.bot.get_guild(ticket.guild_id if ticket else guild_id)
            if (ticket or guild_id)
            else None
        )
        opener = (guild.get_member(ticket.owner_id) if (guild and ticket) else None) or (
            self.bot.get_user(ticket.owner_id) if ticket else None
        )

        claim_btn = discord.ui.Button(
            label="Unclaim" if (ticket and ticket.claimed_by) else "Claim",
            emoji=emoji.obj("user"),
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:ticket:claim",
        )
        prio_btn = discord.ui.Button(
            label=f"Priority: {prio_label}",
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:ticket:priority",
        )
        close_btn = discord.ui.Button(
            label="Close",
            emoji=emoji.obj("lock"),
            style=discord.ButtonStyle.danger,
            custom_id="aiko:ticket:close",
        )
        claim_btn.callback = self._on_claim
        prio_btn.callback = self._on_priority
        close_btn.callback = self._on_close

        header_text = discord.ui.TextDisplay(
            f"### {emoji.get('tickets')} {title} · `{topic}`\n"
            f"**Owner** {owner}{staff_ping} · **Staff** {claimed}\n"
            f"**Priority** `{prio_label}`{opened}\n"
            f"-# {reason}"
        )
        top: discord.ui.ViewItem = (
            discord.ui.Section(header_text, accessory=discord.ui.Thumbnail(opener.display_avatar.url))
            if opener
            else header_text
        )

        self.add_item(
            discord.ui.Container(
                top,
                discord.ui.ActionRow(claim_btn, prio_btn, close_btn),
                color=prio_color,
            )
        )

    async def _on_claim(self, interaction: discord.Interaction) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return
        store = get_store(self.bot)
        ticket = store.get_ticket(interaction.channel_id)
        if not ticket:
            return await interaction.response.send_message(
                view=ui.err("Ticket record not found."),
                ephemeral=True,
            )
        staff_rid = _staff_role_for_ticket(store, ticket.guild_id, ticket.topic)
        if not is_staff(interaction.user, staff_rid):
            return await interaction.response.send_message(
                view=ui.err("Only staff can claim tickets."),
                ephemeral=True,
            )

        new_claimer = None if ticket.claimed_by == interaction.user.id else interaction.user.id
        store.set_claimed(interaction.channel_id, new_claimer)
        await self.renew(interaction, channel_id=interaction.channel_id, guild_id=interaction.guild_id)

    async def _on_priority(self, interaction: discord.Interaction) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return
        store = get_store(self.bot)
        ticket = store.get_ticket(interaction.channel_id)
        if not ticket:
            return await interaction.response.send_message(
                view=ui.err("Ticket record not found."),
                ephemeral=True,
            )
        staff_rid = _staff_role_for_ticket(store, ticket.guild_id, ticket.topic)
        if not is_staff(interaction.user, staff_rid):
            return await interaction.response.send_message(
                view=ui.err("Only staff can change ticket priority."),
                ephemeral=True,
            )

        store.set_priority(interaction.channel_id, _next_priority(ticket.priority))
        await self.renew(interaction, channel_id=interaction.channel_id, guild_id=interaction.guild_id)

    async def _on_close(self, interaction: discord.Interaction) -> None:
        if not isinstance(interaction.channel, discord.TextChannel) or not isinstance(
            interaction.user, discord.Member
        ):
            return
        store = get_store(self.bot)
        ticket = store.get_ticket(interaction.channel_id)
        if not ticket:
            return await interaction.response.send_message(
                view=ui.err("Ticket record not found."),
                ephemeral=True,
            )
        staff_rid = _staff_role_for_ticket(store, ticket.guild_id, ticket.topic)
        if interaction.user.id != ticket.owner_id and not is_staff(interaction.user, staff_rid):
            return await interaction.response.send_message(
                view=ui.err("Only the ticket owner or staff can close this ticket."),
                ephemeral=True,
            )

        await interaction.response.send_modal(CloseTicketModal(self.bot, interaction.message))


class TicketClosedView(ui.PersistentView):
    """Persistent controls shown once a ticket is closed."""

    def build(self) -> None:
        channel_id = self.state.get("channel_id")
        guild_id = self.state.get("guild_id")
        ticket = get_store(self.bot).get_ticket(channel_id)

        title = f"Ticket #{ticket.number:04d}" if ticket else "Ticket"
        owner = f"<@{ticket.owner_id}>" if ticket else "—"
        closer = f"<@{ticket.closed_by}>" if (ticket and ticket.closed_by) else "—"
        reason_line = f"\n-# Reason: {ticket.close_reason}" if (ticket and ticket.close_reason) else ""
        closed_at = f" · <t:{ticket.closed_at}:R>" if (ticket and ticket.closed_at) else ""

        guild = (
            self.bot.get_guild(ticket.guild_id if ticket else guild_id)
            if (ticket or guild_id)
            else None
        )
        opener = (guild.get_member(ticket.owner_id) if (guild and ticket) else None) or (
            self.bot.get_user(ticket.owner_id) if ticket else None
        )

        reopen_btn = discord.ui.Button(
            label="Reopen",
            emoji=emoji.obj("reopen"),
            style=discord.ButtonStyle.success,
            custom_id="aiko:ticket:reopen",
        )
        transcript_btn = discord.ui.Button(
            label="Transcript",
            emoji=emoji.obj("transcript"),
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:ticket:transcript",
        )
        delete_btn = discord.ui.Button(
            label="Delete",
            emoji=emoji.obj("delete"),
            style=discord.ButtonStyle.danger,
            custom_id="aiko:ticket:delete",
        )
        reopen_btn.callback = self._on_reopen
        transcript_btn.callback = self._on_transcript
        delete_btn.callback = self._on_delete

        header_text = discord.ui.TextDisplay(
            f"### {emoji.get('lock')} {title}\n"
            f"Closed by {closer}{closed_at} · **Owner** {owner}{reason_line}"
        )
        top: discord.ui.ViewItem = (
            discord.ui.Section(header_text, accessory=discord.ui.Thumbnail(opener.display_avatar.url))
            if opener
            else header_text
        )

        self.add_item(
            discord.ui.Container(
                top,
                discord.ui.ActionRow(reopen_btn, transcript_btn, delete_btn),
                color=ui.YELLOW,
            )
        )

    async def _guard_staff(self, interaction: discord.Interaction) -> bool:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return False
        store = get_store(self.bot)
        ticket = store.get_ticket(interaction.channel_id)
        staff_rid = _staff_role_for_ticket(
            store,
            interaction.guild_id,
            ticket.topic if ticket else None,
        )
        if is_staff(interaction.user, staff_rid):
            return True
        await interaction.response.send_message(
            view=ui.err("Only staff can do this."),
            ephemeral=True,
        )
        return False

    async def _on_reopen(self, interaction: discord.Interaction) -> None:
        if not await self._guard_staff(interaction):
            return
        if not isinstance(interaction.channel, discord.TextChannel):
            return

        store = get_store(self.bot)
        ticket = store.get_ticket(interaction.channel_id)
        if not ticket:
            return

        owner = interaction.guild.get_member(ticket.owner_id)
        if owner:
            await interaction.channel.set_permissions(
                owner,
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                attach_files=True,
                embed_links=True,
            )

        store.set_status(interaction.channel_id, "open", closed_by=None, close_reason="")
        open_view = TicketOpenView(
            self.bot,
            channel_id=interaction.channel_id,
            guild_id=interaction.guild_id,
        )
        open_view.track(interaction.message)
        await interaction.response.edit_message(view=open_view)

    async def _on_transcript(self, interaction: discord.Interaction) -> None:
        if not isinstance(interaction.channel, discord.TextChannel):
            return
        ticket = get_store(self.bot).get_ticket(interaction.channel_id)
        if not ticket:
            return

        await interaction.response.defer(ephemeral=True)
        file = await build_transcript(interaction.channel, ticket)
        await interaction.followup.send(
            view=_transcript_view(ticket, file.filename),
            file=file,
            ephemeral=True,
        )

    async def _on_delete(self, interaction: discord.Interaction) -> None:
        if not await self._guard_staff(interaction):
            return
        if not isinstance(interaction.channel, discord.TextChannel):
            return

        store = get_store(self.bot)
        ticket = store.get_ticket(interaction.channel_id)
        cfg = store.get_config(interaction.guild_id)

        await interaction.response.send_message(view=ui.warn("Deleting ticket..."))

        if ticket and cfg.log_channel_id:
            log_ch = interaction.guild.get_channel(cfg.log_channel_id)
            if isinstance(log_ch, discord.TextChannel):
                file = await build_transcript(interaction.channel, ticket)
                await log_ch.send(
                    view=_transcript_view(ticket, file.filename),
                    file=file,
                )

        store.delete_ticket(interaction.channel_id)
        self.bot.db.untrack_channel(interaction.channel_id)
        await interaction.channel.delete(reason=f"Ticket deleted by {interaction.user}")


class TicketListView(ui.PersistentView):
    """Paginated staff dashboard of active and closed tickets."""

    def build(self) -> None:
        guild_id = self.state.get("guild_id")
        flt = self.state.get("status_filter") or "open"
        store = get_store(self.bot)
        records = store.list_tickets(guild_id, status=None if flt == "all" else flt)

        total_pages = max(1, math.ceil(len(records) / TICKETS_PER_PAGE))
        idx = max(0, min(int(self.state.get("page_index") or 0), total_pages - 1))
        chunk = records[idx * TICKETS_PER_PAGE : (idx + 1) * TICKETS_PER_PAGE]

        lines: list[str] = []
        for t in chunk:
            prio = t.priority.upper() if t.priority != "normal" else ""
            prio_tag = f" `{prio}`" if prio else ""
            state_badge = emoji.get("on") if t.status == "open" else emoji.get("lock")
            staff = f" · <@{t.claimed_by}>" if t.claimed_by else ""
            lines.append(
                f"{state_badge} **#{t.number:04d}** <#{t.channel_id}> · `{t.topic}`{prio_tag}\n"
                f"-# Owner <@{t.owner_id}>{staff}"
            )

        body = "\n".join(lines) if lines else f"*No {flt} tickets.*"

        prev_btn = discord.ui.Button(
            label="◀",
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:ticket:list:prev",
            disabled=(idx <= 0),
        )
        page_btn = discord.ui.Button(
            label=f"{idx + 1} / {total_pages}",
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:ticket:list:indicator",
            disabled=True,
        )
        next_btn = discord.ui.Button(
            label="▶",
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:ticket:list:next",
            disabled=(idx >= total_pages - 1),
        )
        filter_btn = discord.ui.Button(
            label=f"Filter: {flt.title()}",
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:ticket:list:filter",
        )
        prev_btn.callback = self._on_prev
        next_btn.callback = self._on_next
        filter_btn.callback = self._on_filter

        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(
                    f"### {emoji.get('tickets')} Tickets · {flt.title()} ({len(records)})"
                ),
                discord.ui.Separator(),
                discord.ui.TextDisplay(body),
                discord.ui.ActionRow(prev_btn, page_btn, next_btn, filter_btn),
                color=ui.ACCENT,
            )
        )

    def _current_page(self, interaction: discord.Interaction) -> int:
        if "page_index" in self.state:
            return int(self.state["page_index"] or 0)
        if interaction.message:
            stack = list(interaction.message.components or [])
            while stack:
                comp = stack.pop()
                if getattr(comp, "custom_id", None) == "aiko:ticket:list:indicator":
                    label = getattr(comp, "label", "") or ""
                    if "/" in label:
                        left = label.split("/", 1)[0].strip()
                        if left.isdigit():
                            return max(0, int(left) - 1)
                for child in getattr(comp, "children", None) or getattr(comp, "items", None) or ():
                    stack.append(child)
        return 0

    def _current_filter(self, interaction: discord.Interaction) -> str:
        if "status_filter" in self.state:
            return str(self.state["status_filter"] or "open")
        if interaction.message:
            stack = list(interaction.message.components or [])
            while stack:
                comp = stack.pop()
                if getattr(comp, "custom_id", None) == "aiko:ticket:list:filter":
                    label = (getattr(comp, "label", "") or "").lower()
                    for opt in ("open", "closed", "all"):
                        if opt in label:
                            return opt
                for child in getattr(comp, "children", None) or getattr(comp, "items", None) or ():
                    stack.append(child)
        return "open"

    async def _guard_staff(self, interaction: discord.Interaction) -> bool:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return False
        cfg = get_store(self.bot).get_config(interaction.guild_id)
        if is_staff(interaction.user, cfg.staff_role_id):
            return True
        await interaction.response.send_message(view=ui.err("Staff only."), ephemeral=True)
        return False

    async def _on_prev(self, interaction: discord.Interaction) -> None:
        if not await self._guard_staff(interaction):
            return
        await self.renew(
            interaction,
            guild_id=interaction.guild_id,
            page_index=max(0, self._current_page(interaction) - 1),
            status_filter=self._current_filter(interaction),
        )

    async def _on_next(self, interaction: discord.Interaction) -> None:
        if not await self._guard_staff(interaction):
            return
        await self.renew(
            interaction,
            guild_id=interaction.guild_id,
            page_index=self._current_page(interaction) + 1,
            status_filter=self._current_filter(interaction),
        )

    async def _on_filter(self, interaction: discord.Interaction) -> None:
        if not await self._guard_staff(interaction):
            return
        order = ("open", "closed", "all")
        cur = self._current_filter(interaction)
        nxt = order[(order.index(cur) + 1) % len(order)] if cur in order else "open"
        await self.renew(
            interaction,
            guild_id=interaction.guild_id,
            page_index=0,
            status_filter=nxt,
        )
