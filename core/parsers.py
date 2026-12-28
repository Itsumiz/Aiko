import re
from collections.abc import Callable, Iterable
from difflib import SequenceMatcher
from typing import TypeVar

import discord
from discord.ext import commands
from discord.ext.bridge import core as bridge_core
from discord.ext.commands import converter as cmd_converter

T = TypeVar("T")

_MENTION_RE = re.compile(r"^<(@!?|@&|#)(\d+)>$")
_SEP_RE = re.compile(r"[\s_\-]+")


def _norm(text: str) -> str:
    return _SEP_RE.sub("", text.strip().lower())


def _extract_id(argument: str) -> int | None:
    raw = argument.strip()
    if raw.isdigit():
        return int(raw)
    match = _MENTION_RE.match(raw)
    return int(match.group(2)) if match else None


def smart_match(
    query: str,
    candidates: Iterable[T],
    *,
    keys: Callable[[T], list[str]],
    display: Callable[[T], str],
    kind: str,
) -> T | None:
    """Resolve a query against candidates using exact, prefix, substring, and fuzzy scoring."""
    raw = query.strip().lstrip("@#")
    q = raw.lower()
    qn = _norm(raw)
    if not q:
        return None

    pool: list[tuple[T, list[str], list[str]]] = []
    for item in candidates:
        names = [k.lower() for k in keys(item) if k]
        norms = [_norm(k) for k in names]
        if names:
            pool.append((item, names, norms))

    if not pool:
        return None

    # 1. Exact case-insensitive match (or normalized separator-insensitive exact match)
    exact = [item for item, names, norms in pool if q in names or (qn and qn in norms)]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        # Prefer exact primary key (e.g. username)
        primary = [item for item, names, _ in pool if item in exact and names[0] == q]
        if len(primary) == 1:
            return primary[0]
        opts = ", ".join(display(x) for x in exact[:4])
        raise commands.BadArgument(f"Multiple {kind}s match `{query}`: {opts}")

    # 2. Starts-with match (raw or normalized, e.g. 'modlog' -> 'mod-logs')
    starts = [
        item
        for item, names, norms in pool
        if any(n.startswith(q) for n in names) or (qn and any(n.startswith(qn) for n in norms))
    ]
    if len(starts) == 1:
        return starts[0]

    # 3. Substring match (min 2 chars)
    if len(qn) >= 2:
        contains = [
            item
            for item, names, norms in pool
            if any(q in n for n in names) or any(qn in n for n in norms)
        ]
        if len(contains) == 1:
            return contains[0]

    # 4. High-confidence fuzzy match (min 3 chars)
    if len(qn) >= 3:
        scored: list[tuple[float, T]] = []
        for item, names, norms in pool:
            best = max(
                max((SequenceMatcher(None, q, n).ratio() for n in names), default=0.0),
                max((SequenceMatcher(None, qn, n).ratio() for n in norms), default=0.0),
            )
            scored.append((best, item))

        scored.sort(key=lambda pair: pair[0], reverse=True)
        top_score, top_item = scored[0]
        second_score = scored[1][0] if len(scored) > 1 else 0.0

        if top_score >= 0.72 and (len(scored) == 1 or top_score - second_score >= 0.12):
            return top_item

        if top_score >= 0.65:
            close = [item for score, item in scored[:4] if top_score - score < 0.12]
            if len(close) > 1:
                opts = ", ".join(display(x) for x in close)
                raise commands.BadArgument(f"Ambiguous {kind} `{query}` — did you mean {opts}?")

    if len(starts) > 1:
        opts = ", ".join(display(x) for x in starts[:4])
        raise commands.BadArgument(f"Ambiguous {kind} `{query}` — did you mean {opts}?")

    return None


class SmartMember(commands.Converter):
    async def convert(self, ctx: commands.Context, argument: str) -> discord.Member:
        if not ctx.guild:
            raise commands.NoPrivateMessage()

        uid = _extract_id(argument)
        if uid is not None:
            member = ctx.guild.get_member(uid)
            if member is None:
                try:
                    member = await ctx.guild.fetch_member(uid)
                except discord.HTTPException:
                    member = None
            if member:
                return member

        found = smart_match(
            argument,
            ctx.guild.members,
            keys=lambda m: [m.name, m.display_name, m.global_name or "", m.nick or ""],
            display=lambda m: f"`{m.display_name}` (`@{m.name}`)",
            kind="member",
        )
        if found:
            return found
        raise commands.MemberNotFound(argument)


