import discord
from discord.ext import bridge, commands

from core import emoji, ui
from modules.logs._store import get_log_store, send_log
from modules.logs._views import LogSetupView


def _clip(text: str, limit: int = 400) -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    return f"{text[: limit - 1]}…"


class Logs(commands.Cog):
    emoji = "📜"
    category = "Logs"

    def __init__(self, bot):
        self.bot = bot
        get_log_store(bot)

    async def _logs_main(
        self,
        ctx: bridge.BridgeContext,
        channel: discord.TextChannel | None = None,
    ):
        if channel is not None:
            get_log_store(self.bot).set_channel(ctx.guild.id, channel.id)
            return await ctx.respond(view=ui.ok(f"Logs will be sent to {channel.mention}."))
        await ctx.respond(view=LogSetupView(self.bot, guild_id=ctx.guild.id), ephemeral=True)

    @bridge.bridge_group(
        name="logs",
        aliases=["log"],
        description="Configure server audit logs.",
        invoke_without_command=True,
    )
    @bridge.bridge_option(
        "channel",
        discord.TextChannel,
        description="Channel to set directly (optional)",
        required=False,
        default=None,
    )
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def logs(
        self,
        ctx: bridge.BridgeContext,
        channel: discord.TextChannel | None = None,
    ):
        await self._logs_main(ctx, channel)

    @logs.command(name="setup", description="Interactive server log setup panel.")
    @bridge.bridge_option(
        "channel",
        discord.TextChannel,
        description="Channel to set directly (optional)",
        required=False,
        default=None,
    )
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def logs_setup(
        self,
        ctx: bridge.BridgeContext,
        channel: discord.TextChannel | None = None,
    ):
        await self._logs_main(ctx, channel)

    @logs.command(name="channel", aliases=["set"], description="Set the server log channel.")
    @bridge.bridge_option("channel", discord.TextChannel, description="Channel to send logs to")
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def set_channel(self, ctx: bridge.BridgeContext, channel: discord.TextChannel):
        get_log_store(self.bot).set_channel(ctx.guild.id, channel.id)
        await ctx.respond(view=ui.ok(f"Logs will be sent to {channel.mention}."), ephemeral=True)

    @logs.command(name="disable", aliases=["off"], description="Disable server logging.")
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def disable(self, ctx: bridge.BridgeContext):
        get_log_store(self.bot).set_channel(ctx.guild.id, None)
        await ctx.respond(view=ui.warn("Server logging disabled."), ephemeral=True)

    # --- Event listeners ---

    @commands.Cog.listener()
    async def on_message_delete(self, message: discord.Message):
        if not message.guild or message.author.bot:
            return
        content = _clip(message.content) if message.content else "*no text*"
        attach = f"\n**Attachments** {len(message.attachments)}" if message.attachments else ""
        await send_log(
            self.bot,
            message.guild,
            "messages",
            f"{emoji.get('message')} Message Deleted",
            f"**Author** {message.author.mention}  ·  **Channel** {message.channel.mention}\n"
            f"{content}{attach}",
            color=ui.RED,
            footer=f"ID {message.id}",
        )

    @commands.Cog.listener()
    async def on_message_edit(self, before: discord.Message, after: discord.Message):
        if not before.guild or before.author.bot or before.content == after.content:
            return
        await send_log(
            self.bot,
            before.guild,
            "messages",
            f"{emoji.get('edit')} Message Edited",
            f"**Author** {before.author.mention}  ·  **Channel** {before.channel.mention}\n"
            f"**Before** {_clip(before.content or '*empty*', 250)}\n"
            f"**After** {_clip(after.content or '*empty*', 250)}",
            color=ui.YELLOW,
            footer=f"ID {before.id}",
        )

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        if member.bot:
            return
        created = discord.utils.format_dt(member.created_at, style="R")
        await send_log(
            self.bot,
            member.guild,
            "members",
            f"{emoji.get('join')} Member Joined",
            f"{member.mention} (`{member}`)\n"
            f"**Created** {created}  ·  **Members** `{member.guild.member_count}`",
            color=ui.GREEN,
            footer=f"ID {member.id}",
        )

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        if member.bot:
            return
        roles = [r.mention for r in member.roles if r != member.guild.default_role][:8]
        role_str = f"\n**Roles** {' '.join(roles)}" if roles else ""
        await send_log(
            self.bot,
            member.guild,
            "members",
            f"{emoji.get('leave')} Member Left",
            f"{member.mention} (`{member}`){role_str}",
            color=ui.RED,
            footer=f"ID {member.id}",
        )

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member):
        if before.roles == after.roles:
            return
        added = [r.mention for r in after.roles if r not in before.roles]
        removed = [r.mention for r in before.roles if r not in after.roles]
        parts = [f"**Member** {after.mention}"]
        if added:
            parts.append(f"**Added** {' '.join(added)}")
        if removed:
            parts.append(f"**Removed** {' '.join(removed)}")
        await send_log(
            self.bot,
            after.guild,
            "members",
            f"{emoji.get('roles')} Roles Updated",
            "\n".join(parts),
            color=ui.ACCENT,
            footer=f"ID {after.id}",
        )

    @commands.Cog.listener()
    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ):
        if member.bot or before.channel == after.channel:
            return
        if before.channel is None and after.channel is not None:
            title, body, color = f"{emoji.get('voice')} Voice Joined", f"{member.mention} → {after.channel.mention}", ui.GREEN
        elif before.channel is not None and after.channel is None:
            title, body, color = f"{emoji.get('voice')} Voice Left", f"{member.mention} ← {before.channel.mention}", ui.RED
        else:
            title = f"{emoji.get('voice')} Voice Moved"
            body = f"{member.mention} · {before.channel.mention} → {after.channel.mention}"
            color = ui.ACCENT
        await send_log(self.bot, member.guild, "voice", title, body, color=color)

    @commands.Cog.listener()
    async def on_guild_channel_create(self, channel: discord.abc.GuildChannel):
        await send_log(
            self.bot,
            channel.guild,
            "server",
            f"{emoji.get('channel')} Channel Created",
            f"{channel.mention} (`{channel.name}`)",
            color=ui.GREEN,
            footer=f"ID {channel.id}",
        )

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel):
        await send_log(
            self.bot,
            channel.guild,
            "server",
            f"{emoji.get('channel')} Channel Deleted",
            f"`#{channel.name}`",
            color=ui.RED,
            footer=f"ID {channel.id}",
        )

    @commands.Cog.listener()
    async def on_guild_role_create(self, role: discord.Role):
        await send_log(
            self.bot,
            role.guild,
            "server",
            f"{emoji.get('roles')} Role Created",
            f"{role.mention} (`{role.name}`)",
            color=ui.GREEN,
            footer=f"ID {role.id}",
        )

    @commands.Cog.listener()
    async def on_guild_role_delete(self, role: discord.Role):
        await send_log(
            self.bot,
            role.guild,
            "server",
            f"{emoji.get('roles')} Role Deleted",
            f"`@{role.name}`",
            color=ui.RED,
            footer=f"ID {role.id}",
        )


def setup(bot):
    bot.add_cog(Logs(bot))
