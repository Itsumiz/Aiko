import re
from datetime import timedelta

import discord
from discord.ext import bridge, commands

from core import ui
from modules.logs._store import send_log
from modules.mod._store import get_mod_store

_DURATION_RE = re.compile(r"(\d+)\s*([smhdw])", re.IGNORECASE)
_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}
MAX_TIMEOUT_SECONDS = 28 * 86400


def _parse_duration(raw: str) -> timedelta:
    matches = _DURATION_RE.findall(raw.strip())
    if not matches:
        raise ValueError("Invalid duration. Use e.g. `10m`, `2h`, `1d`, `1h30m`.")
    total = sum(int(val) * _UNITS[unit.lower()] for val, unit in matches)
    if total < 5 or total > MAX_TIMEOUT_SECONDS:
        raise ValueError("Duration must be between `5s` and `28d`.")
    return timedelta(seconds=total)


def _check_target(ctx: bridge.BridgeContext, target: discord.Member) -> str | None:
    if target.id == ctx.author.id:
        return "You can't moderate yourself."
    if target.id == ctx.bot.user.id:
        return "I can't moderate myself."
    if target.id == ctx.guild.owner_id:
        return "You can't moderate the server owner."
    if target.top_role >= ctx.guild.me.top_role:
        return f"{target.mention} has a higher or equal role than me."
    if ctx.author.id != ctx.guild.owner_id and target.top_role >= ctx.author.top_role:
        return f"{target.mention} has a higher or equal role than you."
    return None


