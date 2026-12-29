import asyncio

import discord
from discord.ext import bridge, commands, tasks

from core import emoji, ui
from modules.events._store import get_event_store
from modules.events._views import EventCardView, EventCreateModal, build_events_list_view


class Events(commands.Cog):
    category = "Events"

    def __init__(self, bot):
        self.bot = bot
        get_event_store(bot)
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            pass
        else:
            self._remind_loop.start()

    def cog_unload(self):
        self._remind_loop.cancel()

    @commands.Cog.listener()
    async def on_ready(self):
        if not self._remind_loop.is_running():
            self._remind_loop.start()

    @tasks.loop(seconds=30)
    async def _remind_loop(self):
        if not self.bot.is_ready():
            return
        store = get_event_store(self.bot)
        for ev in store.get_due_reminders(lead_seconds=300):
            store.mark_reminded(ev.message_id)
            ch = self.bot.get_channel(ev.channel_id)
            if not isinstance(ch, (discord.TextChannel, discord.Thread)):
                continue
            attendees = ev.rsvps["going"] + ev.rsvps["maybe"]
            mentions = " ".join(f"<@{u}>" for u in attendees[:40]) if attendees else "*No RSVPs yet*"
            jump_url = f"https://discord.com/channels/{ev.guild_id}/{ev.channel_id}/{ev.message_id}"
            jump_btn = discord.ui.Button(label="View Event", style=discord.ButtonStyle.link, url=jump_url)
            try:
                await ch.send(
                    view=discord.ui.DesignerView(
                        discord.ui.Container(
                            discord.ui.Section(
                                discord.ui.TextDisplay(
                                    f"### {emoji.get('bell')} Starting Soon: {ev.title}\n"
                                    f"Starts <t:{ev.starts_at}:R>"
                                    + (f" · **{ev.location}**" if ev.location else "")
                                ),
                                accessory=jump_btn,
                            ),
                            discord.ui.Separator(),
                            discord.ui.TextDisplay(mentions),
                            color=ui.GREEN,
                        )
                    ),
                    allowed_mentions=discord.AllowedMentions(users=True),
                )
            except discord.HTTPException:
                pass

    async def _event_main(self, ctx: bridge.BridgeContext):
        upcoming = get_event_store(self.bot).list_upcoming(ctx.guild.id)
        await ctx.respond(view=build_events_list_view(ctx.guild, upcoming), ephemeral=True)

    @bridge.bridge_group(
        name="event",
        aliases=["events", "rsvp"],
        description="Create and manage interactive Components V2 RSVP events.",
        invoke_without_command=True,
    )
    @bridge.guild_only()
    async def event(self, ctx: bridge.BridgeContext):
        await self._event_main(ctx)

    @event.command(name="list", description="List upcoming server events.")
    @bridge.guild_only()
    async def event_list(self, ctx: bridge.BridgeContext):
        await self._event_main(ctx)

    @event.command(name="create", aliases=["new", "host"], description="Open the interactive event builder modal.")
    @bridge.bridge_option(
        "channel",
        discord.TextChannel,
        description="Channel to post the event card in (defaults to current channel)",
        required=False,
        default=None,
    )
    @bridge.guild_only()
    async def create(
        self,
        ctx: bridge.BridgeContext,
        channel: discord.TextChannel | None = None,
    ):
        if ctx.is_prefix:
            return await ctx.respond(
                view=ui.warn("Use `/event create` as a slash command to open the interactive modal."),
                ephemeral=True,
            )
        target = channel or ctx.channel
        await ctx.interaction.response.send_modal(
            EventCreateModal(self.bot, guild_id=ctx.guild.id, channel_id=target.id)
        )

    @event.command(name="cancel", description="Cancel an active event by its message ID.")
    @bridge.bridge_option("message_id", str, description="Event message ID")
    @bridge.guild_only()
    async def cancel(self, ctx: bridge.BridgeContext, message_id: str):
        if not message_id.strip().isdigit():
            return await ctx.respond(view=ui.err("Provide a numeric event message ID."), ephemeral=True)
        mid = int(message_id.strip())
        store = get_event_store(self.bot)
        rec = store.get(mid)
        if not rec or rec.guild_id != ctx.guild.id:
            return await ctx.respond(view=ui.err("Event not found in this server."), ephemeral=True)
        if ctx.author.id != rec.host_id and not ctx.author.guild_permissions.manage_events:
            return await ctx.respond(
                view=ui.err("Only the event host or staff with `Manage Events` can cancel it."),
                ephemeral=True,
            )
        store.set_cancelled(mid, True)
        ch = ctx.guild.get_channel(rec.channel_id)
        if isinstance(ch, (discord.TextChannel, discord.Thread)):
            try:
                msg = await ch.fetch_message(mid)
                await msg.edit(view=EventCardView(self.bot, message_id=mid, guild_id=ctx.guild.id))
            except discord.HTTPException:
                pass
        await ctx.respond(view=ui.ok(f"Cancelled **{rec.title}**."), ephemeral=True)


def setup(bot):
    bot.add_cog(Events(bot))
