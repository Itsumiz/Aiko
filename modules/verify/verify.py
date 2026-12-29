import discord
from discord.ext import bridge, commands

from core import ui
from modules.verify._store import get_verify_store
from modules.verify._views import VerifyGateView, VerifySetupView


class Verify(commands.Cog):
    category = "Verify"

    def __init__(self, bot):
        self.bot = bot
        get_verify_store(bot)

    async def _verify_main(self, ctx: bridge.BridgeContext):
        await ctx.respond(view=VerifySetupView(self.bot, guild_id=ctx.guild.id), ephemeral=True)

    @bridge.bridge_group(
        name="verify",
        aliases=["verification", "gate"],
        description="Configure the server verification gate.",
        invoke_without_command=True,
        default_member_permissions=discord.Permissions(manage_guild=True),
    )
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def verify(self, ctx: bridge.BridgeContext):
        await self._verify_main(ctx)

    @verify.command(name="setup", description="Interactive verification gate setup.")
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def verify_setup(self, ctx: bridge.BridgeContext):
        await self._verify_main(ctx)

    @verify.command(name="panel", description="Post the persistent verification gate panel.")
    @bridge.bridge_option("channel", discord.TextChannel, description="Channel to post in", required=False, default=None)
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def panel(self, ctx: bridge.BridgeContext, channel: discord.TextChannel | None = None):
        cfg = get_verify_store(self.bot).get(ctx.guild.id)
        if not cfg.verified_role_id:
            return await ctx.respond(
                view=ui.warn("Set a Verified role first using `/verify setup`."),
                ephemeral=True,
            )
        target = channel or ctx.channel
        view = VerifyGateView(self.bot, guild_id=ctx.guild.id)
        msg = await target.send(view=view)
        view.track(msg)
        await ctx.respond(view=ui.ok(f"Posted verification gate in {target.mention}."), ephemeral=True)


def setup(bot):
    bot.add_cog(Verify(bot))
