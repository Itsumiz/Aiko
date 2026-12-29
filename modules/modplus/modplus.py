import asyncio
from datetime import UTC, datetime

import discord
from discord.ext import bridge, commands, tasks

from core import emoji, ui
from core.time import format_duration, parse_duration
from modules.mod._store import get_mod_store
from modules.mod._views import dispatch_case_log, notify_target_dm
from modules.modplus._store import get_modplus_store
from modules.modplus._views import HistoryDossierView


class ModPlus(commands.Cog):
    category = "Moderation"

    def __init__(self, bot):
        self.bot = bot
        get_modplus_store(bot)
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            pass
        else:
            self._unban_loop.start()

    def cog_unload(self):
        self._unban_loop.cancel()

    @commands.Cog.listener()
    async def on_ready(self):
        if not self._unban_loop.is_running():
            self._unban_loop.start()

    @tasks.loop(seconds=30)
    async def _unban_loop(self):
        if not self.bot.is_ready():
            return
        store = get_modplus_store(self.bot)
        mod_store = get_mod_store(self.bot)
        for rec in store.get_due_tempbans():
            store.clear_tempban(rec.guild_id, rec.user_id)
            guild = self.bot.get_guild(rec.guild_id)
            if not guild or not guild.me:
                continue
            try:
                user_obj = discord.Object(id=rec.user_id)
                await guild.unban(user_obj, reason="Temp-ban expired")
            except discord.HTTPException:
                continue
            case = mod_store.create_case(
                guild_id=guild.id,
                action="unban",
                target_id=rec.user_id,
                mod_id=self.bot.user.id,
                reason="Temp-ban expired automatically",
            )
            await dispatch_case_log(self.bot, guild, case, moderator=guild.me)

    @bridge.bridge_command(
        name="tempban",
        aliases=["tban", "tb"],
        description="Temporarily ban a member and automatically unban when expired.",
        default_member_permissions=discord.Permissions(ban_members=True),
    )
    @bridge.bridge_option("member", discord.Member, description="Member to temporarily ban")
    @bridge.bridge_option("duration", str, description="Duration (e.g. 12h, 3d, 2w)")
    @bridge.bridge_option("reason", str, description="Reason for temp-ban", required=False, default="No reason provided")
    @bridge.guild_only()
    @bridge.has_permissions(ban_members=True)
    @commands.bot_has_permissions(ban_members=True)
    async def tempban(
        self,
        ctx: bridge.BridgeContext,
        member: discord.Member,
        duration: str,
        *,
        reason: str = "No reason provided",
    ):
        if member.id == ctx.author.id:
            return await ctx.respond(view=ui.err("You can't temp-ban yourself."), ephemeral=True)
        if member.id == ctx.guild.owner_id:
            return await ctx.respond(view=ui.err("You can't ban the server owner."), ephemeral=True)
        if ctx.author.id != ctx.guild.owner_id and member.top_role >= ctx.author.top_role:
            return await ctx.respond(view=ui.err("That member has a higher or equal role."), ephemeral=True)
        if ctx.guild.me and member.top_role >= ctx.guild.me.top_role:
            return await ctx.respond(view=ui.err("I can't ban someone with a higher or equal role."), ephemeral=True)

        try:
            delta = parse_duration(duration, min_seconds=60, max_seconds=365 * 86400)
        except ValueError as err:
            return await ctx.respond(view=ui.err(str(err)), ephemeral=True)

        await ctx.defer()
        dur_label = format_duration(int(delta.total_seconds()))
        expires_at = int((datetime.now(UTC) + delta).timestamp())

        await notify_target_dm(
            member,
            guild_name=ctx.guild.name,
            action="ban",
            reason=f"{reason} (Temp-ban: {dur_label})",
            duration=dur_label,
        )

        try:
            await ctx.guild.ban(member, reason=f"[TempBan {dur_label}] {ctx.author}: {reason}")
        except discord.HTTPException as err:
            return await ctx.respond(view=ui.err(f"Ban failed (`{err.status}`)."))

        get_modplus_store(self.bot).set_tempban(ctx.guild.id, member.id, ctx.author.id, reason, expires_at)
        case = get_mod_store(self.bot).create_case(
            guild_id=ctx.guild.id,
            action="ban",
            target_id=member.id,
            mod_id=ctx.author.id,
            reason=reason,
            duration=dur_label,
            channel_id=ctx.channel.id,
        )
        await dispatch_case_log(
            self.bot,
            ctx.guild,
            case,
            target=member,
            moderator=ctx.author,
            channel=ctx.channel if isinstance(ctx.channel, discord.TextChannel) else None,
        )

        await ctx.respond(
            view=discord.ui.DesignerView(
                discord.ui.Container(
                    discord.ui.Section(
                        discord.ui.TextDisplay(
                            f"### {emoji.get('ban')} Temp-Banned {member.display_name}\n"
                            f"**Duration** `{dur_label}` · **Unbans** <t:{expires_at}:R>\n"
                            f"**Reason** {reason}\n"
                            f"-# Case #{case.case_id}"
                        ),
                        accessory=discord.ui.Thumbnail(member.display_avatar.url),
                    ),
                    color=ui.RED,
                )
            )
        )

    async def _note_main(self, ctx: bridge.BridgeContext, user: discord.User):
        target = ctx.guild.get_member(user.id) or user
        await ctx.respond(
            view=HistoryDossierView(self.bot, guild_id=ctx.guild.id, target=target, viewer_id=ctx.author.id, tab="notes"),
            ephemeral=True,
        )

    @bridge.bridge_group(
        name="note",
        aliases=["notes", "modnote"],
        description="Manage private moderator-only notes on members.",
        invoke_without_command=True,
        default_member_permissions=discord.Permissions(moderate_members=True),
    )
    @bridge.bridge_option("user", discord.User, description="Member or user to view notes for")
    @bridge.guild_only()
    @bridge.has_permissions(moderate_members=True)
    async def note(self, ctx: bridge.BridgeContext, user: discord.User):
        await self._note_main(ctx, user)

    @note.command(name="list", description="View private mod notes for a user.")
    @bridge.bridge_option("user", discord.User, description="Member or user to view notes for")
    @bridge.guild_only()
    @bridge.has_permissions(moderate_members=True)
    async def note_list(self, ctx: bridge.BridgeContext, user: discord.User):
        await self._note_main(ctx, user)

    @note.command(name="add", description="Add a private moderator note to a user.")
    @bridge.bridge_option("user", discord.User, description="Target user")
    @bridge.bridge_option("content", str, description="Private note content")
    @bridge.guild_only()
    @bridge.has_permissions(moderate_members=True)
    async def note_add(self, ctx: bridge.BridgeContext, user: discord.User, *, content: str):
        rec = get_modplus_store(self.bot).add_note(ctx.guild.id, user.id, ctx.author.id, content)
        await ctx.respond(
            view=ui.ok(f"Added private note **#{rec.note_id}** on {user.mention}."),
            ephemeral=True,
        )

    @note.command(name="remove", aliases=["del", "delete"], description="Delete a moderator note by ID.")
    @bridge.bridge_option("note_id", int, description="Note ID to delete")
    @bridge.guild_only()
    @bridge.has_permissions(moderate_members=True)
    async def note_remove(self, ctx: bridge.BridgeContext, note_id: int):
        ok = get_modplus_store(self.bot).delete_note(ctx.guild.id, note_id)
        await ctx.respond(
            view=ui.ok(f"Deleted note **#{note_id}**.") if ok else ui.err(f"Note `#{note_id}` not found."),
            ephemeral=True,
        )

    @bridge.bridge_command(
        name="history",
        aliases=["hist", "dossier"],
        description="View a unified CV2 moderation dossier (cases, warnings, notes, tempbans).",
        default_member_permissions=discord.Permissions(moderate_members=True),
    )
    @bridge.bridge_option("user", discord.User, description="Member or user to inspect")
    @bridge.guild_only()
    @bridge.has_permissions(moderate_members=True)
    async def history(self, ctx: bridge.BridgeContext, user: discord.User):
        target = ctx.guild.get_member(user.id) or user
        await ctx.respond(
            view=HistoryDossierView(self.bot, guild_id=ctx.guild.id, target=target, viewer_id=ctx.author.id, tab="all"),
            ephemeral=True,
        )


def setup(bot):
    bot.add_cog(ModPlus(bot))
