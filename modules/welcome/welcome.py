import discord
from discord.ext import bridge, commands

from core import ui
from modules.welcome._store import get_welcome_store
from modules.welcome._views import WelcomeSetupView, build_leave_card, build_welcome_card


class Welcome(commands.Cog):
    category = "Welcome"

    def __init__(self, bot):
        self.bot = bot
        get_welcome_store(bot)

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        cfg = get_welcome_store(self.bot).get(member.guild.id)

        role_id = cfg.autorole_bot_id if member.bot else cfg.autorole_human_id
        if role_id:
            role = member.guild.get_role(role_id)
            if (
                role
                and not role.managed
                and not role.is_default()
                and member.guild.me
                and role < member.guild.me.top_role
            ):
                try:
                    await member.add_roles(role, reason="Aiko auto-role")
                except discord.HTTPException:
                    pass

        if cfg.enabled_welcome and cfg.welcome_channel_id:
            ch = member.guild.get_channel(cfg.welcome_channel_id)
            if isinstance(ch, discord.TextChannel):
                try:
                    await ch.send(view=build_welcome_card(member, cfg.welcome_msg))
                except discord.HTTPException:
                    pass

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        cfg = get_welcome_store(self.bot).get(member.guild.id)
        if cfg.enabled_leave and cfg.leave_channel_id:
            ch = member.guild.get_channel(cfg.leave_channel_id)
            if isinstance(ch, discord.TextChannel):
                try:
                    await ch.send(view=build_leave_card(member, cfg.leave_msg))
                except discord.HTTPException:
                    pass

    async def _welcome_main(self, ctx: bridge.BridgeContext, channel: discord.TextChannel | None = None):
        if channel is not None:
            get_welcome_store(self.bot).update(ctx.guild.id, welcome_channel_id=channel.id, enabled_welcome=True)
            return await ctx.respond(view=ui.ok(f"Welcome channel set to {channel.mention}."))
        await ctx.respond(view=WelcomeSetupView(self.bot, guild_id=ctx.guild.id), ephemeral=True)

    @bridge.bridge_group(
        name="welcome",
        aliases=["welc", "autorole"],
        description="Configure welcome/leave cards and auto-roles.",
        invoke_without_command=True,
        default_member_permissions=discord.Permissions(manage_guild=True),
    )
    @bridge.bridge_option("channel", discord.TextChannel, description="Quickly set welcome channel", required=False, default=None)
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def welcome(self, ctx: bridge.BridgeContext, channel: discord.TextChannel | None = None):
        await self._welcome_main(ctx, channel)

    @welcome.command(name="setup", description="Interactive welcome & auto-role setup.")
    @bridge.bridge_option("channel", discord.TextChannel, description="Quickly set welcome channel", required=False, default=None)
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def welcome_setup(self, ctx: bridge.BridgeContext, channel: discord.TextChannel | None = None):
        await self._welcome_main(ctx, channel)

    @welcome.command(name="test", description="Preview the welcome card.")
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def test(self, ctx: bridge.BridgeContext):
        cfg = get_welcome_store(self.bot).get(ctx.guild.id)
        await ctx.respond(view=build_welcome_card(ctx.author, cfg.welcome_msg), ephemeral=True)

    @welcome.command(name="clearrole", description="Clear the human or bot auto-role.")
    @bridge.bridge_option("target", str, description="human, bot, or all", required=False, default="all")
    @bridge.guild_only()
    @bridge.has_permissions(manage_roles=True)
    async def clearrole(self, ctx: bridge.BridgeContext, target: str = "all"):
        low = target.strip().lower()
        store = get_welcome_store(self.bot)
        if low in ("human", "humans", "member", "members"):
            store.update(ctx.guild.id, autorole_human_id=None)
        elif low in ("bot", "bots"):
            store.update(ctx.guild.id, autorole_bot_id=None)
        else:
            store.update(ctx.guild.id, autorole_human_id=None, autorole_bot_id=None)
        await ctx.respond(view=ui.ok("Auto-role cleared."), ephemeral=True)


def setup(bot):
    bot.add_cog(Welcome(bot))
