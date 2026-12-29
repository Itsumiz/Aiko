import discord
from discord.ext import bridge, commands

from core import emoji, ui
from modules.boosts._store import get_boost_store
from modules.boosts._views import BoostSetupView, BoosterRoleModal, build_boost_card


class Boosts(commands.Cog):
    category = "Boosts"

    def __init__(self, bot):
        self.bot = bot
        get_boost_store(bot)

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member):
        if before.bot:
            return
        store = get_boost_store(self.bot)
        cfg = store.get_config(after.guild.id)

        # Member just started boosting
        if before.premium_since is None and after.premium_since is not None:
            if cfg.enabled and cfg.channel_id:
                ch = after.guild.get_channel(cfg.channel_id)
                if isinstance(ch, discord.TextChannel):
                    try:
                        await ch.send(view=build_boost_card(after, cfg))
                    except discord.HTTPException:
                        pass

        # Member stopped boosting -> clean up their personal booster role
        elif before.premium_since is not None and after.premium_since is None:
            rid = store.clear_booster_role(after.guild.id, after.id)
            if rid and after.guild.me:
                role = after.guild.get_role(rid)
                if role and role < after.guild.me.top_role and not role.managed:
                    try:
                        await role.delete(reason=f"Boost expired for {after}")
                    except discord.HTTPException:
                        pass

    async def _boosts_main(self, ctx: bridge.BridgeContext):
        if not ctx.author.guild_permissions.manage_guild:
            return await ctx.respond(view=ui.err("Missing permissions: `manage_guild`."), ephemeral=True)
        await ctx.respond(view=BoostSetupView(self.bot, guild_id=ctx.guild.id), ephemeral=True)

    @bridge.bridge_group(
        name="boosts",
        aliases=["boost", "booster"],
        description="Server boost thank-you cards and custom booster roles.",
        invoke_without_command=True,
    )
    @bridge.guild_only()
    async def boosts(self, ctx: bridge.BridgeContext):
        await self._boosts_main(ctx)

    @boosts.command(name="setup", description="Interactive booster perks setup dashboard.")
    @bridge.guild_only()
    async def boosts_setup(self, ctx: bridge.BridgeContext):
        await self._boosts_main(ctx)

    boosts.callback.__help_perm__ = "Manage Server"

    @boosts.command(name="role", aliases=["custom", "color"], description="Create or customize your personal booster role.")
    @bridge.guild_only()
    async def booster_role(self, ctx: bridge.BridgeContext):
        if ctx.is_prefix:
            return await ctx.respond(
                view=ui.warn("Use `/boosts role` as a slash command to open the booster role customizer."),
                ephemeral=True,
            )
        cfg = get_boost_store(self.bot).get_config(ctx.guild.id)
        if not cfg.allow_custom_roles:
            return await ctx.respond(view=ui.warn("Custom booster roles are disabled on this server."), ephemeral=True)
        if not ctx.author.premium_since and not ctx.author.guild_permissions.manage_guild:
            return await ctx.respond(
                view=ui.err("Only active server boosters can claim a custom role."),
                ephemeral=True,
            )
        rid = get_boost_store(self.bot).get_booster_role(ctx.guild.id, ctx.author.id)
        existing = ctx.guild.get_role(rid) if rid else None
        await ctx.interaction.response.send_modal(
            BoosterRoleModal(self.bot, guild_id=ctx.guild.id, member=ctx.author, existing=existing)
        )

    @boosts.command(name="test", description="Preview the boost thank-you card.")
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def test_card(self, ctx: bridge.BridgeContext):
        cfg = get_boost_store(self.bot).get_config(ctx.guild.id)
        await ctx.respond(view=build_boost_card(ctx.author, cfg), ephemeral=True)


def setup(bot):
    bot.add_cog(Boosts(bot))
