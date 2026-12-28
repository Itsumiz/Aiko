import platform

import discord
from discord.ext import bridge, commands

from core import emoji, ui


def _fmt_uptime(seconds: int) -> str:
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    mins, secs = divmod(rem, 60)
    parts = [f"{v}{u}" for v, u in ((days, "d"), (hours, "h"), (mins, "m")) if v]
    parts.append(f"{secs}s")
    return " ".join(parts)


class InfoView(ui.PersistentView):
    def build(self) -> None:
        guild_id = self.state.get("guild_id")
        uptime = _fmt_uptime(int(self.bot.uptime.total_seconds()))
        mods = self.bot.loader.loaded
        prefixes = self.bot.db.get_prefixes(guild_id)

        refresh = discord.ui.Button(
            label="Refresh",
            emoji=emoji.obj("refresh"),
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:info:refresh",
        )
        refresh.callback = self._on_refresh

        self.add_item(
            discord.ui.Container(
                discord.ui.Section(
                    discord.ui.TextDisplay(
                        f"### {emoji.get('info')} Aiko Status\n"
                        f"`{self.bot.latency_ms}` · `{uptime}` · `{len(self.bot.guilds)}` guilds"
                    ),
                    accessory=refresh,
                ),
                discord.ui.TextDisplay(
                    f"**Prefixes** {' '.join(f'`{p}`' for p in prefixes)}\n"
                    f"**Modules** {' '.join(f'`{m}`' for m in mods) or '*none*'}\n"
                    f"-# Python {platform.python_version()} · Pycord {discord.__version__}"
                ),
                color=ui.ACCENT,
            )
        )

    async def _on_refresh(self, interaction: discord.Interaction) -> None:
        await self.renew(interaction, guild_id=interaction.guild_id)


class Info(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @bridge.bridge_command(
        aliases=["p", "latency"],
        description="Check bot latency.",
        **ui.USER_INSTALL,
    )
    async def ping(self, ctx: bridge.BridgeContext):
        await ctx.respond(view=ui.notice(f"{emoji.get('ping')} Pong · `{self.bot.latency_ms}`"))

    @bridge.bridge_command(
        aliases=["about", "status"],
        description="Show bot info and loaded modules.",
        **ui.USER_INSTALL,
    )
    async def info(self, ctx: bridge.BridgeContext):
        guild_id = ctx.guild.id if ctx.guild else None
        await ctx.respond(view=InfoView(self.bot, guild_id=guild_id))


def setup(bot):
    bot.add_cog(Info(bot))
