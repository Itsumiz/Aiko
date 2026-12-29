import discord
from discord.ext import bridge, commands

from core import ui
from modules.servercfg._store import get_servercfg_store
from modules.servercfg._views import BackupPanelView, FeaturesToggleView, PrivacyView


class ModuleDisabledInGuild(commands.CheckFailure):
    pass


class ServerCfg(commands.Cog):
    category = "Config"

    def __init__(self, bot):
        self.bot = bot
        get_servercfg_store(bot)
        self._check_fn = self._guild_module_check
        bot.add_check(self._check_fn, call_once=True)

    def cog_unload(self):
        self.bot.remove_check(self._check_fn, call_once=True)

    async def _guild_module_check(self, ctx) -> bool:
        guild = getattr(ctx, "guild", None)
        cmd = getattr(ctx, "command", None)
        if guild is None or cmd is None:
            return True
        cog = getattr(cmd, "cog", None)
        if cog is None:
            return True
        cog_name = type(cog).__name__
        if get_servercfg_store(self.bot).is_disabled(guild.id, cog_name):
            cat = getattr(cog, "category", cog_name)
            raise commands.BadArgument(f"The **{cat}** module is disabled in this server.")
        return True

    @bridge.bridge_command(
        name="features",
        aliases=["toggles", "guildmods"],
        description="Enable or disable Aiko modules per server.",
        default_member_permissions=discord.Permissions(manage_guild=True),
    )
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def features(self, ctx: bridge.BridgeContext):
        await ctx.respond(
            view=FeaturesToggleView(self.bot, guild_id=ctx.guild.id, owner_id=ctx.author.id, page=1),
            ephemeral=True,
        )

    @bridge.bridge_command(
        name="privacy",
        aliases=["mydata"],
        description="Inspect, export (JSON), or erase your stored Aiko data.",
        **ui.USER_INSTALL,
    )
    async def privacy(self, ctx: bridge.BridgeContext):
        await ctx.respond(
            view=PrivacyView(self.bot, user=ctx.author),
            ephemeral=True,
        )

    async def _backup_main(self, ctx: bridge.BridgeContext):
        await ctx.respond(
            view=BackupPanelView(self.bot, guild_id=ctx.guild.id, owner_id=ctx.author.id),
            ephemeral=True,
        )

    @bridge.bridge_group(
        name="backup",
        aliases=["configbackup"],
        description="Export or restore this server's Aiko configuration as JSON.",
        invoke_without_command=True,
        default_member_permissions=discord.Permissions(administrator=True),
    )
    @bridge.guild_only()
    @bridge.has_permissions(administrator=True)
    async def backup(self, ctx: bridge.BridgeContext):
        await self._backup_main(ctx)

    @backup.command(name="panel", description="Interactive backup & restore panel.")
    @bridge.guild_only()
    @bridge.has_permissions(administrator=True)
    async def backup_panel(self, ctx: bridge.BridgeContext):
        await self._backup_main(ctx)

def setup(bot):
    bot.add_cog(ServerCfg(bot))