class SmartUser(commands.Converter):
    async def convert(self, ctx: commands.Context, argument: str) -> discord.User | discord.Member:
        uid = _extract_id(argument)
        if uid is not None:
            user = (ctx.guild.get_member(uid) if ctx.guild else None) or ctx.bot.get_user(uid)
            if user is None:
                try:
                    user = await ctx.bot.fetch_user(uid)
                except discord.HTTPException:
                    user = None
            if user:
                return user

        if ctx.guild:
            found = smart_match(
                argument,
                ctx.guild.members,
                keys=lambda m: [m.name, m.display_name, m.global_name or "", m.nick or ""],
                display=lambda m: f"`{m.display_name}` (`@{m.name}`)",
                kind="user",
            )
            if found:
                return found

        found = smart_match(
            argument,
            ctx.bot.users,
            keys=lambda u: [u.name, u.display_name, u.global_name or ""],
            display=lambda u: f"`@{u.name}`",
            kind="user",
        )
        if found:
            return found
        raise commands.UserNotFound(argument)


class SmartRole(commands.Converter):
    async def convert(self, ctx: commands.Context, argument: str) -> discord.Role:
        if not ctx.guild:
            raise commands.NoPrivateMessage()

        rid = _extract_id(argument)
        if rid is not None:
            role = ctx.guild.get_role(rid)
            if role:
                return role

        roles = [r for r in ctx.guild.roles if not r.is_default()]
        found = smart_match(
            argument,
            roles,
            keys=lambda r: [r.name],
            display=lambda r: f"`@{r.name}`",
            kind="role",
        )
        if found:
            return found
        raise commands.RoleNotFound(argument)


def _make_channel_converter(channel_cls: type[T], label: str) -> type[commands.Converter]:
    class _SmartChannel(commands.Converter):
        async def convert(self, ctx: commands.Context, argument: str) -> T:
            if not ctx.guild:
                raise commands.NoPrivateMessage()

            cid = _extract_id(argument)
            if cid is not None:
                ch = ctx.guild.get_channel(cid)
                if isinstance(ch, channel_cls):
                    return ch

            pool = [ch for ch in ctx.guild.channels if isinstance(ch, channel_cls)]
            found = smart_match(
                argument,
                pool,
                keys=lambda c: [c.name],
                display=lambda c: f"`#{c.name}`",
                kind=label,
            )
            if found:
                return found
            raise commands.ChannelNotFound(argument)

    _SmartChannel.__name__ = f"Smart{channel_cls.__name__}"
    return _SmartChannel


SmartTextChannel = _make_channel_converter(discord.TextChannel, "channel")
SmartVoiceChannel = _make_channel_converter(discord.VoiceChannel, "voice channel")
SmartCategoryChannel = _make_channel_converter(discord.CategoryChannel, "category")
SmartGuildChannel = _make_channel_converter(discord.abc.GuildChannel, "channel")


class SmartBoolean(commands.Converter):
    _TRUE = frozenset({"yes", "y", "true", "t", "1", "on", "enable", "enabled"})
    _FALSE = frozenset({"no", "n", "false", "f", "0", "off", "disable", "disabled"})

    async def convert(self, ctx: commands.Context, argument: str) -> bool:
        low = argument.strip().lower()
        if low in self._TRUE:
            return True
        if low in self._FALSE:
            return False
        raise commands.BadArgument(f"Expected `yes`/`no` or `on`/`off`, got `{argument}`.")


def install() -> None:
    """Register smart fuzzy converters globally for all bridge and prefix commands."""
    bridge_core.BRIDGE_CONVERTER_MAPPING.update(
        {
            discord.Member: SmartMember,
            discord.User: SmartUser,
            discord.Role: SmartRole,
            discord.TextChannel: SmartTextChannel,
            discord.VoiceChannel: SmartVoiceChannel,
            discord.CategoryChannel: SmartCategoryChannel,
            discord.abc.GuildChannel: SmartGuildChannel,
            discord.SlashCommandOptionType.user: SmartUser,
            discord.SlashCommandOptionType.role: SmartRole,
            discord.SlashCommandOptionType.channel: SmartGuildChannel,
            discord.SlashCommandOptionType.boolean: SmartBoolean,
        }
    )
    cmd_converter.CONVERTER_MAPPING.update(
        {
            discord.Member: SmartMember,
            discord.User: SmartUser,
            discord.Role: SmartRole,
            discord.TextChannel: SmartTextChannel,
            discord.VoiceChannel: SmartVoiceChannel,
            discord.CategoryChannel: SmartCategoryChannel,
            discord.abc.GuildChannel: SmartGuildChannel,
        }
    )
