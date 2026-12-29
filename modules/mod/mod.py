import re

import discord
from discord.ext import bridge, commands

from core import emoji, ui
from core.parsers import SmartMember, smart_match
from core.time import format_duration, parse_duration
from modules.mod._store import get_mod_store
from modules.mod._views import (
    ACTION_STYLE,
    BanConfirmView,
    ModLogSetupView,
    ProofAttachment,
    build_case_view,
    dispatch_case_log,
    extract_prefix_attachments,
    notify_target_dm,
    refresh_case_log,
)

MAX_TIMEOUT_SECONDS = 28 * 86400
MAX_SLOWMODE_SECONDS = 6 * 3600

_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_INVITE_RE = re.compile(r"(?:discord\.gg|discord\.com/invite|discordapp\.com/invite)/\S+", re.IGNORECASE)
_IMG_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".webp")

_PURGE_CHOICES = [
    "bots",
    "humans",
    "links",
    "invites",
    "images",
    "files",
    "embeds",
    "mentions",
    "pinned",
]


async def _autocomplete_purge(ctx: discord.AutocompleteContext) -> list[str]:
    q = (ctx.value or "").lower()
    return [c for c in _PURGE_CHOICES if q in c][:25]


def _tokenize_purge_filter(raw: str) -> list[tuple[str, bool]]:
    """Split filter string into (token, was_quoted) pairs so quoted text is always treated as word match."""
    tokens: list[tuple[str, bool]] = []
    # Match either "quoted phrase" / 'quoted phrase' or unquoted token
    for match in re.finditer(r'"([^"]+)"|\'([^\']+)\'|(\S+)', raw):
        if match.group(1) is not None:
            tokens.append((match.group(1), True))
        elif match.group(2) is not None:
            tokens.append((match.group(2), True))
        else:
            tokens.append((match.group(3), False))
    return tokens


