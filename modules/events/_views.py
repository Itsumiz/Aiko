from datetime import UTC, datetime

import discord

from core import emoji, ui
from modules.events._store import EventRecord, get_event_store
from modules.utility._cards import parse_timestamp_input

_PREVIEW_LIMIT = 12


def _fmt_users(uids: list[int]) -> str:
    if not uids:
        return "*none yet*"
    shown = [f"<@{u}>" for u in uids[:_PREVIEW_LIMIT]]
    extra = len(uids) - len(shown)
    text = ", ".join(shown)
    if extra > 0:
        text += f" *+{extra} more*"
    return text


class EventCreateModal(discord.ui.DesignerModal):
    def __init__(self, bot, *, guild_id: int, channel_id: int):
        self.bot = bot
        self.guild_id = guild_id
        self.channel_id = channel_id

        self.event_title = discord.ui.InputText(
            placeholder="e.g. Community Movie Night",
            max_length=120,
        )
        self.when_input = discord.ui.InputText(
            placeholder="e.g. in 2h, tomorrow 8pm, 2026-12-31 20:00",
            max_length=80,
        )
        self.details = discord.ui.InputText(
            style=discord.InputTextStyle.paragraph,
            placeholder="What's happening, rules, links, or notes...",
            max_length=1000,
            required=False,
        )
        self.location = discord.ui.InputText(
            placeholder="e.g. #stage-voice or VRChat",
            max_length=100,
            required=False,
        )
        self.capacity = discord.ui.InputText(
            placeholder="0 for unlimited, or max seats (e.g. 16)",
            max_length=4,
            value="0",
            required=False,
        )

        super().__init__(
            discord.ui.Label("Event Title", self.event_title),
            discord.ui.Label("Start Time", self.when_input, description="Relative (in 2h) or UTC date/time"),
            discord.ui.Label("Description", self.details),
            discord.ui.Label("Location / Channel", self.location),
            discord.ui.Label("Seat Capacity", self.capacity, description="0 = unlimited; overflow joins waitlist"),
            title="Create Event",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        try:
            starts_at = parse_timestamp_input(self.when_input.value)
        except ValueError as err:
            return await interaction.response.send_message(view=ui.err(str(err)), ephemeral=True)

        now = int(datetime.now(UTC).timestamp())
        if starts_at < now - 60:
            return await interaction.response.send_message(
                view=ui.err("Event start time must be in the future."),
                ephemeral=True,
            )

        raw_cap = (self.capacity.value or "0").strip()
        if not raw_cap.isdigit():
            return await interaction.response.send_message(
                view=ui.err("Capacity must be a whole number (0 for unlimited)."),
                ephemeral=True,
            )

        channel = interaction.guild.get_channel(self.channel_id) if interaction.guild else None
        if not isinstance(channel, (discord.TextChannel, discord.Thread)):
            return await interaction.response.send_message(
                view=ui.err("Target channel is no longer available."),
                ephemeral=True,
            )

        await interaction.response.defer(ephemeral=True)
        placeholder = await channel.send(view=ui.notice("Creating event card..."))
        get_event_store(self.bot).create(
            message_id=placeholder.id,
            guild_id=self.guild_id,
            channel_id=channel.id,
            host_id=interaction.user.id,
            title=self.event_title.value or "Untitled Event",
            description=self.details.value or "",
            location=self.location.value or "",
            starts_at=starts_at,
            capacity=int(raw_cap),
        )
        view = EventCardView(self.bot, message_id=placeholder.id, guild_id=self.guild_id)
        await placeholder.edit(view=view)
        view.track(placeholder)

        jump = discord.ui.Button(label="Jump to Event", style=discord.ButtonStyle.link, url=placeholder.jump_url)
        await interaction.followup.send(
            view=ui.card(
                f"{emoji.get('ok')} Event Published",
                f"Posted **{self.event_title.value}** in {channel.mention}.",
                color=ui.GREEN,
                actions=[jump],
            ),
            ephemeral=True,
        )


class EventCardView(ui.PersistentView):
    """Multi-container persistent Components V2 RSVP card with live roster & waitlist."""

    def build(self) -> None:
        message_id = self.state.get("message_id")
        rec = get_event_store(self.bot).get(message_id)

        if rec is None:
            going_n = maybe_n = decl_n = 0
            title = "Community Event"
            desc = ""
            loc = ""
            starts = "—"
            host_line = "—"
            cap_str = ""
            cancelled = False
            banner_url = None
            rsvps = {"going": [], "maybe": [], "declined": [], "waitlist": []}
            host_avatar = None
        else:
            rsvps = rec.rsvps
            going_n = len(rsvps["going"])
            maybe_n = len(rsvps["maybe"])
            decl_n = len(rsvps["declined"])
            title = rec.title
            desc = rec.description
            loc = rec.location
            starts = f"<t:{rec.starts_at}:F> (<t:{rec.starts_at}:R>)"
            host_line = f"<@{rec.host_id}>"
            cap_str = f" / `{rec.capacity}`" if rec.capacity > 0 else ""
            cancelled = rec.cancelled
            banner_url = rec.banner_url
            guild = self.bot.get_guild(rec.guild_id)
            host_obj = guild.get_member(rec.host_id) if guild else self.bot.get_user(rec.host_id)
            host_avatar = host_obj.display_avatar.url if host_obj else None

        color = ui.RED if cancelled else ui.ACCENT
        badge = " · CANCELLED" if cancelled else ""
        meta_lines = [f"**Starts** {starts}"]
        if loc:
            meta_lines.append(f"**Location** {loc}")
        meta_lines.append(f"**Host** {host_line} · **Seats** `{going_n}`{cap_str}")

        header_text = discord.ui.TextDisplay(
            f"### {emoji.get('clock')} {title}{badge}\n" + "\n".join(meta_lines)
        )
        header: discord.ui.ViewItem = (
            discord.ui.Section(header_text, accessory=discord.ui.Thumbnail(host_avatar))
            if host_avatar
            else header_text
        )

        top_items: list[discord.ui.ViewItem] = [header]
        if desc:
            top_items.append(discord.ui.Separator())
            top_items.append(discord.ui.TextDisplay(desc[:1400]))
        if banner_url:
            top_items.append(discord.ui.MediaGallery(discord.MediaGalleryItem(banner_url)))

        self.add_item(discord.ui.Container(*top_items, color=color))

        roster_lines = [
            f"**{emoji.get('ok')} Going ({going_n}{cap_str})**\n{_fmt_users(rsvps['going'])}",
            f"**{emoji.get('warn')} Maybe ({maybe_n})**\n{_fmt_users(rsvps['maybe'])}",
            f"**{emoji.get('err')} Declined ({decl_n})**\n{_fmt_users(rsvps['declined'])}",
        ]
        if rsvps["waitlist"]:
            roster_lines.append(f"**Waitlist ({len(rsvps['waitlist'])})**\n{_fmt_users(rsvps['waitlist'])}")

        going_btn = discord.ui.Button(
            label=f"Going ({going_n})",
            emoji=emoji.obj("ok"),
            style=discord.ButtonStyle.success,
            custom_id="aiko:events:going",
            disabled=cancelled,
        )
        going_btn.callback = self._on_going

        maybe_btn = discord.ui.Button(
            label=f"Maybe ({maybe_n})",
            emoji=emoji.obj("clock"),
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:events:maybe",
            disabled=cancelled,
        )
        maybe_btn.callback = self._on_maybe

        decl_btn = discord.ui.Button(
            label=f"Decline ({decl_n})",
            emoji=emoji.obj("close"),
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:events:declined",
            disabled=cancelled,
        )
        decl_btn.callback = self._on_declined

        cancel_btn = discord.ui.Button(
            label="Reopen" if cancelled else "Cancel",
            emoji=emoji.obj("warn"),
            style=discord.ButtonStyle.danger if not cancelled else discord.ButtonStyle.secondary,
            custom_id="aiko:events:toggle_cancel",
        )
        cancel_btn.callback = self._on_toggle_cancel

        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay("\n\n".join(roster_lines)),
                discord.ui.Separator(),
                discord.ui.ActionRow(going_btn, maybe_btn, decl_btn, cancel_btn),
                discord.ui.TextDisplay(f"-# Event ID {message_id or '—'} · Click a button again to clear your RSVP"),
                color=color,
            )
        )

    def _msg_id(self, interaction: discord.Interaction) -> int | None:
        return self.state.get("message_id") or (interaction.message.id if interaction.message else None)

    async def _handle_rsvp(self, interaction: discord.Interaction, status: str) -> None:
        mid = self._msg_id(interaction)
        store = get_event_store(self.bot)
        rec = store.get(mid)
        if not rec:
            return await interaction.response.send_message(view=ui.err("Event not found."), ephemeral=True)
        if rec.cancelled:
            return await interaction.response.send_message(view=ui.warn("This event was cancelled."), ephemeral=True)

        result, promoted = store.set_rsvp(mid, interaction.user.id, status)
        fresh = EventCardView(self.bot, message_id=mid, guild_id=interaction.guild_id)
        await interaction.response.edit_message(view=fresh)

        notes = {
            "going": "Marked you as **Going**!",
            "maybe": "Marked you as **Maybe**.",
            "declined": "Marked you as **Declined**.",
            "waitlist": "Event is full — added you to the **Waitlist**.",
            "removed": "Cleared your RSVP.",
        }
        await interaction.followup.send(view=ui.ok(notes.get(result, "RSVP updated.")), ephemeral=True)

        if promoted and interaction.guild:
            member = interaction.guild.get_member(promoted)
            if member:
                try:
                    await member.send(
                        view=ui.card(
                            f"{emoji.get('ok')} Waitlist Promoted",
                            f"A seat opened up for **{rec.title}** in **{interaction.guild.name}** — you're now **Going**!",
                            color=ui.GREEN,
                        )
                    )
                except discord.HTTPException:
                    pass

    async def _on_going(self, interaction: discord.Interaction) -> None:
        await self._handle_rsvp(interaction, "going")

    async def _on_maybe(self, interaction: discord.Interaction) -> None:
        await self._handle_rsvp(interaction, "maybe")

    async def _on_declined(self, interaction: discord.Interaction) -> None:
        await self._handle_rsvp(interaction, "declined")

    async def _on_toggle_cancel(self, interaction: discord.Interaction) -> None:
        mid = self._msg_id(interaction)
        store = get_event_store(self.bot)
        rec = store.get(mid)
        if not rec:
            return await interaction.response.send_message(view=ui.err("Event not found."), ephemeral=True)
        is_allowed = interaction.user.id == rec.host_id or (
            isinstance(interaction.user, discord.Member)
            and interaction.user.guild_permissions.manage_events
        )
        if not is_allowed:
            return await interaction.response.send_message(
                view=ui.err("Only the host or staff with Manage Events can toggle cancellation."),
                ephemeral=True,
            )
        store.set_cancelled(mid, not rec.cancelled)
        await self.renew(interaction, message_id=mid, guild_id=interaction.guild_id)


def build_events_list_view(guild: discord.Guild, events: list[EventRecord]) -> discord.ui.DesignerView:
    items: list[discord.ui.ViewItem] = [
        discord.ui.TextDisplay(f"### {emoji.get('clock')} Upcoming Events ({len(events)})")
    ]
    if not events:
        items.append(discord.ui.TextDisplay("*No upcoming events scheduled. Create one with `/event create`.*"))
    else:
        items.append(discord.ui.Separator())
        for ev in events[:6]:
            cap = f"/{ev.capacity}" if ev.capacity else ""
            jump_url = f"https://discord.com/channels/{guild.id}/{ev.channel_id}/{ev.message_id}"
            items.append(
                discord.ui.Section(
                    discord.ui.TextDisplay(
                        f"**{ev.title}**\n"
                        f"<t:{ev.starts_at}:f> (<t:{ev.starts_at}:R>) · `{len(ev.rsvps['going'])}{cap}` going"
                    ),
                    accessory=discord.ui.Button(label="Jump", style=discord.ButtonStyle.link, url=jump_url),
                )
            )
    return discord.ui.DesignerView(discord.ui.Container(*items, color=ui.ACCENT))
