import io

import discord

from core import emoji, ui
from modules.tickets._store import TicketRecord, TicketStore, build_transcript

_IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".webp")
_MAX_UPLOAD_BYTES = 8 * 1024 * 1024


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

    existing = store.get_open_ticket_for_user(guild.id, member.id)
    if existing:
        existing_ch = guild.get_channel(existing.channel_id)
        if isinstance(existing_ch, discord.TextChannel):
            raise ValueError(f"You already have an open ticket: {existing_ch.mention}")
        store.delete_ticket(existing.channel_id)

    category = guild.get_channel(cfg.category_id) if cfg.category_id else None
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

    staff_role = guild.get_role(cfg.staff_role_id) if cfg.staff_role_id else None
    if staff_role:
        overwrites[staff_role] = discord.PermissionOverwrite(
            view_channel=True,
            send_messages=True,
            manage_messages=True,
            read_message_history=True,
            attach_files=True,
        )

    number = store.next_number(guild.id)
    prefix_slug = topic.lower() if topic else "ticket"
    channel = await guild.create_text_channel(
        name=f"{prefix_slug}-{number:04d}",
        category=category,
        overwrites=overwrites,
        topic=f"Ticket #{number:04d} · {member} ({member.id})",
        reason=f"Ticket opened by {member}",
    )

    full_reason = f"[{topic}] {reason}".strip() if (topic and reason) else (topic or reason)
    record = store.create_ticket(
        channel_id=channel.id,
        guild_id=guild.id,
        owner_id=member.id,
        number=number,
        reason=full_reason,
    )

    view = TicketOpenView(bot, channel_id=channel.id, guild_id=guild.id)
    msg = await channel.send(view=view)
    view.track(msg)

    # If the user uploaded screenshots/files inside the Open Ticket modal, render them in a CV2 MediaGallery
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

    updated = store.set_status(channel.id, "closed", closed_by=closed_by.id)
    assert updated is not None
    return updated


def _transcript_view(ticket: TicketRecord, filename: str) -> discord.ui.DesignerView:
    """CV2 container with the downloadable transcript file embedded inline."""
    return discord.ui.DesignerView(
        discord.ui.Container(
            discord.ui.TextDisplay(
                f"### {emoji.get('transcript')} Transcript · Ticket #{ticket.number:04d}\n"
                f"**Owner** <@{ticket.owner_id}> · **Reason** {ticket.reason or '*none*'}"
            ),
            discord.ui.File(f"attachment://{filename}"),
            color=ui.ACCENT,
        )
    )


class OpenTicketModal(discord.ui.DesignerModal):
    def __init__(self, bot):
        super().__init__(title="Open a Ticket")
        self.bot = bot

        self.topic_radio = discord.ui.RadioGroup(
            options=[
                discord.RadioGroupOption(label="Support", value="Support", description="General help or questions", default=True),
                discord.RadioGroupOption(label="Report", value="Report", description="Report a member or issue"),
                discord.RadioGroupOption(label="Appeal", value="Appeal", description="Appeal a warning or punishment"),
                discord.RadioGroupOption(label="Other", value="Other", description="Anything else"),
            ],
            required=True,
        )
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


