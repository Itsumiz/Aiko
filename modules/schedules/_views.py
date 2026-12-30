from datetime import UTC, datetime

import discord

from core import emoji, ui
from core.time import format_duration, parse_duration
from modules.schedules._store import ScheduleRecord, get_schedule_store
from modules.utility._cards import parse_timestamp_input

_CADENCE_OPTIONS = [
    ("One-time only", "once", 0),
    ("Every 6 hours", "6h", 6 * 3600),
    ("Daily (24h)", "daily", 86400),
    ("Weekly (7d)", "weekly", 7 * 86400),
    ("Custom interval below", "custom", -1),
]


def build_scheduled_post_view(rec: ScheduleRecord) -> discord.ui.DesignerView:
    cadence = f"Repeats every {format_duration(rec.interval_sec)}" if rec.interval_sec else "Scheduled announcement"
    return discord.ui.DesignerView(
        discord.ui.Container(
            discord.ui.TextDisplay(f"# {rec.title}\n-# {cadence}"),
            discord.ui.Separator(divider=True, spacing=discord.SeparatorSpacingSize.large),
            discord.ui.TextDisplay(rec.content[:2200]),
            color=None,
        )
    )


class ScheduleCreateModal(discord.ui.DesignerModal):
    def __init__(self, bot, *, guild_id: int, channel_id: int, parent: "ScheduleDashboardView | None" = None):
        self.bot = bot
        self.guild_id = guild_id
        self.channel_id = channel_id
        self.parent = parent

        self.title_in = discord.ui.InputText(placeholder="e.g. Weekly Event Reminder", max_length=120)
        self.body_in = discord.ui.InputText(
            style=discord.InputTextStyle.paragraph,
            placeholder="Message body (Markdown supported)",
            max_length=1800,
        )
        self.first_in = discord.ui.InputText(
            placeholder="e.g. in 10m, tomorrow 9am, 2026-12-31 18:00",
            max_length=60,
        )
        self.cadence_in = discord.ui.RadioGroup(
            options=[
                discord.RadioGroupOption(label=lbl, value=val, default=(val == "daily"))
                for lbl, val, _ in _CADENCE_OPTIONS
            ]
        )
        self.custom_int = discord.ui.InputText(
            placeholder="Only if Custom selected (e.g. 2h, 3d12h)",
            max_length=30,
            required=False,
        )

        super().__init__(
            discord.ui.Label("Card Title", self.title_in),
            discord.ui.Label("Announcement Body", self.body_in),
            discord.ui.Label("First Send Time", self.first_in),
            discord.ui.Label("Recurrence", self.cadence_in),
            discord.ui.Label("Custom Interval", self.custom_int),
            title="Create Scheduled Post",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        try:
            next_run = parse_timestamp_input(self.first_in.value)
        except ValueError as err:
            return await interaction.response.send_message(view=ui.err(str(err)), ephemeral=True)

        now = int(datetime.now(UTC).timestamp())
        if next_run < now - 30:
            return await interaction.response.send_message(
                view=ui.err("First send time must be in the future."),
                ephemeral=True,
            )

        pick = self.cadence_in.value or "once"
        interval_sec = next((s for _, v, s in _CADENCE_OPTIONS if v == pick), 0)
        if interval_sec < 0:
            try:
                delta = parse_duration(self.custom_int.value or "", min_seconds=300, max_seconds=30 * 86400)
                interval_sec = int(delta.total_seconds())
            except ValueError as err:
                return await interaction.response.send_message(view=ui.err(str(err)), ephemeral=True)

        rec = get_schedule_store(self.bot).create(
            guild_id=self.guild_id,
            channel_id=self.channel_id,
            author_id=interaction.user.id,
            title=self.title_in.value or "Scheduled Announcement",
            content=self.body_in.value or "",
            color=ui.ACCENT,
            interval_sec=interval_sec,
            next_run=next_run,
        )
        if self.parent is not None:
            await self.parent.renew(interaction, guild_id=self.guild_id, sched_id=rec.sched_id)
        else:
            await interaction.response.send_message(
                view=ui.ok(f"Scheduled **#{rec.sched_id} {rec.title}** in <#{rec.channel_id}> for <t:{rec.next_run}:R>."),
                ephemeral=True,
            )


class ScheduleDashboardView(ui.PersistentView):
    """Persistent CV2 dashboard for managing scheduled/recurring posts."""

    def build(self) -> None:
        guild_id = self.state.get("guild_id")
        store = get_schedule_store(self.bot)
        items = store.list_guild(guild_id)
        sel_id = self.state.get("sched_id")
        active = next((r for r in items if r.sched_id == sel_id), items[0] if items else None)

        new_btn = discord.ui.Button(
            label="New Schedule",
            emoji=emoji.obj("add"),
            style=discord.ButtonStyle.success,
            custom_id="aiko:sched:new",
        )
        new_btn.callback = self._on_new

        body_items: list[discord.ui.ViewItem] = [
            discord.ui.Section(
                discord.ui.TextDisplay(
                    f"### {emoji.get('clock')} Scheduled Announcements ({len(items)})\n"
                    "Automate one-off or recurring Components V2 posts."
                ),
                accessory=new_btn,
            )
        ]

        if items:
            sel = discord.ui.Select(
                placeholder="Select a schedule...",
                options=[
                    discord.SelectOption(
                        label=f"#{r.sched_id} {r.title}"[:100],
                        value=str(r.sched_id),
                        description=f"{'Active' if r.enabled else 'Paused'} · {'One-shot' if not r.interval_sec else format_duration(r.interval_sec)}",
                        default=bool(active and r.sched_id == active.sched_id),
                    )
                    for r in items[:25]
                ],
                custom_id="aiko:sched:pick",
            )
            sel.callback = self._on_pick
            body_items.append(discord.ui.ActionRow(sel))

        if active:
            cad = format_duration(active.interval_sec) if active.interval_sec else "One-time"
            state_txt = "Active" if active.enabled else "Paused"
            body_items.extend(
                [
                    discord.ui.Separator(),
                    discord.ui.TextDisplay(
                        f"**#{active.sched_id} {active.title}** (`{state_txt}`)\n"
                        f"**Channel** <#{active.channel_id}> · **Cadence** `{cad}` · **Sent** `{active.runs}x`\n"
                        f"**Next Run** <t:{active.next_run}:f> (<t:{active.next_run}:R>)\n"
                        f"> {active.content[:260]}"
                    ),
                ]
            )

            tog_btn = discord.ui.Button(
                label="Pause" if active.enabled else "Resume",
                emoji=emoji.obj("off" if active.enabled else "on"),
                style=discord.ButtonStyle.secondary,
                custom_id="aiko:sched:toggle",
            )
            tog_btn.callback = self._on_toggle

            run_btn = discord.ui.Button(
                label="Post Now",
                emoji=emoji.obj("send"),
                style=discord.ButtonStyle.success,
                custom_id="aiko:sched:run_now",
            )
            run_btn.callback = self._on_run_now

            del_btn = discord.ui.Button(
                label="Delete",
                emoji=emoji.obj("delete"),
                style=discord.ButtonStyle.danger,
                custom_id="aiko:sched:delete",
            )
            del_btn.callback = self._on_delete

            ch_sel = discord.ui.ChannelSelect(
                placeholder="Change destination channel for this schedule...",
                channel_types=[discord.ChannelType.text, discord.ChannelType.news],
                custom_id="aiko:sched:channel",
            )
            ch_sel.callback = self._on_channel

            body_items.append(discord.ui.ActionRow(ch_sel))
            body_items.append(discord.ui.ActionRow(tog_btn, run_btn, del_btn))
        else:
            body_items.append(discord.ui.Separator())
            body_items.append(discord.ui.TextDisplay("*No scheduled posts yet. Click **New Schedule** to create one.*"))

        self.add_item(discord.ui.Container(*body_items, color=ui.ACCENT))

    def _active(self, guild_id: int | None) -> ScheduleRecord | None:
        items = get_schedule_store(self.bot).list_guild(guild_id)
        sid = self.state.get("sched_id")
        return next((r for r in items if r.sched_id == sid), items[0] if items else None)

    async def _on_new(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        await interaction.response.send_modal(
            ScheduleCreateModal(
                self.bot,
                guild_id=interaction.guild_id,
                channel_id=interaction.channel_id,
                parent=self,
            )
        )

    async def _on_pick(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        vals = interaction.data.get("values") or []
        if vals and vals[0].isdigit():
            await self.renew(interaction, guild_id=interaction.guild_id, sched_id=int(vals[0]))

    async def _on_channel(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        rec = self._active(interaction.guild_id)
        vals = interaction.data.get("values") or []
        if rec and vals:
            get_schedule_store(self.bot).set_channel(interaction.guild_id, rec.sched_id, int(vals[0]))
            await self.renew(interaction, guild_id=interaction.guild_id, sched_id=rec.sched_id)

    async def _on_toggle(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        rec = self._active(interaction.guild_id)
        if rec:
            get_schedule_store(self.bot).toggle(interaction.guild_id, rec.sched_id)
            await self.renew(interaction, guild_id=interaction.guild_id, sched_id=rec.sched_id)

    async def _on_run_now(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        rec = self._active(interaction.guild_id)
        if not rec or not interaction.guild:
            return
        ch = interaction.guild.get_channel(rec.channel_id)
        if not isinstance(ch, (discord.TextChannel, discord.Thread)):
            return await interaction.response.send_message(view=ui.err("Target channel not found."), ephemeral=True)
        try:
            await ch.send(view=build_scheduled_post_view(rec))
        except discord.HTTPException as err:
            return await interaction.response.send_message(view=ui.err(f"Send failed (`{err.status}`)."), ephemeral=True)
        await interaction.response.send_message(view=ui.ok(f"Posted **#{rec.sched_id}** to {ch.mention}."), ephemeral=True)

    async def _on_delete(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        rec = self._active(interaction.guild_id)
        if rec:
            get_schedule_store(self.bot).delete(interaction.guild_id, rec.sched_id)
            await self.renew(interaction, guild_id=interaction.guild_id, sched_id=None)
