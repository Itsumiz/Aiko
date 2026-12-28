import math
from datetime import UTC, datetime, timedelta

import discord
from discord.ext import bridge, commands

from core import config, console, ui
from core.db import Database
from core.loader import ModuleLoader


def _resolve_prefix(bot: "Aiko", message: discord.Message) -> list[str]:
    guild_id = message.guild.id if message.guild else None
    prefixes = bot.db.get_prefixes(guild_id)
    return commands.when_mentioned_or(*prefixes)(bot, message)


def _format_error(error: Exception) -> str | None:
    if isinstance(error, commands.CommandNotFound):
        return None
    if isinstance(error, commands.NotOwner):
        return "Owner only."
    if isinstance(error, commands.NoPrivateMessage):
        return "This command can only be used in a server."
    if isinstance(error, commands.MissingPermissions):
        perms = ", ".join(error.missing_permissions)
        return f"Missing permissions: `{perms}`."
    if isinstance(error, commands.BotMissingPermissions):
        perms = ", ".join(error.missing_permissions)
        return f"I'm missing permissions: `{perms}`."
    if isinstance(error, commands.MissingRequiredArgument):
        return f"Missing argument: `{error.param.name}`."
    if isinstance(error, commands.BadArgument):
        return str(error)
    if isinstance(error, commands.CommandOnCooldown):
        return f"Try again in `{error.retry_after:.1f}s`."
    return "Something went wrong."


class Aiko(bridge.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.message_content = True

        self.db = Database()
        super().__init__(
            command_prefix=_resolve_prefix,
            intents=intents,
            help_command=None,
            debug_guilds=config.GUILD_IDS or None,
            owner_ids=config.OWNER_IDS or None,
        )
        self.loader = ModuleLoader(self)
        self.started_at = datetime.now(UTC)
        self._booted = False

    @property
    def uptime(self) -> timedelta:
        return datetime.now(UTC) - self.started_at

    @property
    def latency_ms(self) -> str:
        return f"{round(self.latency * 1000)}ms" if math.isfinite(self.latency) else "—"

    async def on_ready(self):
        if self._booted or not self.user:
            return
        self._booted = True
        views = ui.register_views(self)
        console.info(f"{self.user} · {len(self.guilds)} guilds · {views} views · {self.latency_ms}")

    async def on_application_command_error(self, ctx: discord.ApplicationContext, error):
        err = getattr(error, "original", error)
        msg = _format_error(error)
        if msg == "Something went wrong.":
            cmd = ctx.command.qualified_name if ctx.command else "unknown"
            console.fail(f"/{cmd}", err)

        if msg:
            view = ui.err(msg)
            if ctx.interaction.response.is_done():
                await ctx.followup.send(view=view, ephemeral=True)
            else:
                await ctx.respond(view=view, ephemeral=True)

    async def on_command_error(self, ctx: commands.Context, error):
        err = getattr(error, "original", error)
        msg = _format_error(error)
        if msg is None:
            return
        if msg == "Something went wrong.":
            cmd = ctx.command.qualified_name if ctx.command else "unknown"
            console.fail(cmd, err)
        await ctx.reply(view=ui.err(msg), mention_author=False)

    async def close(self):
        self.db.close()
        await super().close()
