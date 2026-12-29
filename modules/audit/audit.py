from datetime import UTC, datetime, timedelta

import discord
from discord.ext import bridge, commands

from core import emoji, ui
from modules.audit._store import get_audit_store
from modules.audit._views import AuditSetupView
from modules.logs._store import get_log_store


class Audit(commands.Cog):
    category = "Audit"

    def __init__(self, bot):
        self.bot = bot
        get_audit_store(bot)
        # guild_id -> {code: (uses, inviter_id)}
        self._invites: dict[int, dict[str, tuple[int, int | None]]] = {}

    async def _sync_guild_invites(self, guild: discord.Guild) -> None:
        if not guild.me or not guild.me.guild_permissions.manage_guild:
            return
        try:
            invs = await guild.invites()
        except discord.HTTPException:
            return
        self._invites[guild.id] = {
            inv.code: (inv.uses or 0, inv.inviter.id if inv.inviter else None)
            for inv in invs
        }

    def _resolve_channel(self, guild: discord.Guild) -> discord.TextChannel | None:
        cfg = get_audit_store(self.bot).get_config(guild.id)
        ch_id = cfg.channel_id or get_log_store(self.bot).get(guild.id).channel_id
        ch = guild.get_channel(ch_id) if ch_id else None
        return ch if isinstance(ch, discord.TextChannel) else None

    async def _find_actor(
        self,
        guild: discord.Guild,
        action: discord.AuditLogAction,
        target_id: int,
    ) -> tuple[discord.abc.User | None, str | None]:
        if not guild.me or not guild.me.guild_permissions.view_audit_log:
            return None, None
        cutoff = datetime.now(UTC) - timedelta(seconds=12)
        try:
            async for entry in guild.audit_logs(limit=6, action=action):
                if entry.created_at < cutoff:
                    break
                if entry.target and getattr(entry.target, "id", None) == target_id:
                    return entry.user, entry.reason
        except discord.HTTPException:
            pass
        return None, None

    @commands.Cog.listener()
    async def on_ready(self):
        for guild in list(self.bot.guilds):
            await self._sync_guild_invites(guild)

    @commands.Cog.listener()
    async def on_invite_create(self, invite: discord.Invite):
        if invite.guild and isinstance(invite.guild, discord.Guild):
            bucket = self._invites.setdefault(invite.guild.id, {})
            bucket[invite.code] = (invite.uses or 0, invite.inviter.id if invite.inviter else None)

    @commands.Cog.listener()
    async def on_invite_delete(self, invite: discord.Invite):
        if invite.guild and isinstance(invite.guild, discord.Guild):
            self._invites.get(invite.guild.id, {}).pop(invite.code, None)

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        if member.bot:
            return
        cfg = get_audit_store(self.bot).get_config(member.guild.id)
        if not cfg.track_invites:
            return

        before = self._invites.get(member.guild.id, {})
        await self._sync_guild_invites(member.guild)
        after = self._invites.get(member.guild.id, {})

        used_code = "unknown"
        inviter_id: int | None = None
        uses_now = 0
        for code, (uses, iid) in after.items():
            prev_uses = before.get(code, (0, None))[0]
            if uses > prev_uses:
                used_code = code
                inviter_id = iid
                uses_now = uses
                break

        if used_code != "unknown":
            get_audit_store(self.bot).record_join(member.guild.id, member.id, inviter_id, used_code)

        ch = self._resolve_channel(member.guild)
        if not ch:
            return

        inviter_txt = f"<@{inviter_id}>" if inviter_id else "*Vanity / Unknown*"
        code_txt = f"`discord.gg/{used_code}` (`{uses_now}` uses)" if used_code != "unknown" else "*unknown invite*"
        try:
            await ch.send(
                view=discord.ui.DesignerView(
                    discord.ui.Container(
                        discord.ui.Section(
                            discord.ui.TextDisplay(
                                f"### {emoji.get('join')} Invite Attribution\n"
                                f"{member.mention} joined via {code_txt}\n"
                                f"**Invited by** {inviter_txt}"
                            ),
                            accessory=discord.ui.Thumbnail(member.display_avatar.url),
                        ),
                        color=ui.GREEN,
                    )
                )
            )
        except discord.HTTPException:
            pass

    @commands.Cog.listener()
    async def on_member_ban(self, guild: discord.Guild, user: discord.User):
        cfg = get_audit_store(self.bot).get_config(guild.id)
        if not cfg.track_audit:
            return
        ch = self._resolve_channel(guild)
        if not ch:
            return
        actor, reason = await self._find_actor(guild, discord.AuditLogAction.ban, user.id)
        if actor and self.bot.user and actor.id == self.bot.user.id:
            return  # Already logged by Aiko's mod case log
        who = actor.mention if actor else "*Unknown*"
        try:
            await ch.send(
                view=discord.ui.DesignerView(
                    discord.ui.Container(
                        discord.ui.Section(
                            discord.ui.TextDisplay(
                                f"### {emoji.get('ban')} Audit · Member Banned\n"
                                f"**Target** {user.mention} (`{user.id}`)\n"
                                f"**By** {who} · **Reason** {reason or '*none*'}"
                            ),
                            accessory=discord.ui.Thumbnail(user.display_avatar.url),
                        ),
                        color=ui.RED,
                    )
                )
            )
        except discord.HTTPException:
            pass

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        if member.bot:
            return
        cfg = get_audit_store(self.bot).get_config(member.guild.id)
        if not cfg.track_audit:
            return
        ch = self._resolve_channel(member.guild)
        if not ch:
            return
        actor, reason = await self._find_actor(member.guild, discord.AuditLogAction.kick, member.id)
        if not actor or (self.bot.user and actor.id == self.bot.user.id):
            return
        try:
            await ch.send(
                view=discord.ui.DesignerView(
                    discord.ui.Container(
                        discord.ui.Section(
                            discord.ui.TextDisplay(
                                f"### {emoji.get('kick')} Audit · Member Kicked\n"
                                f"**Target** {member.mention} (`{member.id}`)\n"
                                f"**By** {actor.mention} · **Reason** {reason or '*none*'}"
                            ),
                            accessory=discord.ui.Thumbnail(member.display_avatar.url),
                        ),
                        color=ui.YELLOW,
                    )
                )
            )
        except discord.HTTPException:
            pass

    async def _audit_main(self, ctx: bridge.BridgeContext):
        await ctx.respond(view=AuditSetupView(self.bot, guild_id=ctx.guild.id), ephemeral=True)

    @bridge.bridge_group(
        name="audit",
        aliases=["invites", "invitetrack"],
        description="Configure audit log attribution and server invite tracking.",
        invoke_without_command=True,
        default_member_permissions=discord.Permissions(manage_guild=True),
    )
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def audit(self, ctx: bridge.BridgeContext):
        await self._audit_main(ctx)

    @audit.command(name="setup", description="Interactive audit & invite tracker dashboard.")
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def audit_setup(self, ctx: bridge.BridgeContext):
        await self._audit_main(ctx)

    @audit.command(name="invites", aliases=["top", "lb"], description="Show the top tracked inviters in this server.")
    @bridge.guild_only()
    async def top_invites(self, ctx: bridge.BridgeContext):
        top = get_audit_store(self.bot).top_inviters(ctx.guild.id, limit=10)
        if not top:
            return await ctx.respond(
                view=ui.notice(f"{emoji.get('join')} No tracked invites recorded yet."),
                ephemeral=True,
            )
        lines = [f"`#{i}` <@{uid}> — **{cnt}** {'invite' if cnt == 1 else 'invites'}" for i, (uid, cnt) in enumerate(top, start=1)]
        header = discord.ui.TextDisplay(f"### {emoji.get('join')} Top Inviters · {ctx.guild.name}")
        top_item: discord.ui.ViewItem = (
            discord.ui.Section(header, accessory=discord.ui.Thumbnail(ctx.guild.icon.url))
            if ctx.guild.icon
            else header
        )
        await ctx.respond(
            view=discord.ui.DesignerView(
                discord.ui.Container(
                    top_item,
                    discord.ui.Separator(),
                    discord.ui.TextDisplay("\n".join(lines)),
                    color=ui.ACCENT,
                )
            )
        )


def setup(bot):
    bot.add_cog(Audit(bot))
