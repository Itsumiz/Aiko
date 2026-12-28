import secrets
import traceback

import discord
from discord.ext import commands

from core import config, console, ui


def _unwrap(error: Exception) -> Exception:
    while hasattr(error, "original") and isinstance(error.original, Exception):
        error = error.original
    return error


def _friendly_message(error: Exception) -> tuple[str | None, bool]:
    """Return (user_message, is_unexpected). None message means silently ignore."""
    if isinstance(error, commands.CommandNotFound):
        return None, False

    if isinstance(error, commands.NotOwner):
        return "Owner only.", False
    if isinstance(error, commands.NoPrivateMessage):
        return "This command only works in a server.", False
    if isinstance(error, commands.PrivateMessageOnly):
        return "This command only works in DMs.", False
    if isinstance(error, commands.NSFWChannelRequired):
        return "This command can only be used in an NSFW channel.", False
    if isinstance(error, commands.MissingPermissions):
        perms = ", ".join(error.missing_permissions)
        return f"Missing permissions: `{perms}`.", False
    if isinstance(error, commands.BotMissingPermissions):
        perms = ", ".join(error.missing_permissions)
        return f"I need permissions: `{perms}`.", False
    if isinstance(error, (commands.MissingRole, commands.MissingAnyRole)):
        return "You are missing a required role.", False
    if isinstance(error, commands.CommandOnCooldown):
        return f"Slow down · try again in `{error.retry_after:.1f}s`.", False
    if isinstance(error, commands.MaxConcurrencyReached):
        return "This command is already running.", False
    if isinstance(error, commands.MissingRequiredArgument):
        return f"Missing argument: `{error.param.name}`.", False
    if isinstance(error, commands.MemberNotFound):
        return f"Member `{error.argument}` not found.", False
    if isinstance(error, commands.UserNotFound):
        return f"User `{error.argument}` not found.", False
    if isinstance(error, commands.ChannelNotFound):
        return f"Channel `{error.argument}` not found.", False
    if isinstance(error, commands.RoleNotFound):
        return f"Role `{error.argument}` not found.", False
    if isinstance(error, (commands.BadArgument, commands.BadUnionArgument)):
        return str(error), False
    if isinstance(error, commands.CheckFailure):
        return "You can't use this command.", False

    inner = _unwrap(error)
    if isinstance(inner, discord.Forbidden):
        return "I don't have permission to do that.", False
    if isinstance(inner, discord.NotFound):
        return "Resource not found.", False
    if isinstance(inner, discord.HTTPException):
        console.fail(f"http:{inner.status}", inner.text or str(inner))
        return f"Discord API error (`{inner.status}`).", False

    return None, True


async def _send_interaction_error(interaction: discord.Interaction, msg: str) -> None:
    view = ui.err(msg)
    try:
        if interaction.response.is_done():
            await interaction.followup.send(view=view, ephemeral=True)
        else:
            await interaction.response.send_message(view=view, ephemeral=True)
    except discord.HTTPException:
        pass


class ErrorHandler(commands.Cog):
    """Global error handler for slash, prefix, views, modals, and events."""

    def __init__(self, bot):
        self.bot = bot

    async def _report_unexpected(
        self,
        source: str,
        error: Exception,
        *,
        guild: discord.Guild | None = None,
        user: discord.abc.User | None = None,
    ) -> str:
        err = _unwrap(error)
        code = secrets.token_hex(3)
        console.fail(source, f"#{code} {type(err).__name__}: {err}")
        tb = "".join(traceback.format_exception(type(err), err, err.__traceback__))
        print(tb, end="")

        if config.ERROR_CHANNEL_ID:
            channel = self.bot.get_channel(config.ERROR_CHANNEL_ID)
            if isinstance(channel, discord.TextChannel):
                where = f"{guild.name} (`{guild.id}`)" if guild else "DM"
                who = f"{user} (`{user.id}`)" if user else "—"
                snippet = tb[-1500:] if len(tb) > 1500 else tb
                try:
                    await channel.send(
                        view=ui.card(
                            f"Error #{code}",
                            f"**Source** `{source}` · **User** {who}\n"
                            f"**Where** {where}\n"
                            f"```py\n{snippet}\n```",
                            color=ui.RED,
                        )
                    )
                except discord.HTTPException:
                    pass

        return code

    @commands.Cog.listener()
    async def on_application_command_error(
        self,
        ctx: discord.ApplicationContext,
        error: discord.DiscordException,
    ):
        if ctx.command and ctx.command.has_error_handler():
            return
        if ctx.cog and ctx.cog.has_error_handler():
            return

        msg, unexpected = _friendly_message(error)
        if unexpected:
            source = f"/{ctx.command.qualified_name}" if ctx.command else "/unknown"
            code = await self._report_unexpected(source, error, guild=ctx.guild, user=ctx.author)
            msg = f"Something went wrong · `#{code}`"

        if msg:
            await _send_interaction_error(ctx.interaction, msg)

    @commands.Cog.listener()
    async def on_command_error(self, ctx: commands.Context, error: commands.CommandError):
        if ctx.command and ctx.command.has_error_handler():
            return
        if ctx.cog and ctx.cog.has_error_handler():
            return

        msg, unexpected = _friendly_message(error)
        if unexpected:
            source = ctx.command.qualified_name if ctx.command else "prefix"
            code = await self._report_unexpected(source, error, guild=ctx.guild, user=ctx.author)
            msg = f"Something went wrong · `#{code}`"

        if msg:
            try:
                await ctx.reply(view=ui.err(msg), mention_author=False)
            except discord.HTTPException:
                try:
                    await ctx.send(view=ui.err(msg))
                except discord.HTTPException:
                    pass

    @commands.Cog.listener()
    async def on_view_error(
        self,
        error: Exception,
        item: discord.ui.ViewItem,
        interaction: discord.Interaction,
    ):
        msg, unexpected = _friendly_message(error)
        if unexpected:
            cid = getattr(item, "custom_id", None) or type(item).__name__
            code = await self._report_unexpected(
                f"view:{cid}",
                error,
                guild=interaction.guild,
                user=interaction.user,
            )
            msg = f"Something went wrong · `#{code}`"

        if msg:
            await _send_interaction_error(interaction, msg)

    @commands.Cog.listener()
    async def on_modal_error(self, error: Exception, interaction: discord.Interaction):
        msg, unexpected = _friendly_message(error)
        if unexpected:
            name = type(interaction.modal).__name__ if interaction.modal else "modal"
            code = await self._report_unexpected(
                f"modal:{name}",
                error,
                guild=interaction.guild,
                user=interaction.user,
            )
            msg = f"Something went wrong · `#{code}`"

        if msg:
            await _send_interaction_error(interaction, msg)

    @commands.Cog.listener()
    async def on_event_error(self, event_name: str, error: Exception | None):
        if error is None:
            return
        await self._report_unexpected(f"event:{event_name}", error)


def setup(bot):
    bot.add_cog(ErrorHandler(bot))