class TicketSetupView(ui.PersistentView):
    """Interactive 3-click server setup panel for tickets."""

    def build(self) -> None:
        guild_id = self.state.get("guild_id")
        cfg = get_store(self.bot).get_config(guild_id)

        cat = f"<#{cfg.category_id}>" if cfg.category_id else "*auto (`Tickets`)*"
        role = f"<@&{cfg.staff_role_id}>" if cfg.staff_role_id else "*admins only*"
        logs = f"<#{cfg.log_channel_id}>" if cfg.log_channel_id else "*off*"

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
        post_btn = discord.ui.Button(
            label="Post Panel Here",
            emoji=emoji.obj("send"),
            style=discord.ButtonStyle.success,
            custom_id="aiko:ticket:setup:post",
        )
        cat_select.callback = self._on_category
        role_select.callback = self._on_role
        log_select.callback = self._on_log
        post_btn.callback = self._on_post

        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(
                    f"### {emoji.get('settings')} Ticket Setup\n"
                    f"**Category** {cat} · **Staff** {role}\n"
                    f"**Logs** {logs}"
                ),
                discord.ui.ActionRow(cat_select),
                discord.ui.ActionRow(role_select),
                discord.ui.ActionRow(log_select),
                discord.ui.ActionRow(post_btn),
                discord.ui.TextDisplay("-# Changes save automatically"),
                color=ui.ACCENT,
            )
        )

    async def _on_category(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        values = interaction.data.get("values", []) if interaction.data else []
        cat_id = int(values[0]) if values else None
        get_store(self.bot).update_config(interaction.guild_id, category_id=cat_id)
        await self.renew(interaction, guild_id=interaction.guild_id)

    async def _on_role(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        values = interaction.data.get("values", []) if interaction.data else []
        role_id = int(values[0]) if values else None
        get_store(self.bot).update_config(interaction.guild_id, staff_role_id=role_id)
        await self.renew(interaction, guild_id=interaction.guild_id)

    async def _on_log(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        values = interaction.data.get("values", []) if interaction.data else []
        log_id = int(values[0]) if values else None
        get_store(self.bot).update_config(interaction.guild_id, log_channel_id=log_id)
        await self.renew(interaction, guild_id=interaction.guild_id)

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
        await interaction.response.send_modal(OpenTicketModal(self.bot))
        msg = interaction.message
        if msg and not self.bot.db.is_view_tracked(msg.id):
            fresh = TicketPanelView(self.bot)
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
        owner = f"<@{ticket.owner_id}>" if ticket else "—"
        claimed = f"<@{ticket.claimed_by}>" if (ticket and ticket.claimed_by) else "*unclaimed*"
        reason = ticket.reason if (ticket and ticket.reason) else "*none*"

        cfg = store.get_config(ticket.guild_id) if ticket else None
        staff_ping = f" · <@&{cfg.staff_role_id}>" if (cfg and cfg.staff_role_id) else ""

        guild = self.bot.get_guild(ticket.guild_id if ticket else guild_id) if (ticket or guild_id) else None
        opener = (guild.get_member(ticket.owner_id) if (guild and ticket) else None) or (
            self.bot.get_user(ticket.owner_id) if ticket else None
        )

        claim_label = "Unclaim" if (ticket and ticket.claimed_by) else "Claim"
        claim_btn = discord.ui.Button(
            label=claim_label,
            emoji=emoji.obj("user"),
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:ticket:claim",
        )
        close_btn = discord.ui.Button(
            label="Close",
            emoji=emoji.obj("lock"),
            style=discord.ButtonStyle.danger,
            custom_id="aiko:ticket:close",
        )
        claim_btn.callback = self._on_claim
        close_btn.callback = self._on_close

        header_text = discord.ui.TextDisplay(
            f"### {emoji.get('tickets')} {title}\n"
            f"Open · **Owner** {owner}{staff_ping} · **Staff** {claimed}\n"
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
                discord.ui.ActionRow(claim_btn, close_btn),
                color=ui.GREEN,
            )
        )

    async def _on_claim(self, interaction: discord.Interaction) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return
        store = get_store(self.bot)
        cfg = store.get_config(interaction.guild_id)
        if not is_staff(interaction.user, cfg.staff_role_id):
            return await interaction.response.send_message(
                view=ui.err("Only staff can claim tickets."),
                ephemeral=True,
            )

        ticket = store.get_ticket(interaction.channel_id)
        if not ticket:
            return await interaction.response.send_message(
                view=ui.err("Ticket record not found."),
                ephemeral=True,
            )

        new_claimer = None if ticket.claimed_by == interaction.user.id else interaction.user.id
        store.set_claimed(interaction.channel_id, new_claimer)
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

        cfg = store.get_config(ticket.guild_id)
        if interaction.user.id != ticket.owner_id and not is_staff(
            interaction.user, cfg.staff_role_id
        ):
            return await interaction.response.send_message(
                view=ui.err("Only the ticket owner or staff can close this ticket."),
                ephemeral=True,
            )

        await lock_ticket_channel(self.bot, interaction.channel, interaction.user)
        closed_view = TicketClosedView(
            self.bot,
            channel_id=interaction.channel_id,
            guild_id=interaction.guild_id,
        )
        closed_view.track(interaction.message)
        await interaction.response.edit_message(view=closed_view)


class TicketClosedView(ui.PersistentView):
    """Persistent controls shown once a ticket is closed."""

    def build(self) -> None:
        channel_id = self.state.get("channel_id")
        guild_id = self.state.get("guild_id")
        ticket = get_store(self.bot).get_ticket(channel_id)

        title = f"Ticket #{ticket.number:04d}" if ticket else "Ticket"
        owner = f"<@{ticket.owner_id}>" if ticket else "—"
        closer = f"<@{ticket.closed_by}>" if (ticket and ticket.closed_by) else "—"

        guild = self.bot.get_guild(ticket.guild_id if ticket else guild_id) if (ticket or guild_id) else None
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
            f"Closed by {closer} · **Owner** {owner}"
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
        cfg = get_store(self.bot).get_config(interaction.guild_id)
        if is_staff(interaction.user, cfg.staff_role_id):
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

        store.set_status(interaction.channel_id, "open", closed_by=None)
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
