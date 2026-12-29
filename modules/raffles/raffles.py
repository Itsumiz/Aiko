import asyncio
from datetime import UTC, datetime

import discord
from discord.ext import bridge, commands, tasks

from core import emoji, ui
from core.time import parse_duration
from modules.raffles._store import get_raffle_store
from modules.raffles._views import RaffleCardView, finalize_raffle


class Raffles(commands.Cog):
    category = "Raffles"

    def __init__(self, bot):
        self.bot = bot
        get_raffle_store(bot)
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
        for rec in get_raffle_store(self.bot).get_due():
            await finalize_raffle(self.bot, rec.message_id, announce=True)

    async def _raffle_main(self, ctx: bridge.BridgeContext):
        active = get_raffle_store(self.bot).list_active(ctx.guild.id)
        if not active:
            return await ctx.respond(
                view=ui.notice(f"{emoji.get('giveaways')} No active raffles. Start one with `/raffle start`."),
                ephemeral=True,
            )
        items: list[discord.ui.ViewItem] = [
            discord.ui.TextDisplay(f"### {emoji.get('giveaways')} Active Raffles ({len(active)})"),
            discord.ui.Separator(),
        ]
        for g in active[:6]:
            url = f"https://discord.com/channels/{g.guild_id}/{g.channel_id}/{g.message_id}"
            items.append(
                discord.ui.Section(
                    discord.ui.TextDisplay(f"**{g.prize}**\nEnds <t:{g.ends_at}:R> · ID `{g.message_id}`"),
                    accessory=discord.ui.Button(label="Jump", style=discord.ButtonStyle.link, url=url),
                )
            )
        await ctx.respond(view=discord.ui.DesignerView(discord.ui.Container(*items, color=ui.ACCENT)), ephemeral=True)

    @bridge.bridge_group(
        name="raffle",
        aliases=["drop", "gwplus"],
        description="Host gated giveaways with role/age requirements and bonus entries.",
        invoke_without_command=True,
        default_member_permissions=discord.Permissions(manage_guild=True),
    )
    @bridge.guild_only()
    async def raffle(self, ctx: bridge.BridgeContext):
        await self._raffle_main(ctx)

    @raffle.command(name="list", description="List active raffles.")
    @bridge.guild_only()
    async def raffle_list(self, ctx: bridge.BridgeContext):
        await self._raffle_main(ctx)

    @raffle.command(name="start", aliases=["create", "new"], description="Start a gated/weighted giveaway.")
    @bridge.bridge_option("duration", str, description="Duration (e.g. 30m, 2h, 3d)")
    @bridge.bridge_option("prize", str, description="Prize description")
    @bridge.bridge_option("winners", int, description="Number of winners (1–20)", required=False, default=1)
    @bridge.bridge_option("required_role", discord.Role, description="Role required to enter", required=False, default=None)
    @bridge.bridge_option("min_account_days", int, description="Minimum Discord account age in days", required=False, default=0)
    @bridge.bridge_option("min_server_days", int, description="Minimum days in this server", required=False, default=0)
    @bridge.bridge_option("bonus_role", discord.Role, description="Role granted extra entries", required=False, default=None)
    @bridge.bridge_option("bonus_multiplier", int, description="Entry multiplier for bonus role (1–10)", required=False, default=2)
    @bridge.bridge_option("booster_multiplier", int, description="Entry multiplier for server boosters (1–10)", required=False, default=2)
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def start(
        self,
        ctx: bridge.BridgeContext,
        duration: str,
        prize: str,
        winners: int = 1,
        required_role: discord.Role | None = None,
        min_account_days: int = 0,
        min_server_days: int = 0,
        bonus_role: discord.Role | None = None,
        bonus_multiplier: int = 2,
        booster_multiplier: int = 2,
    ):
        try:
            delta = parse_duration(duration, min_seconds=10, max_seconds=30 * 86400)
        except ValueError as err:
            return await ctx.respond(view=ui.err(str(err)), ephemeral=True)

        if not 1 <= winners <= 20:
            return await ctx.respond(view=ui.err("Winners must be between `1` and `20`."), ephemeral=True)

        ends_at = int((datetime.now(UTC) + delta).timestamp())
        placeholder = await ctx.channel.send(view=ui.notice("Starting raffle..."))
        get_raffle_store(self.bot).create(
            message_id=placeholder.id,
            guild_id=ctx.guild.id,
            channel_id=ctx.channel.id,
            host_id=ctx.author.id,
            prize=prize,
            winner_count=winners,
            ends_at=ends_at,
            required_role_id=required_role.id if required_role else None,
            min_account_days=max(0, min_account_days),
            min_server_days=max(0, min_server_days),
            bonus_role_id=bonus_role.id if bonus_role else None,
            bonus_multiplier=max(1, min(10, bonus_multiplier)),
            booster_multiplier=max(1, min(10, booster_multiplier)),
        )
        view = RaffleCardView(self.bot, message_id=placeholder.id, guild_id=ctx.guild.id)
        await placeholder.edit(view=view)
        view.track(placeholder)
        await ctx.respond(view=ui.ok(f"Raffle started for **{prize.strip()[:80]}**."), ephemeral=True)

    @raffle.command(name="end", description="End an active raffle early.")
    @bridge.bridge_option("message_id", str, description="Raffle message ID")
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def end(self, ctx: bridge.BridgeContext, message_id: str):
        if not message_id.strip().isdigit():
            return await ctx.respond(view=ui.err("Provide a numeric message ID."), ephemeral=True)
        mid = int(message_id.strip())
        rec = get_raffle_store(self.bot).get(mid)
        if not rec or rec.guild_id != ctx.guild.id:
            return await ctx.respond(view=ui.err("Raffle not found in this server."), ephemeral=True)
        if rec.ended:
            return await ctx.respond(view=ui.warn("That raffle already ended."), ephemeral=True)
        await ctx.defer(ephemeral=True)
        await finalize_raffle(self.bot, mid, announce=True)
        await ctx.respond(view=ui.ok("Raffle ended."), ephemeral=True)

    @raffle.command(name="reroll", description="Pick new weighted winner(s) for an ended raffle.")
    @bridge.bridge_option("message_id", str, description="Raffle message ID")
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def reroll(self, ctx: bridge.BridgeContext, message_id: str):
        if not message_id.strip().isdigit():
            return await ctx.respond(view=ui.err("Provide a numeric message ID."), ephemeral=True)
        mid = int(message_id.strip())
        rec = get_raffle_store(self.bot).get(mid)
        if not rec or rec.guild_id != ctx.guild.id:
            return await ctx.respond(view=ui.err("Raffle not found in this server."), ephemeral=True)
        await ctx.defer(ephemeral=True)
        _, winners = await finalize_raffle(self.bot, mid, announce=True, reroll=True)
        if winners:
            await ctx.respond(view=ui.ok("Rerolled: " + ", ".join(f"<@{u}>" for u in winners)), ephemeral=True)
        else:
            await ctx.respond(view=ui.warn("No entries to reroll."), ephemeral=True)


def setup(bot):
    bot.add_cog(Raffles(bot))
