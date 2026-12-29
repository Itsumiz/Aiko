import math
import sys
from datetime import UTC, datetime, timedelta

import discord
from discord.ext import bridge, commands

from core import config, console, emoji, parsers, ui
from core.db import Database
from core.loader import ModuleLoader

parsers.install()

# pycord's bare-group fallback builds a BridgeSlashCommand without a cog, so
# ctx lands in the callback's `self` slot and the command silently dies.
# Bind a subcommand's cog so bare invocations dispatch like subcommands.
from discord.ext.bridge.core import BridgeSlashCommand, BridgeSlashGroup

_original_group_invoke = BridgeSlashGroup._invoke


async def _bare_safe_group_invoke(self, ctx):
    if ctx.interaction.data.get("options"):
        return await _original_group_invoke(self, ctx)
    command = BridgeSlashCommand(self.callback)
    command.cog = next((s.cog for s in self.subcommands if s.cog is not None), None)
    return await command.invoke(ctx)


BridgeSlashGroup._invoke = _bare_safe_group_invoke


def _resolve_prefix(bot: "Aiko", message: discord.Message) -> list[str]:
    guild_id = message.guild.id if message.guild else None
    prefixes = bot.db.get_prefixes(guild_id)
    return commands.when_mentioned_or(*prefixes)(bot, message)


class Aiko(bridge.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.message_content = True
        intents.members = True

        self.db = Database()
        super().__init__(
            command_prefix=_resolve_prefix,
            intents=intents,
            help_command=None,
            debug_guilds=config.GUILD_IDS or None,
            owner_ids=config.OWNER_IDS or None,
            cache_app_emojis=True,
            allowed_mentions=discord.AllowedMentions(
                everyone=False,
                roles=False,
                users=True,
                replied_user=False,
            ),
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

    def add_application_command(self, command: discord.ApplicationCommand) -> None:
        # Discord requires user-installable commands to be global (no guild_ids).
        if (
            command.integration_types
            and discord.IntegrationType.user_install in command.integration_types
        ):
            saved = self.debug_guilds
            self.debug_guilds = None
            try:
                super().add_application_command(command)
            finally:
                self.debug_guilds = saved
            return
        super().add_application_command(command)

    async def on_ready(self):
        if self._booted or not self.user:
            return
        self._booted = True
        await emoji.sync(self)
        restored = await ui.restore_views(self)
        parts = [f"{self.user}", f"{len(self.guilds)} guilds"]
        if restored:
            parts.append(f"{restored} {'view' if restored == 1 else 'views'} restored")
        parts.append(self.latency_ms)
        console.info(" · ".join(parts))

    async def on_guild_emojis_update(self, guild, before, after):
        await emoji.sync(self)

    async def on_raw_message_delete(self, payload: discord.RawMessageDeleteEvent):
        self.db.untrack_view(payload.message_id)

    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel):
        self.db.untrack_channel(channel.id)

    async def on_error(self, event_method: str, *args, **kwargs):
        if self._event_handlers.get("on_event_error"):
            _, err, _ = sys.exc_info()
            self.dispatch("event_error", event_method, err)
            return
        await super().on_error(event_method, *args, **kwargs)

    async def on_view_error(self, error, item, interaction):
        if self._event_handlers.get("on_view_error"):
            return
        await super().on_view_error(error, item, interaction)

    async def on_modal_error(self, error, interaction):
        if self._event_handlers.get("on_modal_error"):
            return
        await super().on_modal_error(error, interaction)

    async def close(self):
        self.db.close()
        await super().close()
