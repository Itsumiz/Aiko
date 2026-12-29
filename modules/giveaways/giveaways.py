import asyncio
from datetime import UTC, datetime

import discord
from discord.ext import bridge, commands, tasks

from core import emoji, ui
from core.time import parse_duration
from modules.giveaways._store import get_giveaway_store
from modules.giveaways._views import GiveawayView, finalize_giveaway


class Giveaways(commands.Cog):
    category = "Giveaways"

    def __init__(self, bot):
        self.bot = bot
        get_giveaway_store(bot)
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            pass
        else:
            self._check_due.start()

    def cog_unload(self):
        self._check_due.cancel()

    @commands.Cog.listener()
    async def on_ready(self):
        if not self._check_due.is_running():
            self._check_due.start()

    @tasks.loop(seconds=15)
    async def _check_due(self):
        if not self.bot.is_ready():
            return
        for rec in get_giveaway_store(self.bot).get_due():
            await finalize_giveaway(self.bot, rec.message_id, announce=True)

    async def _giveaway_main(self, ctx: bridge.BridgeContext):
        active = get_giveaway_store(self.bot).list_active(ctx.guild.id)
        if not active:
            return await ctx.respond(
                view=ui.notice(f"{emoji.get('giveaways')} No active giveaways. Start one with `/giveaway start`."),
                ephemeral=True,
            )
        lines = [
            f"• **{g.prize}** in <#{g.channel_id}> · ends <t:{g.ends_at}:R> · ID `{g.message_id}`"
            for g in active[:10]
        ]
        await ctx.respond(
            view=ui.card(f"{emoji.get('giveaways')} Active Giveaways ({len(active)})", "\n".join(lines)),
            ephemeral=True,
        )

    @bridge.bridge_group(
        name="giveaway",
        aliases=["gw", "g"],
        description="Host and manage server giveaways.",
        invoke_without_command=True,
        default_member_permissions=discord.Permissions(manage_guild=True),
    )
    @bridge.guild_only()
    async def giveaway(self, ctx: bridge.BridgeContext):
        await self._giveaway_main(ctx)

    @giveaway.command(name="list", description="List active giveaways.")
    @bridge.guild_only()
    async def giveaway_list(self, ctx: bridge.BridgeContext):
        await self._giveaway_main(ctx)

    @giveaway.command(name="start", aliases=["create", "new"], description="Start a new giveaway.")
    @bridge.bridge_option("duration", str, description="Duration (e.g. 10m, 2h30m, 3d)")
    @bridge.bridge_option("prize", str, description="Prize description")
    @bridge.bridge_option("winners", int, description="Number of winners (1–20)", required=False, default=1)
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def start(
        self,
        ctx: bridge.BridgeContext,
        duration: str,
        *,
        prize: str,
        winners: int = 1,
    ):
        try:
            delta = parse_duration(duration, min_seconds=10, max_seconds=30 * 86400)
        except ValueError as err:
            return await ctx.respond(view=ui.err(str(err)), ephemeral=True)

        if not 1 <= winners <= 20:
            return await ctx.respond(view=ui.err("Winners must be between `1` and `20`."), ephemeral=True)

        ends_at = int((datetime.now(UTC) + delta).timestamp())
        await ctx.defer(ephemeral=True)
        placeholder = await ctx.channel.send(view=ui.notice("Starting giveaway..."))
        get_giveaway_store(self.bot).create(
            message_id=placeholder.id,
            guild_id=ctx.guild.id,
            channel_id=ctx.channel.id,
            host_id=ctx.author.id,
            prize=prize,
            winner_count=winners,
            ends_at=ends_at,
        )
        view = GiveawayView(self.bot, message_id=placeholder.id, guild_id=ctx.guild.id)
        await placeholder.edit(view=view)
        view.track(placeholder)
        await ctx.respond(view=ui.ok(f"Giveaway started for **{prize.strip()[:80]}**."), ephemeral=True)

    @giveaway.command(name="end", description="End an active giveaway early.")
    @bridge.bridge_option("message_id", str, description="Giveaway message ID")
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def end(self, ctx: bridge.BridgeContext, message_id: str):
        if not message_id.strip().isdigit():
            return await ctx.respond(view=ui.err("Provide a numeric message ID."), ephemeral=True)
        mid = int(message_id.strip())
        rec = get_giveaway_store(self.bot).get(mid)
        if not rec or rec.guild_id != ctx.guild.id:
            return await ctx.respond(view=ui.err("Giveaway not found in this server."), ephemeral=True)
        if rec.ended:
            return await ctx.respond(view=ui.warn("That giveaway already ended."), ephemeral=True)

        await ctx.defer(ephemeral=True)
        await finalize_giveaway(self.bot, mid, announce=True)
        await ctx.respond(view=ui.ok("Giveaway ended."), ephemeral=True)

    @giveaway.command(name="reroll", description="Pick new winner(s) for an ended giveaway.")
    @bridge.bridge_option("message_id", str, description="Giveaway message ID")
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def reroll(self, ctx: bridge.BridgeContext, message_id: str):
        if not message_id.strip().isdigit():
            return await ctx.respond(view=ui.err("Provide a numeric message ID."), ephemeral=True)
        mid = int(message_id.strip())
        rec = get_giveaway_store(self.bot).get(mid)
        if not rec or rec.guild_id != ctx.guild.id:
            return await ctx.respond(view=ui.err("Giveaway not found in this server."), ephemeral=True)
        if not rec.ended:
            return await ctx.respond(view=ui.warn("That giveaway hasn't ended yet."), ephemeral=True)

        await ctx.defer(ephemeral=True)
        _, winners = await finalize_giveaway(self.bot, mid, announce=True, reroll=True)
        if winners:
            mentions = ", ".join(f"<@{u}>" for u in winners)
            await ctx.respond(view=ui.ok(f"Rerolled: {mentions}"), ephemeral=True)
        else:
            await ctx.respond(view=ui.warn("No entries to pick from."), ephemeral=True)


def setup(bot):
    bot.add_cog(Giveaways(bot))
