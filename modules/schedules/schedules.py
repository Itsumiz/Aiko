import asyncio

import discord
from discord.ext import bridge, commands, tasks

from core import ui
from modules.schedules._store import get_schedule_store
from modules.schedules._views import ScheduleCreateModal, ScheduleDashboardView, build_scheduled_post_view


class Schedules(commands.Cog):
    category = "Schedules"

    def __init__(self, bot):
        self.bot = bot
        get_schedule_store(bot)
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            pass
        else:
            self._tick.start()

    def cog_unload(self):
        self._tick.cancel()

    @commands.Cog.listener()
    async def on_ready(self):
        if not self._tick.is_running():
            self._tick.start()

    @tasks.loop(seconds=30)
    async def _tick(self):
        if not self.bot.is_ready():
            return
        store = get_schedule_store(self.bot)
        for rec in store.get_due():
            store.mark_ran(rec)
            ch = self.bot.get_channel(rec.channel_id)
            if isinstance(ch, (discord.TextChannel, discord.Thread)):
                try:
                    await ch.send(view=build_scheduled_post_view(rec))
                except discord.HTTPException:
                    pass

    async def _schedule_main(self, ctx: bridge.BridgeContext):
        await ctx.respond(view=ScheduleDashboardView(self.bot, guild_id=ctx.guild.id), ephemeral=True)

    @bridge.bridge_group(
        name="schedule",
        aliases=["sched", "autopost"],
        description="Manage one-off and recurring scheduled CV2 announcements.",
        invoke_without_command=True,
        default_member_permissions=discord.Permissions(manage_guild=True),
    )
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def schedule(self, ctx: bridge.BridgeContext):
        await self._schedule_main(ctx)

    @schedule.command(name="list", description="Interactive scheduled announcements dashboard.")
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def schedule_list(self, ctx: bridge.BridgeContext):
        await self._schedule_main(ctx)

    @schedule.command(name="create", aliases=["new", "add"], description="Create a scheduled post via interactive modal.")
    @bridge.bridge_option("channel", discord.TextChannel, description="Channel to post into", required=False, default=None)
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def create(self, ctx: bridge.BridgeContext, channel: discord.TextChannel | None = None):
        if ctx.is_prefix:
            return await ctx.respond(
                view=ui.warn("Use `/schedule create` as a slash command to open the interactive modal."),
                ephemeral=True,
            )
        target = channel or ctx.channel
        await ctx.interaction.response.send_modal(
            ScheduleCreateModal(self.bot, guild_id=ctx.guild.id, channel_id=target.id)
        )


def setup(bot):
    bot.add_cog(Schedules(bot))
