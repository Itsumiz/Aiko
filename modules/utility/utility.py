import random
import re
from collections import OrderedDict, deque
from dataclasses import dataclass
from datetime import UTC, datetime

import discord
from discord.ext import bridge, commands

from core import emoji, ui
from modules.utility import _cards

_DICE_RE = re.compile(r"^(\d*)d(\d+)([+-]\d+)?$", re.I)
MAX_SNIPE_CHANNELS = 250
MAX_SNIPE_CHARS = 1800


@dataclass(slots=True)
class SnipedMessage:
    author_name: str
    author_display: str
    author_id: int
    author_avatar: str
    content: str
    attachments: list[tuple[str, str]]
    deleted_at: int


class Utility(commands.Cog):
    emoji = "🔧"
    category = "Utility"

    def __init__(self, bot):
        self.bot = bot
        self._snipes: OrderedDict[int, deque[SnipedMessage]] = OrderedDict()

    def _resolve_target(
        self,
        ctx: bridge.BridgeContext | discord.ApplicationContext,
        user: discord.abc.User | None,
    ) -> discord.abc.User:
        target = user or ctx.author
        guild = getattr(ctx, "guild", None)
        if guild and not isinstance(target, discord.Member):
            member = guild.get_member(target.id)
            if member is not None:
                return member
        return target

    async def _fetch_profile(self, user_id: int) -> discord.User | None:
        try:
            return await self.bot.fetch_user(user_id)
        except discord.HTTPException:
            return None

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel):
        self._snipes.pop(channel.id, None)

    @commands.Cog.listener()
    async def on_message_delete(self, message: discord.Message):
        if not message.guild or message.author.bot:
            return
        if not message.content and not message.attachments:
            return

        cid = message.channel.id
        bucket = self._snipes.get(cid)
        if bucket is None:
            bucket = deque(maxlen=10)
            self._snipes[cid] = bucket
            if len(self._snipes) > MAX_SNIPE_CHANNELS:
                self._snipes.popitem(last=False)
        else:
            self._snipes.move_to_end(cid)

        bucket.appendleft(
            SnipedMessage(
                author_name=message.author.name,
                author_display=message.author.display_name,
                author_id=message.author.id,
                author_avatar=message.author.display_avatar.url,
                content=message.content or "",
                attachments=[(a.filename, a.url) for a in message.attachments[:4]],
                deleted_at=int(datetime.now(UTC).timestamp()),
            )
        )

    # ── User-Installable Hybrid Commands ────────────────────────────────────

    @bridge.bridge_command(
        aliases=["av", "pfp"],
        description="Show a user's full-size avatar with download links.",
        **ui.USER_INSTALL,
    )
    @bridge.bridge_option(
        "user",
        discord.User,
        description="User to view (defaults to you)",
        required=False,
        default=None,
    )
    @bridge.bridge_option(
        "private",
        bool,
        description="Only show to you (slash only)",
        required=False,
        default=False,
    )
    async def avatar(
        self,
        ctx: bridge.BridgeContext,
        user: discord.User | None = None,
        private: bool = False,
    ):
        target = self._resolve_target(ctx, user)
        await ctx.respond(view=_cards.build_avatar_view(target), ephemeral=private)

    @bridge.bridge_command(
        aliases=["bn"],
        description="Show a user's profile banner and accent color.",
        **ui.USER_INSTALL,
    )
    @bridge.bridge_option(
        "user",
        discord.User,
        description="User to view (defaults to you)",
        required=False,
        default=None,
    )
    @bridge.bridge_option(
        "private",
        bool,
        description="Only show to you (slash only)",
        required=False,
        default=False,
    )
    async def banner(
        self,
        ctx: bridge.BridgeContext,
        user: discord.User | None = None,
        private: bool = False,
    ):
        target = self._resolve_target(ctx, user)
        fetched = await self._fetch_profile(target.id)
        await ctx.respond(view=_cards.build_banner_view(target, fetched), ephemeral=private)

    @bridge.bridge_command(
        aliases=["ui", "whois", "u"],
        description="Show detailed profile info about a user.",
        **ui.USER_INSTALL,
    )
    @bridge.bridge_option(
        "user",
        discord.User,
        description="User to inspect (defaults to you)",
        required=False,
        default=None,
    )
    @bridge.bridge_option(
        "private",
        bool,
        description="Only show to you (slash only)",
        required=False,
        default=False,
    )
    async def userinfo(
        self,
        ctx: bridge.BridgeContext,
        user: discord.User | None = None,
        private: bool = False,
    ):
        target = self._resolve_target(ctx, user)
        fetched = await self._fetch_profile(target.id)
        await ctx.respond(
            view=_cards.build_userinfo_view(target, fetched, getattr(ctx, "guild", None)),
            ephemeral=private,
        )

    @bridge.bridge_command(
        aliases=["q"],
        description="Turn text or a replied message into a clean quote card.",
        **ui.USER_INSTALL,
    )
    @bridge.bridge_option(
        "text",
        str,
        description="Quote text (or reply to a message with prefix)",
        required=False,
        default=None,
    )
    @bridge.bridge_option(
        "author",
        discord.User,
        description="Who said it (defaults to you)",
        required=False,
        default=None,
    )
    async def quote(
        self,
        ctx: bridge.BridgeContext,
        *,
        text: str | None = None,
        author: discord.User | None = None,
    ):
        # Support prefix reply-to-quote cleanly: reply to any message with `,quote`
        if not text and ctx.is_prefix and ctx.message and ctx.message.reference:
            ref = ctx.message.reference.resolved
            if isinstance(ref, discord.Message):
                return await ctx.respond(
                    view=_cards.build_quote_view(
                        content=ref.content,
                        author=ref.author,
                        created_at=ref.created_at,
                        attachments=list(ref.attachments),
                        stickers=list(ref.stickers),
                        jump_url=ref.jump_url,
                    )
                )

        if not text:
            return await ctx.respond(
                view=ui.warn("Pass text to quote, reply to a message, or right-click a message → **Apps → Quote**."),
                ephemeral=True,
            )

        target = self._resolve_target(ctx, author)
        await ctx.respond(
            view=_cards.build_quote_view(
                content=text,
                author=target,
                created_at=datetime.now(UTC),
            )
        )

    @bridge.bridge_command(
        aliases=["ts", "time"],
        description="Generate copyable Discord timestamps from relative or absolute times.",
        **ui.USER_INSTALL,
    )
    @bridge.bridge_option(
        "when",
        str,
        description="e.g. 2h30m, in 10m, tomorrow 8pm, 2026-12-31 23:59 (defaults to now)",
        required=False,
        default=None,
    )
    @bridge.bridge_option(
        "private",
        bool,
        description="Only show to you (defaults to true in slash)",
        required=False,
        default=True,
    )
    async def timestamp(
        self,
        ctx: bridge.BridgeContext,
        *,
        when: str | None = None,
        private: bool = True,
    ):
        try:
            ts = _cards.parse_timestamp_input(when)
        except ValueError as err:
            return await ctx.respond(view=ui.err(str(err)), ephemeral=True)

        show_post = bool(private and not ctx.is_prefix)
        await ctx.respond(
            view=_cards.TimestampView(ts, show_post=show_post),
            ephemeral=private,
        )

    @bridge.bridge_command(
        aliases=["sf", "id"],
        description="Decode a Discord snowflake ID into its exact creation time.",
        **ui.USER_INSTALL,
    )
    @bridge.bridge_option(
        "snowflake_id",
        str,
        description="Any Discord ID, mention, or custom emoji",
    )
    @bridge.bridge_option(
        "private",
        bool,
        description="Only show to you (slash only)",
        required=False,
        default=False,
    )
    async def snowflake(
        self,
        ctx: bridge.BridgeContext,
        snowflake_id: str,
        private: bool = False,
    ):
        try:
            sf = _cards.parse_snowflake(snowflake_id)
        except ValueError as err:
            return await ctx.respond(view=ui.err(str(err)), ephemeral=True)

        await ctx.respond(view=_cards.build_snowflake_view(sf), ephemeral=private)

    @bridge.bridge_command(
        aliases=["colour", "hex"],
        description="Preview a hex/RGB color (or roll a random one).",
        **ui.USER_INSTALL,
    )
    @bridge.bridge_option(
        "value",
        str,
        description="Hex or rgb(...) value (blank for random)",
        required=False,
        default=None,
    )
    @bridge.bridge_option(
        "private",
        bool,
        description="Only show to you (slash only)",
        required=False,
        default=False,
    )
    async def color(
        self,
        ctx: bridge.BridgeContext,
        value: str | None = None,
        private: bool = False,
    ):
        try:
            col = _cards.parse_color(value)
        except ValueError as err:
            return await ctx.respond(view=ui.err(str(err)), ephemeral=True)

        await ctx.respond(
            view=_cards.ColorView(col, owner_id=ctx.author.id),
            ephemeral=private,
        )

    @bridge.bridge_command(
        aliases=["dice"],
        description="Roll dice using standard notation (e.g. 2d20+5, d100).",
        **ui.USER_INSTALL,
    )
    @bridge.bridge_option(
        "dice",
        str,
        description="Dice notation like 2d6, d20+3 (defaults to 1d6)",
        required=False,
        default="1d6",
    )
    async def roll(self, ctx: bridge.BridgeContext, dice: str = "1d6"):
        m = _DICE_RE.match(dice.strip().replace(" ", ""))
        if not m:
            return await ctx.respond(
                view=ui.err(f"Invalid dice `{dice}` — try `1d6`, `2d20+5`, or `d100`."),
                ephemeral=True,
            )

        count = int(m.group(1) or 1)
        sides = int(m.group(2))
        mod = int(m.group(3) or 0)
        if not (1 <= count <= 50) or not (2 <= sides <= 10000):
            return await ctx.respond(
                view=ui.err("Use `1–50` dice with `2–10000` sides."),
                ephemeral=True,
            )

        rolls = [random.randint(1, sides) for _ in range(count)]
        total = sum(rolls) + mod
        mod_str = f" `{mod:+d}`" if mod else ""
        detail = ", ".join(str(r) for r in rolls)
        if count > 1 or mod:
            body = f"**`{total}`** ({detail}){mod_str}"
        else:
            body = f"**`{total}`**"

        await ctx.respond(
            view=ui.notice(f"{emoji.get('dice')} Rolled `{dice.strip()}` → {body}")
        )

    @bridge.bridge_command(
        aliases=["pick"],
        description="Pick randomly from comma or | separated choices.",
        **ui.USER_INSTALL,
    )
    @bridge.bridge_option(
        "options",
        str,
        description="Choices separated by , or | (e.g. pizza, ramen, sushi)",
    )
    async def choose(self, ctx: bridge.BridgeContext, *, options: str):
        sep = "|" if "|" in options else ","
        choices = [c.strip() for c in options.split(sep) if c.strip()]
        if len(choices) < 2:
            return await ctx.respond(
                view=ui.err("Give at least 2 choices separated by `,` or `|`."),
                ephemeral=True,
            )
        if len(choices) > 25:
            return await ctx.respond(
                view=ui.err("Keep it to 25 choices or fewer."),
                ephemeral=True,
            )
        picked = random.choice(choices)
        await ctx.respond(
            view=ui.notice(f"{emoji.get('dice')} **{picked}**\n-# from {len(choices)} choices")
        )

    # ── Guild-Only Hybrid Commands ──────────────────────────────────────────

    @bridge.bridge_command(
        aliases=["si", "server"],
        description="Show detailed info about this server.",
    )
    @bridge.guild_only()
    async def serverinfo(self, ctx: bridge.BridgeContext):
        g = ctx.guild
        created = discord.utils.format_dt(g.created_at, style="R")
        bots = sum(1 for m in g.members if m.bot)
        humans = g.member_count - bots if g.member_count else len(g.members) - bots
        text_ch = len(g.text_channels)
        voice_ch = len(g.voice_channels)
        roles = max(0, len(g.roles) - 1)

        header = discord.ui.TextDisplay(
            f"### {emoji.get('server')} {g.name}\n"
            f"Owner <@{g.owner_id}> · Created {created}\n"
            f"-# ID {g.id}"
        )
        top: discord.ui.ViewItem = (
            discord.ui.Section(header, accessory=discord.ui.Thumbnail(g.icon.url))
            if g.icon
            else header
        )

        view = discord.ui.DesignerView(
            discord.ui.Container(
                top,
                discord.ui.Separator(),
                discord.ui.TextDisplay(
                    f"**Members** `{humans}` humans · `{bots}` bots\n"
                    f"**Channels** `{text_ch}` text · `{voice_ch}` voice\n"
                    f"**Roles** `{roles}` · **Boosts** `Tier {g.premium_tier}` (`{g.premium_subscription_count}`)"
                ),
                color=ui.ACCENT,
            )
        )
        await ctx.respond(view=view)

    @bridge.bridge_command(
        aliases=["s"],
        description="View recently deleted messages in this channel.",
    )
    @bridge.bridge_option(
        "index",
        int,
        description="Which deleted message (1 = most recent, up to 10)",
        required=False,
        default=1,
    )
    @bridge.guild_only()
    @bridge.has_permissions(manage_messages=True)
    async def snipe(self, ctx: bridge.BridgeContext, index: int = 1):
        bucket = self._snipes.get(ctx.channel.id)
        if not bucket:
            return await ctx.respond(
                view=ui.warn("No deleted messages cached in this channel."),
                ephemeral=True,
            )
        if not 1 <= index <= len(bucket):
            return await ctx.respond(
                view=ui.err(f"Choose an index between `1` and `{len(bucket)}`."),
                ephemeral=True,
            )

        item = bucket[index - 1]
        img_exts = (".png", ".jpg", ".jpeg", ".gif", ".webp")
        gallery = [
            discord.MediaGalleryItem(url)
            for name, url in item.attachments
            if name.lower().endswith(img_exts)
        ]
        other_links = [
            f"• [{name}]({url})"
            for name, url in item.attachments
            if not name.lower().endswith(img_exts)
        ]

        body = item.content or "*no text*"
        if len(body) > MAX_SNIPE_CHARS:
            body = body[: MAX_SNIPE_CHARS - 3].rstrip() + "..."
        if other_links:
            body += "\n\n" + "\n".join(other_links)

        c_items: list[discord.ui.ViewItem] = [
            discord.ui.Section(
                discord.ui.TextDisplay(
                    f"### {emoji.get('snipe')} {item.author_display} (`@{item.author_name}`)\n"
                    f"-# Deleted <t:{item.deleted_at}:R> · Snipe {index}/{len(bucket)}"
                ),
                accessory=discord.ui.Thumbnail(item.author_avatar),
            ),
            discord.ui.Separator(),
            discord.ui.TextDisplay(body),
        ]
        if gallery:
            c_items.append(discord.ui.MediaGallery(*gallery[:10]))
        c_items.append(discord.ui.TextDisplay(f"-# Author ID {item.author_id}"))

        await ctx.respond(
            view=discord.ui.DesignerView(discord.ui.Container(*c_items, color=ui.ACCENT))
        )

    # ── User-Installable Right-Click Message Commands ───────────────────────

    @discord.message_command(name="Quote", **ui.USER_INSTALL)
    async def ctx_quote(self, ctx: discord.ApplicationContext, message: discord.Message):
        if not (message.content or message.attachments or message.stickers):
            return await ctx.respond(
                view=ui.warn("That message has no text or media to quote."),
                ephemeral=True,
            )
        await ctx.respond(
            view=_cards.build_quote_view(
                content=message.content,
                author=message.author,
                created_at=message.created_at,
                attachments=list(message.attachments),
                stickers=list(message.stickers),
                jump_url=message.jump_url,
            )
        )

    @discord.message_command(name="Extract Media", **ui.USER_INSTALL)
    async def ctx_extract(self, ctx: discord.ApplicationContext, message: discord.Message):
        view = _cards.build_extract_view(message)
        if view is None:
            return await ctx.respond(
                view=ui.warn("No custom emojis, stickers, or attachments found in that message."),
                ephemeral=True,
            )
        await ctx.respond(view=view, ephemeral=True)

    @discord.message_command(name="Inspect Raw", **ui.USER_INSTALL)
    async def ctx_raw(self, ctx: discord.ApplicationContext, message: discord.Message):
        await ctx.respond(view=_cards.build_raw_view(message), ephemeral=True)

    @discord.message_command(name="Bookmark", **ui.USER_INSTALL)
    async def ctx_bookmark(self, ctx: discord.ApplicationContext, message: discord.Message):
        view = _cards.build_bookmark_view(message)
        try:
            await ctx.author.send(view=view)
        except discord.Forbidden:
            return await ctx.respond(
                view=ui.err("Couldn't DM you — enable DMs from server members or message Aiko once."),
                ephemeral=True,
            )
        except discord.HTTPException as err:
            return await ctx.respond(
                view=ui.err(f"Couldn't save bookmark (`{err.status}`)."),
                ephemeral=True,
            )
        await ctx.respond(view=ui.ok("Saved to your DMs."), ephemeral=True)

    # ── User-Installable Right-Click User Commands ──────────────────────────

    @discord.user_command(name="Avatar", **ui.USER_INSTALL)
    async def ctx_avatar(self, ctx: discord.ApplicationContext, user: discord.User):
        target = self._resolve_target(ctx, user)
        await ctx.respond(view=_cards.build_avatar_view(target))

    @discord.user_command(name="User Info", **ui.USER_INSTALL)
    async def ctx_userinfo(self, ctx: discord.ApplicationContext, user: discord.User):
        target = self._resolve_target(ctx, user)
        fetched = await self._fetch_profile(target.id)
        await ctx.respond(
            view=_cards.build_userinfo_view(target, fetched, getattr(ctx, "guild", None))
        )

    @discord.user_command(name="Banner", **ui.USER_INSTALL)
    async def ctx_banner(self, ctx: discord.ApplicationContext, user: discord.User):
        target = self._resolve_target(ctx, user)
        fetched = await self._fetch_profile(target.id)
        await ctx.respond(view=_cards.build_banner_view(target, fetched))


def setup(bot):
    bot.add_cog(Utility(bot))