class Moderation(commands.Cog):
    emoji = "🛡️"
    category = "Mod"

    def __init__(self, bot):
        self.bot = bot
        get_mod_store(bot)

    @bridge.bridge_command(aliases=["b"], description="Ban a member from the server.")
    @bridge.bridge_option("member", discord.Member, description="Member to ban")
    @bridge.bridge_option("reason", str, description="Reason", required=False, default="No reason provided")
    @bridge.guild_only()
    @bridge.has_permissions(ban_members=True)
    async def ban(
        self,
        ctx: bridge.BridgeContext,
        member: discord.Member,
        *,
        reason: str = "No reason provided",
    ):
        if err := _check_target(ctx, member):
            return await ctx.respond(view=ui.err(err), ephemeral=True)

        await member.ban(reason=f"{ctx.author}: {reason}")
        await ctx.respond(view=ui.ok(f"Banned {member.mention} · `{reason}`"))
        await send_log(
            self.bot,
            ctx.guild,
            "mod",
            "🔨 Member Banned",
            f"**User** {member.mention} (`{member}`)\n"
            f"**Mod** {ctx.author.mention}\n"
            f"**Reason** {reason}",
            color=ui.RED,
            footer=f"ID {member.id}",
        )

    @bridge.bridge_command(aliases=["ub"], description="Unban a user by their ID.")
    @bridge.bridge_option("user_id", str, description="User ID to unban")
    @bridge.bridge_option("reason", str, description="Reason", required=False, default="No reason provided")
    @bridge.guild_only()
    @bridge.has_permissions(ban_members=True)
    async def unban(
        self,
        ctx: bridge.BridgeContext,
        user_id: str,
        *,
        reason: str = "No reason provided",
    ):
        clean_id = user_id.strip().strip("<@!>")
        if not clean_id.isdigit():
            return await ctx.respond(view=ui.err("Provide a valid user ID."), ephemeral=True)

        user = discord.Object(id=int(clean_id))
        await ctx.guild.unban(user, reason=f"{ctx.author}: {reason}")
        await ctx.respond(view=ui.ok(f"Unbanned `<@{clean_id}>`."))
        await send_log(
            self.bot,
            ctx.guild,
            "mod",
            "🔓 Member Unbanned",
            f"**User** <@{clean_id}> (`{clean_id}`)\n"
            f"**Mod** {ctx.author.mention}\n"
            f"**Reason** {reason}",
            color=ui.GREEN,
        )

    @bridge.bridge_command(aliases=["k"], description="Kick a member from the server.")
    @bridge.bridge_option("member", discord.Member, description="Member to kick")
    @bridge.bridge_option("reason", str, description="Reason", required=False, default="No reason provided")
    @bridge.guild_only()
    @bridge.has_permissions(kick_members=True)
    async def kick(
        self,
        ctx: bridge.BridgeContext,
        member: discord.Member,
        *,
        reason: str = "No reason provided",
    ):
        if err := _check_target(ctx, member):
            return await ctx.respond(view=ui.err(err), ephemeral=True)

        await member.kick(reason=f"{ctx.author}: {reason}")
        await ctx.respond(view=ui.ok(f"Kicked {member.mention} · `{reason}`"))
        await send_log(
            self.bot,
            ctx.guild,
            "mod",
            "👢 Member Kicked",
            f"**User** {member.mention} (`{member}`)\n"
            f"**Mod** {ctx.author.mention}\n"
            f"**Reason** {reason}",
            color=ui.YELLOW,
            footer=f"ID {member.id}",
        )

    @bridge.bridge_command(aliases=["mute", "to"], description="Timeout a member (e.g. 10m, 2h, 1d).")
    @bridge.bridge_option("member", discord.Member, description="Member to timeout")
    @bridge.bridge_option("duration", str, description="Duration (e.g. 10m, 2h, 1d)")
    @bridge.bridge_option("reason", str, description="Reason", required=False, default="No reason provided")
    @bridge.guild_only()
    @bridge.has_permissions(moderate_members=True)
    async def timeout(
        self,
        ctx: bridge.BridgeContext,
        member: discord.Member,
        duration: str,
        *,
        reason: str = "No reason provided",
    ):
        if err := _check_target(ctx, member):
            return await ctx.respond(view=ui.err(err), ephemeral=True)

        try:
            delta = _parse_duration(duration)
        except ValueError as err:
            return await ctx.respond(view=ui.err(str(err)), ephemeral=True)

        await member.timeout_for(delta, reason=f"{ctx.author}: {reason}")
        await ctx.respond(view=ui.ok(f"Timed out {member.mention} for `{duration}` · `{reason}`"))
        await send_log(
            self.bot,
            ctx.guild,
            "mod",
            "⏳ Member Timed Out",
            f"**User** {member.mention}  ·  **Duration** `{duration}`\n"
            f"**Mod** {ctx.author.mention}\n"
            f"**Reason** {reason}",
            color=ui.YELLOW,
            footer=f"ID {member.id}",
        )

    @bridge.bridge_command(aliases=["unmute", "uto"], description="Remove timeout from a member.")
    @bridge.bridge_option("member", discord.Member, description="Member to untimeout")
    @bridge.bridge_option("reason", str, description="Reason", required=False, default="No reason provided")
    @bridge.guild_only()
    @bridge.has_permissions(moderate_members=True)
    async def untimeout(
        self,
        ctx: bridge.BridgeContext,
        member: discord.Member,
        *,
        reason: str = "No reason provided",
    ):
        if err := _check_target(ctx, member):
            return await ctx.respond(view=ui.err(err), ephemeral=True)

        await member.remove_timeout(reason=f"{ctx.author}: {reason}")
        await ctx.respond(view=ui.ok(f"Removed timeout from {member.mention}."))
        await send_log(
            self.bot,
            ctx.guild,
            "mod",
            "🔊 Timeout Removed",
            f"**User** {member.mention}\n**Mod** {ctx.author.mention}\n**Reason** {reason}",
            color=ui.GREEN,
            footer=f"ID {member.id}",
        )

    @bridge.bridge_command(aliases=["clear", "prune"], description="Bulk delete messages (1–100).")
    @bridge.bridge_option("amount", int, description="Number of messages (1–100)")
    @bridge.bridge_option("member", discord.Member, description="Only delete from this member", required=False, default=None)
    @bridge.guild_only()
    @bridge.has_permissions(manage_messages=True)
    async def purge(
        self,
        ctx: bridge.BridgeContext,
        amount: int,
        member: discord.Member | None = None,
    ):
        if not 1 <= amount <= 100:
            return await ctx.respond(view=ui.err("Amount must be between `1` and `100`."), ephemeral=True)

        is_slash = isinstance(ctx, bridge.BridgeApplicationContext)
        if is_slash:
            await ctx.defer(ephemeral=True)
        else:
            try:
                await ctx.message.delete()
            except discord.HTTPException:
                pass

        check = (lambda m: m.author.id == member.id) if member else None
        deleted = await ctx.channel.purge(limit=amount, check=check)
        who = f" from {member.mention}" if member else ""

        if is_slash:
            await ctx.respond(view=ui.ok(f"Deleted `{len(deleted)}` message(s){who}."), ephemeral=True)
        else:
            msg = await ctx.channel.send(view=ui.ok(f"Deleted `{len(deleted)}` message(s){who}."))
            await msg.delete(delay=4)

        await send_log(
            self.bot,
            ctx.guild,
            "mod",
            "🧹 Messages Purged",
            f"**Count** `{len(deleted)}`{who}  ·  **Channel** {ctx.channel.mention}\n"
            f"**Mod** {ctx.author.mention}",
            color=ui.YELLOW,
        )

    @bridge.bridge_command(aliases=["w"], description="Warn a member.")
    @bridge.bridge_option("member", discord.Member, description="Member to warn")
    @bridge.bridge_option("reason", str, description="Warning reason")
    @bridge.guild_only()
    @bridge.has_permissions(moderate_members=True)
    async def warn(self, ctx: bridge.BridgeContext, member: discord.Member, *, reason: str):
        if err := _check_target(ctx, member):
            return await ctx.respond(view=ui.err(err), ephemeral=True)

        store = get_mod_store(self.bot)
        rec = store.add_warning(ctx.guild.id, member.id, ctx.author.id, reason.strip())
        total = len(store.list_warnings(ctx.guild.id, member.id))

        await ctx.respond(
            view=ui.warn(f"Warned {member.mention} (`#{rec.warn_id}` · total `{total}`) · {rec.reason}")
        )
        await send_log(
            self.bot,
            ctx.guild,
            "mod",
            f"⚠️ Member Warned (#{rec.warn_id})",
            f"**User** {member.mention} (`{total}` total)\n"
            f"**Mod** {ctx.author.mention}\n"
            f"**Reason** {rec.reason}",
            color=ui.YELLOW,
            footer=f"ID {member.id}",
        )

    @bridge.bridge_command(aliases=["warns"], description="View a member's warnings.")
    @bridge.bridge_option("member", discord.Member, description="Member to check")
    @bridge.guild_only()
    @bridge.has_permissions(moderate_members=True)
    async def warnings(self, ctx: bridge.BridgeContext, member: discord.Member):
        warns = get_mod_store(self.bot).list_warnings(ctx.guild.id, member.id)
        if not warns:
            return await ctx.respond(view=ui.notice(f"{member.mention} has no warnings."))

        lines = [
            f"`#{w.warn_id}` <t:{w.created_at}:R> by <@{w.mod_id}> — {w.reason}"
            for w in warns[:15]
        ]
        await ctx.respond(
            view=ui.card(
                f"✦ Warnings · {member.display_name} ({len(warns)})",
                "\n".join(lines),
                color=ui.YELLOW,
                footer="Use delwarn <id> or clearwarns <member>",
            )
        )

    @bridge.bridge_command(aliases=["rmwarn", "unwarn"], description="Delete a warning by ID.")
    @bridge.bridge_option("warn_id", int, description="Warning ID")
    @bridge.guild_only()
    @bridge.has_permissions(moderate_members=True)
    async def delwarn(self, ctx: bridge.BridgeContext, warn_id: int):
        removed = get_mod_store(self.bot).delete_warning(ctx.guild.id, warn_id)
        if not removed:
            return await ctx.respond(view=ui.err(f"Warning `#{warn_id}` not found."), ephemeral=True)
        await ctx.respond(view=ui.ok(f"Deleted warning `#{warn_id}`."))

    @bridge.bridge_command(aliases=["resetwarns"], description="Clear all warnings for a member.")
    @bridge.bridge_option("member", discord.Member, description="Member to clear")
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def clearwarns(self, ctx: bridge.BridgeContext, member: discord.Member):
        count = get_mod_store(self.bot).clear_warnings(ctx.guild.id, member.id)
        await ctx.respond(view=ui.ok(f"Cleared `{count}` warning(s) for {member.mention}."))


def setup(bot):
    bot.add_cog(Moderation(bot))