async def _build_purge_predicate(
    ctx: bridge.BridgeContext,
    *,
    raw_filter: str | None,
    member: discord.Member | None,
    contains: str | None,
):
    """Build (predicate, description_list, target_member, include_pinned) from smart purge filters."""
    predicates: list = []
    labels: list[str] = []
    target_member = member
    include_pinned = False

    if member is not None:
        mid = member.id
        predicates.append(lambda m, mid=mid: m.author.id == mid)
        labels.append(f"from {member.mention}")

    if contains:
        needle = contains.strip().lower()
        if needle:
            predicates.append(lambda m, n=needle: n in (m.content or "").lower())
            labels.append(f'containing `"{contains.strip()}"`')

    if raw_filter:
        for tok, quoted in _tokenize_purge_filter(raw_filter):
            if quoted:
                needle = tok.lower()
                predicates.append(lambda m, n=needle: n in (m.content or "").lower())
                labels.append(f'containing `"{tok}"`')
                continue

            low = tok.lower()
            if low in ("bot", "bots"):
                predicates.append(lambda m: m.author.bot)
                labels.append("bots")
            elif low in ("human", "humans", "user", "users"):
                predicates.append(lambda m: not m.author.bot)
                labels.append("humans")
            elif low in ("link", "links", "url", "urls"):
                predicates.append(lambda m: bool(_URL_RE.search(m.content or "")))
                labels.append("links")
            elif low in ("invite", "invites"):
                predicates.append(lambda m: bool(_INVITE_RE.search(m.content or "")))
                labels.append("invites")
            elif low in ("image", "images", "img", "pics"):
                predicates.append(
                    lambda m: any(
                        (a.content_type and a.content_type.startswith("image/"))
                        or a.filename.lower().endswith(_IMG_EXTS)
                        for a in m.attachments
                    )
                )
                labels.append("images")
            elif low in ("file", "files", "attachment", "attachments", "media"):
                predicates.append(lambda m: bool(m.attachments))
                labels.append("files")
            elif low in ("embed", "embeds"):
                predicates.append(lambda m: bool(m.embeds))
                labels.append("embeds")
            elif low in ("mention", "mentions", "ping", "pings"):
                predicates.append(
                    lambda m: bool(m.mentions or m.role_mentions or m.mention_everyone)
                )
                labels.append("mentions")
            elif low in ("pin", "pinned", "pins"):
                include_pinned = True
                labels.append("including pinned")
            else:
                # Try smart member match first; if not found or ambiguous, treat as plain word filter
                try:
                    found_member = await SmartMember().convert(ctx, tok)
                    target_member = found_member
                    mid = found_member.id
                    predicates.append(lambda m, mid=mid: m.author.id == mid)
                    labels.append(f"from {found_member.mention}")
                except (commands.MemberNotFound, commands.BadArgument):
                    needle = low
                    predicates.append(lambda m, n=needle: n in (m.content or "").lower())
                    labels.append(f'containing `"{tok}"`')

    return predicates, labels, target_member, include_pinned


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

    async def _record_case(
        self,
        ctx: bridge.BridgeContext,
        action: str,
        target_id: int | None,
        reason: str,
        *,
        duration: str | None = None,
        attachments: list[ProofAttachment] | None = None,
        dm_sent: bool | None = None,
    ):
        if attachments is None:
            attachments = await extract_prefix_attachments(getattr(ctx, "message", None))

        fallback_url = (
            ctx.message.attachments[0].url
            if (getattr(ctx, "message", None) and ctx.message.attachments)
            else None
        )
        case = get_mod_store(self.bot).create_case(
            guild_id=ctx.guild.id,
            action=action,
            target_id=target_id,
            mod_id=ctx.author.id,
            reason=reason,
            duration=duration,
            channel_id=ctx.channel.id if ctx.channel else None,
            proof_url=fallback_url,
        )
        await dispatch_case_log(
            self.bot,
            ctx.guild,
            case,
            attachments=attachments,
            dm_sent=dm_sent,
        )
        return case

    # --- Mod log setup ---

    async def _modlog_main(
        self,
        ctx: bridge.BridgeContext,
        channel: discord.TextChannel | None = None,
    ):
        if channel is not None:
            get_mod_store(self.bot).set_modlog_channel(ctx.guild.id, channel.id)
            return await ctx.respond(view=ui.ok(f"Mod log channel set to {channel.mention}."))
        await ctx.respond(view=ModLogSetupView(self.bot, guild_id=ctx.guild.id), ephemeral=True)

    @bridge.bridge_group(
        name="modlog",
        aliases=["ml"],
        description="Configure dedicated moderation log channel.",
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
    async def modlog(
        self,
        ctx: bridge.BridgeContext,
        channel: discord.TextChannel | None = None,
    ):
        await self._modlog_main(ctx, channel)

    @modlog.command(name="setup", description="Interactive mod-log setup panel.")
    @bridge.bridge_option(
        "channel",
        discord.TextChannel,
        description="Channel to set directly (optional)",
        required=False,
        default=None,
    )
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def modlog_setup(
        self,
        ctx: bridge.BridgeContext,
        channel: discord.TextChannel | None = None,
    ):
        await self._modlog_main(ctx, channel)

    @modlog.command(name="channel", aliases=["set"], description="Set the mod-log channel.")
    @bridge.bridge_option("channel", discord.TextChannel, description="Mod-log channel")
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def modlog_channel(self, ctx: bridge.BridgeContext, channel: discord.TextChannel):
        get_mod_store(self.bot).set_modlog_channel(ctx.guild.id, channel.id)
        await ctx.respond(view=ui.ok(f"Mod log channel set to {channel.mention}."), ephemeral=True)

    @modlog.command(name="disable", aliases=["off"], description="Disable dedicated mod-log channel.")
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def modlog_disable(self, ctx: bridge.BridgeContext):
        get_mod_store(self.bot).set_modlog_channel(ctx.guild.id, None)
        await ctx.respond(view=ui.warn("Dedicated mod log disabled."), ephemeral=True)

    # --- Case management ---

    async def _case_main(self, ctx: bridge.BridgeContext, number: int | None = None):
        if number is None:
            return await self._send_case_list(ctx, None)
        record = get_mod_store(self.bot).get_case(ctx.guild.id, number)
        if not record:
            return await ctx.respond(view=ui.err(f"Case `#{number}` not found."), ephemeral=True)
        await ctx.respond(view=build_case_view(self.bot, ctx.guild, record, include_jump=True))

    @bridge.bridge_group(
        name="case",
        aliases=["c", "cases"],
        description="View, search, edit, or delete moderation cases.",
        invoke_without_command=True,
    )
    @bridge.bridge_option("number", int, description="Case number", required=False, default=None)
    @bridge.guild_only()
    @bridge.has_permissions(moderate_members=True)
    async def case(self, ctx: bridge.BridgeContext, number: int | None = None):
        await self._case_main(ctx, number)

    @case.command(name="view", description="View a moderation case by number.")
    @bridge.bridge_option("number", int, description="Case number", required=False, default=None)
    @bridge.guild_only()
    @bridge.has_permissions(moderate_members=True)
    async def case_view(self, ctx: bridge.BridgeContext, number: int | None = None):
        await self._case_main(ctx, number)

    async def _send_case_list(
        self,
        ctx: bridge.BridgeContext,
        member: discord.Member | None,
    ) -> None:
        cases = get_mod_store(self.bot).list_cases(
            ctx.guild.id,
            target_id=member.id if member else None,
            limit=15,
        )
        if not cases:
            who = f" for {member.mention}" if member else ""
            return await ctx.respond(view=ui.notice(f"No moderation cases found{who}."))

        lines = []
        for c in cases:
            label = ACTION_STYLE.get(c.action, (c.action.title(), ui.ACCENT))[0]
            target = f"<@{c.target_id}>" if c.target_id else "channel"
            dur = f" (`{c.duration}`)" if c.duration else ""
            reason = c.reason if len(c.reason) <= 60 else f"{c.reason[:59]}…"
            lines.append(f"{emoji.get(c.action)} `#{c.case_id}` **{label}** {target}{dur} · {reason}")

        title = f"{emoji.get('mod')} Cases · {member.display_name}" if member else f"{emoji.get('mod')} Recent Cases"
        await ctx.respond(
            view=ui.card(
                title,
                "\n".join(lines),
                color=ui.ACCENT,
                footer="Use case <number> for details or case reason <number> <text>",
            )
        )

    @case.command(name="list", aliases=["ls", "recent"], description="List recent moderation cases.")
    @bridge.bridge_option("member", discord.Member, description="Filter by member", required=False, default=None)
    @bridge.guild_only()
    @bridge.has_permissions(moderate_members=True)
    async def case_list(self, ctx: bridge.BridgeContext, member: discord.Member | None = None):
        await self._send_case_list(ctx, member)

    @case.command(name="reason", aliases=["edit"], description="Update the reason on a moderation case.")
    @bridge.bridge_option("number", int, description="Case number")
    @bridge.bridge_option("reason", str, description="New reason")
    @bridge.guild_only()
    @bridge.has_permissions(moderate_members=True)
    async def case_reason(self, ctx: bridge.BridgeContext, number: int, *, reason: str):
        updated = get_mod_store(self.bot).update_case_reason(ctx.guild.id, number, reason.strip())
        if not updated:
            return await ctx.respond(view=ui.err(f"Case `#{number}` not found."), ephemeral=True)
        await refresh_case_log(self.bot, ctx.guild, updated)
        await ctx.respond(view=ui.ok(f"Updated Case `#{number}` · `{updated.reason}`"))

    @case.command(name="delete", aliases=["rm", "del"], description="Delete a moderation case.")
    @bridge.bridge_option("number", int, description="Case number")
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def case_delete(self, ctx: bridge.BridgeContext, number: int):
        removed = get_mod_store(self.bot).delete_case(ctx.guild.id, number)
        if not removed:
            return await ctx.respond(view=ui.err(f"Case `#{number}` not found."), ephemeral=True)
        await ctx.respond(view=ui.ok(f"Deleted Case `#{number}`."))

    # --- Moderation actions ---

    @bridge.bridge_command(aliases=["b"], description="Ban a member (requires confirmation challenge).")
    @bridge.bridge_option("member", discord.Member, description="Member to ban")
    @bridge.bridge_option("reason", str, description="Reason", required=False, default="No reason provided")
    @bridge.bridge_option("proof", discord.Attachment, description="Optional proof image/file", required=False, default=None)
    @bridge.guild_only()
    @bridge.has_permissions(ban_members=True)
    async def ban(
        self,
        ctx: bridge.BridgeContext,
        member: discord.Member,
        *,
        reason: str = "No reason provided",
        proof: discord.Attachment | None = None,
    ):
        if err := _check_target(ctx, member):
            return await ctx.respond(view=ui.err(err), ephemeral=True)

        preloaded = await extract_prefix_attachments(getattr(ctx, "message", None), proof)

        async def _confirm(interaction: discord.Interaction) -> None:
            await interaction.response.defer()
            dm_sent = await notify_target_dm(
                member,
                ctx.guild,
                action="ban",
                moderator=ctx.author,
                reason=reason,
                attachments=preloaded,
                timeout_seconds=1.5,
            )
            await member.ban(reason=f"{ctx.author}: {reason}")
            case = await self._record_case(
                ctx,
                "ban",
                member.id,
                reason,
                attachments=preloaded,
                dm_sent=dm_sent,
            )
            await interaction.edit_original_response(
                view=ui.ok(f"Banned {member.mention} (`Case #{case.case_id}`) · `{reason}`")
            )

        view = BanConfirmView(
            author_id=ctx.author.id,
            target=member,
            reason=reason,
            on_confirm=_confirm,
        )
        res = await ctx.respond(view=view)
        if hasattr(res, "original_response"):
            view.source_message = await res.original_response()
        elif isinstance(res, discord.Message):
            view.source_message = res

    @bridge.bridge_command(aliases=["forceban", "fb"], description="Force-ban a user immediately without confirmation.")
    @bridge.bridge_option("user", discord.User, description="Member or user ID to force-ban")
    @bridge.bridge_option("reason", str, description="Reason", required=False, default="No reason provided")
    @bridge.bridge_option("proof", discord.Attachment, description="Optional proof image/file", required=False, default=None)
    @bridge.guild_only()
    @bridge.has_permissions(ban_members=True)
    async def fban(
        self,
        ctx: bridge.BridgeContext,
        user: discord.User,
        *,
        reason: str = "No reason provided",
        proof: discord.Attachment | None = None,
    ):
        member = ctx.guild.get_member(user.id)
        if member is not None:
            if err := _check_target(ctx, member):
                return await ctx.respond(view=ui.err(err), ephemeral=True)
        elif user.id == ctx.author.id:
            return await ctx.respond(view=ui.err("You can't ban yourself."), ephemeral=True)
        elif user.id == ctx.bot.user.id:
            return await ctx.respond(view=ui.err("I can't ban myself."), ephemeral=True)

        if isinstance(ctx, bridge.BridgeApplicationContext):
            await ctx.defer()

        attachments = await extract_prefix_attachments(getattr(ctx, "message", None), proof)
        dm_sent: bool | None = None
        if member is not None:
            # Strict 1s timeout so emergency force-bans never stall
            dm_sent = await notify_target_dm(
                member,
                ctx.guild,
                action="ban",
                moderator=ctx.author,
                reason=reason,
                attachments=attachments,
                timeout_seconds=1.0,
            )

        await ctx.guild.ban(user, reason=f"{ctx.author}: {reason}")
        case = await self._record_case(
            ctx,
            "ban",
            user.id,
            reason,
            attachments=attachments,
            dm_sent=dm_sent,
        )
        await ctx.respond(view=ui.ok(f"Force-banned {user.mention} (`Case #{case.case_id}`) · `{reason}`"))

    @bridge.bridge_command(aliases=["ub"], description="Unban a user by ID or name.")
    @bridge.bridge_option("user", str, description="User ID or username to unban")
    @bridge.bridge_option("reason", str, description="Reason", required=False, default="No reason provided")
    @bridge.guild_only()
    @bridge.has_permissions(ban_members=True)
    async def unban(
        self,
        ctx: bridge.BridgeContext,
        user: str,
        *,
        reason: str = "No reason provided",
    ):
        clean_id = user.strip().strip("<@!>")
        target_obj: discord.abc.Snowflake | None = None

        if clean_id.isdigit():
            target_obj = discord.Object(id=int(clean_id))
        else:
            bans = [entry.user async for entry in ctx.guild.bans(limit=500)]
            target_obj = smart_match(
                user,
                bans,
                keys=lambda u: [u.name, u.display_name, u.global_name or ""],
                display=lambda u: f"`@{u.name}` (`{u.id}`)",
                kind="banned user",
            )
            if target_obj is None:
                return await ctx.respond(
                    view=ui.err(f"No banned user matched `{user}`."),
                    ephemeral=True,
                )

        uid = target_obj.id
        await ctx.guild.unban(target_obj, reason=f"{ctx.author}: {reason}")
        case = await self._record_case(ctx, "unban", uid, reason)
        await ctx.respond(view=ui.ok(f"Unbanned <@{uid}> (`Case #{case.case_id}`)."))

    @bridge.bridge_command(aliases=["k"], description="Kick a member from the server.")
    @bridge.bridge_option("member", discord.Member, description="Member to kick")
    @bridge.bridge_option("reason", str, description="Reason", required=False, default="No reason provided")
    @bridge.bridge_option("proof", discord.Attachment, description="Optional proof image/file", required=False, default=None)
    @bridge.guild_only()
    @bridge.has_permissions(kick_members=True)
    async def kick(
        self,
        ctx: bridge.BridgeContext,
        member: discord.Member,
        *,
        reason: str = "No reason provided",
        proof: discord.Attachment | None = None,
    ):
        if err := _check_target(ctx, member):
            return await ctx.respond(view=ui.err(err), ephemeral=True)

        if isinstance(ctx, bridge.BridgeApplicationContext):
            await ctx.defer()

        attachments = await extract_prefix_attachments(getattr(ctx, "message", None), proof)
        dm_sent = await notify_target_dm(
            member,
            ctx.guild,
            action="kick",
            moderator=ctx.author,
            reason=reason,
            attachments=attachments,
            timeout_seconds=1.5,
        )
        await member.kick(reason=f"{ctx.author}: {reason}")
        case = await self._record_case(
            ctx,
            "kick",
            member.id,
            reason,
            attachments=attachments,
            dm_sent=dm_sent,
        )
        await ctx.respond(view=ui.ok(f"Kicked {member.mention} (`Case #{case.case_id}`) · `{reason}`"))

    @bridge.bridge_command(aliases=["mute", "to"], description="Timeout a member (default 5m, e.g. 10d20m4s).")
    @bridge.bridge_option("member", discord.Member, description="Member to timeout")
    @bridge.bridge_option(
        "duration",
        str,
        description="Duration (default 5m, e.g. 10d20m4s, 2h)",
        required=False,
        default="5m",
    )
    @bridge.bridge_option("reason", str, description="Reason", required=False, default="No reason provided")
    @bridge.bridge_option("proof", discord.Attachment, description="Optional proof image/file", required=False, default=None)
    @bridge.guild_only()
    @bridge.has_permissions(moderate_members=True)
    async def timeout(
        self,
        ctx: bridge.BridgeContext,
        member: discord.Member,
        duration: str = "5m",
        *,
        reason: str = "No reason provided",
        proof: discord.Attachment | None = None,
    ):
        if err := _check_target(ctx, member):
            return await ctx.respond(view=ui.err(err), ephemeral=True)

        is_slash = isinstance(ctx, bridge.BridgeApplicationContext)
        try:
            delta = parse_duration(duration, min_seconds=5, max_seconds=MAX_TIMEOUT_SECONDS)
        except ValueError as err:
            # In prefix mode, if the token after member has no digits (e.g. `,timeout aiko spamming`),
            # treat it as the reason with default 5m timeout
            if not is_slash and not any(ch.isdigit() for ch in duration):
                reason = f"{duration} {reason}".strip() if reason != "No reason provided" else duration
                delta = parse_duration("5m", min_seconds=5, max_seconds=MAX_TIMEOUT_SECONDS)
            else:
                return await ctx.respond(view=ui.err(str(err)), ephemeral=True)

        pretty = format_duration(delta)
        if is_slash:
            await ctx.defer()
        attachments = await extract_prefix_attachments(getattr(ctx, "message", None), proof)
        await member.timeout_for(delta, reason=f"{ctx.author}: {reason}")
        dm_sent = await notify_target_dm(
            member,
            ctx.guild,
            action="timeout",
            moderator=ctx.author,
            reason=reason,
            duration=pretty,
            attachments=attachments,
            timeout_seconds=2.0,
        )
        case = await self._record_case(
            ctx,
            "timeout",
            member.id,
            reason,
            duration=pretty,
            attachments=attachments,
            dm_sent=dm_sent,
        )
        await ctx.respond(
            view=ui.ok(f"Timed out {member.mention} for `{pretty}` (`Case #{case.case_id}`) · `{reason}`")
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
        dm_sent = await notify_target_dm(
            member,
            ctx.guild,
            action="untimeout",
            moderator=ctx.author,
            reason=reason,
            timeout_seconds=2.0,
        )
        case = await self._record_case(ctx, "untimeout", member.id, reason, dm_sent=dm_sent)
        await ctx.respond(view=ui.ok(f"Removed timeout from {member.mention} (`Case #{case.case_id}`)."))

    @bridge.bridge_command(
        aliases=["clear", "prune"],
        description='Bulk delete messages (e.g. 20 bots, 20 "word", 20 @user links).',
    )
    @bridge.bridge_option("amount", int, description="Number of messages to delete (1–100)")
    @bridge.bridge_option(
        "filter",
        str,
        description='Filter: bots, humans, links, invites, images, files, embeds, mentions, @user, "word"',
        required=False,
        default=None,
        autocomplete=_autocomplete_purge,
    )
    @bridge.bridge_option(
        "member",
        discord.Member,
        description="Only delete messages from this member",
        required=False,
        default=None,
    )
    @bridge.bridge_option(
        "contains",
        str,
        description="Only delete messages containing this text",
        required=False,
        default=None,
    )
    @bridge.guild_only()
    @bridge.has_permissions(manage_messages=True)
    async def purge(
        self,
        ctx: bridge.BridgeContext,
        amount: int,
        *,
        filter: str | None = None,
        member: discord.Member | None = None,
        contains: str | None = None,
    ):
        if not 1 <= amount <= 100:
            return await ctx.respond(
                view=ui.err("Amount must be between `1` and `100`."),
                ephemeral=True,
            )

        predicates, labels, target_member, include_pinned = await _build_purge_predicate(
            ctx,
            raw_filter=filter,
            member=member,
            contains=contains,
        )

        is_slash = isinstance(ctx, bridge.BridgeApplicationContext)
        preloaded: list[ProofAttachment] = []
        if is_slash:
            await ctx.defer(ephemeral=True)
        else:
            preloaded = await extract_prefix_attachments(getattr(ctx, "message", None))
            try:
                await ctx.message.delete()
            except discord.HTTPException:
                pass

        matched = 0

        def _check(m: discord.Message) -> bool:
            nonlocal matched
            if matched >= amount:
                return False
            if m.pinned and not include_pinned:
                return False
            if predicates and not all(fn(m) for fn in predicates):
                return False
            matched += 1
            return True

        scan_limit = min(amount * 5, 500) if predicates else amount
        deleted = await ctx.channel.purge(limit=scan_limit, check=_check)
        filter_str = f" ({', '.join(labels)})" if labels else ""

        case = await self._record_case(
            ctx,
            "purge",
            target_member.id if target_member else None,
            f"Purged {len(deleted)} message(s) in #{ctx.channel.name}{filter_str}",
            attachments=preloaded,
        )

        summary = ui.ok(f"Deleted `{len(deleted)}` message(s){filter_str} (`Case #{case.case_id}`).")
        if is_slash:
            await ctx.respond(view=summary, ephemeral=True)
        else:
            msg = await ctx.channel.send(view=summary)
            await msg.delete(delay=4)

    @bridge.bridge_command(aliases=["w"], description="Warn a member.")
    @bridge.bridge_option("member", discord.Member, description="Member to warn")
    @bridge.bridge_option("reason", str, description="Warning reason")
    @bridge.bridge_option("proof", discord.Attachment, description="Optional proof image/file", required=False, default=None)
    @bridge.guild_only()
    @bridge.has_permissions(moderate_members=True)
    async def warn(
        self,
        ctx: bridge.BridgeContext,
        member: discord.Member,
        *,
        reason: str,
        proof: discord.Attachment | None = None,
    ):
        if err := _check_target(ctx, member):
            return await ctx.respond(view=ui.err(err), ephemeral=True)

        if isinstance(ctx, bridge.BridgeApplicationContext):
            await ctx.defer()

        attachments = await extract_prefix_attachments(getattr(ctx, "message", None), proof)
        store = get_mod_store(self.bot)
        rec = store.add_warning(ctx.guild.id, member.id, ctx.author.id, reason.strip())
        total = len(store.list_warnings(ctx.guild.id, member.id))
        dm_sent = await notify_target_dm(
            member,
            ctx.guild,
            action="warn",
            moderator=ctx.author,
            reason=rec.reason,
            attachments=attachments,
            timeout_seconds=2.0,
        )
        case = await self._record_case(
            ctx,
            "warn",
            member.id,
            rec.reason,
            attachments=attachments,
            dm_sent=dm_sent,
        )

        await ctx.respond(
            view=ui.warn(
                f"Warned {member.mention} (`Case #{case.case_id}` · warn `#{rec.warn_id}` · total `{total}`) · {rec.reason}"
            )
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
                f"Warnings · {member.display_name} ({len(warns)})",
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

    # --- Channel controls ---

    @bridge.bridge_command(aliases=["sm", "slow"], description="Set channel slowmode (e.g. 10s, 1m30s, off).")
    @bridge.bridge_option("duration", str, description="Duration up to 6h, or 'off'/'0' to disable")
    @bridge.bridge_option("channel", discord.TextChannel, description="Target channel", required=False, default=None)
    @bridge.guild_only()
    @bridge.has_permissions(manage_channels=True)
    async def slowmode(
        self,
        ctx: bridge.BridgeContext,
        duration: str,
        channel: discord.TextChannel | None = None,
    ):
        target = channel or ctx.channel
        if not isinstance(target, discord.TextChannel):
            return await ctx.respond(view=ui.err("Slowmode only works on text channels."), ephemeral=True)

        low = duration.strip().lower()
        if low in ("0", "0s", "off", "disable", "none", "clear"):
            seconds = 0
            pretty = "off"
        else:
            try:
                delta = parse_duration(duration, min_seconds=1, max_seconds=MAX_SLOWMODE_SECONDS)
            except ValueError as err:
                return await ctx.respond(view=ui.err(str(err)), ephemeral=True)
            seconds = int(delta.total_seconds())
            pretty = format_duration(delta)

        await target.edit(slowmode_delay=seconds, reason=f"Slowmode set by {ctx.author}")
        case = await self._record_case(
            ctx,
            "slowmode",
            None,
            f"Slowmode set to {pretty} in #{target.name}",
            duration=pretty if seconds else None,
        )
        if seconds == 0:
            await ctx.respond(view=ui.ok(f"Disabled slowmode in {target.mention} (`Case #{case.case_id}`)."))
        else:
            await ctx.respond(
                view=ui.ok(f"Set slowmode in {target.mention} to `{pretty}` (`Case #{case.case_id}`).")
            )

    @bridge.bridge_command(aliases=["lockdown"], description="Lock a channel so @everyone cannot send messages.")
    @bridge.bridge_option("channel", discord.TextChannel, description="Channel to lock", required=False, default=None)
    @bridge.bridge_option("reason", str, description="Reason", required=False, default="No reason provided")
    @bridge.guild_only()
    @bridge.has_permissions(manage_channels=True)
    async def lock(
        self,
        ctx: bridge.BridgeContext,
        channel: discord.TextChannel | None = None,
        *,
        reason: str = "No reason provided",
    ):
        target = channel or ctx.channel
        if not isinstance(target, discord.TextChannel):
            return await ctx.respond(view=ui.err("Can only lock text channels."), ephemeral=True)

        overwrite = target.overwrites_for(ctx.guild.default_role)
        overwrite.send_messages = False
        await target.set_permissions(ctx.guild.default_role, overwrite=overwrite, reason=f"{ctx.author}: {reason}")
        case = await self._record_case(ctx, "lock", None, f"Locked #{target.name} · {reason}")
        await ctx.respond(view=ui.ok(f"Locked {target.mention} (`Case #{case.case_id}`) · `{reason}`"))

    @bridge.bridge_command(aliases=["unlockdown"], description="Unlock a locked channel.")
    @bridge.bridge_option("channel", discord.TextChannel, description="Channel to unlock", required=False, default=None)
    @bridge.bridge_option("reason", str, description="Reason", required=False, default="No reason provided")
    @bridge.guild_only()
    @bridge.has_permissions(manage_channels=True)
    async def unlock(
        self,
        ctx: bridge.BridgeContext,
        channel: discord.TextChannel | None = None,
        *,
        reason: str = "No reason provided",
    ):
        target = channel or ctx.channel
        if not isinstance(target, discord.TextChannel):
            return await ctx.respond(view=ui.err("Can only unlock text channels."), ephemeral=True)

        overwrite = target.overwrites_for(ctx.guild.default_role)
        overwrite.send_messages = None
        await target.set_permissions(ctx.guild.default_role, overwrite=overwrite, reason=f"{ctx.author}: {reason}")
        case = await self._record_case(ctx, "unlock", None, f"Unlocked #{target.name} · {reason}")
        await ctx.respond(view=ui.ok(f"Unlocked {target.mention} (`Case #{case.case_id}`) · `{reason}`"))


def setup(bot):
    bot.add_cog(Moderation(bot))
