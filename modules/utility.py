from collections import deque
from dataclasses import dataclass
from datetime import UTC, datetime

import discord
from discord.ext import bridge, commands

from core import ui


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
        self._snipes: dict[int, deque[SnipedMessage]] = {}

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel):
        self._snipes.pop(channel.id, None)

    @commands.Cog.listener()
    async def on_message_delete(self, message: discord.Message):
        if not message.guild or message.author.bot:
            return
        if not message.content and not message.attachments:
            return

        bucket = self._snipes.setdefault(message.channel.id, deque(maxlen=10))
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

    @bridge.bridge_command(
        aliases=["ui", "whois", "u"],
        description="Show detailed info about a member.",
    )
    @bridge.bridge_option(
        "member",
        discord.Member,
        description="Member to inspect (defaults to you)",
        required=False,
        default=None,
    )
    @bridge.guild_only()
    async def userinfo(
        self,
        ctx: bridge.BridgeContext,
        member: discord.Member | None = None,
    ):
        target = member or ctx.author
        created = discord.utils.format_dt(target.created_at, style="R")
        joined = discord.utils.format_dt(target.joined_at, style="R") if target.joined_at else "—"
        roles = [r.mention for r in reversed(target.roles) if not r.is_default()]
        role_str = " ".join(roles[:10]) + (f" +{len(roles) - 10}" if len(roles) > 10 else "")
        role_str = role_str or "*none*"

        badges: list[str] = []
        if target.id == ctx.guild.owner_id:
            badges.append("Owner")
        if target.guild_permissions.administrator:
            badges.append("Admin")
        if target.premium_since:
            badges.append("Booster")
        if target.bot:
            badges.append("Bot")
        badge_line = f"\n**Badges** {' '.join(f'`{b}`' for b in badges)}" if badges else ""

        color = target.color.value if target.color.value else ui.ACCENT
        view = discord.ui.DesignerView(
            discord.ui.Container(
                discord.ui.Section(
                    discord.ui.TextDisplay(
                        f"### {target.display_name}\n"
                        f"{target.mention} · `@{target.name}`\n"
                        f"-# ID {target.id}"
                    ),
                    accessory=discord.ui.Thumbnail(target.display_avatar.url),
                ),
                discord.ui.Separator(),
                discord.ui.TextDisplay(
                    f"**Created** {created} · **Joined** {joined}{badge_line}\n"
                    f"**Roles ({len(roles)})** {role_str}"
                ),
                color=color,
            )
        )
        await ctx.respond(view=view)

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
            f"### {g.name}\n"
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
        aliases=["av", "pfp"],
        description="Show a member's full-size avatar with download links.",
    )
    @bridge.bridge_option(
        "member",
        discord.Member,
        description="Member to view (defaults to you)",
        required=False,
        default=None,
    )
    async def avatar(
        self,
        ctx: bridge.BridgeContext,
        member: discord.Member | None = None,
    ):
        target = member or ctx.author
        av = target.display_avatar
        color = (
            target.color.value
            if getattr(target, "color", None) and target.color.value
            else ui.ACCENT
        )

        embed = discord.Embed(color=color)
        embed.set_author(name=f"{target.display_name} (@{target.name})")
        embed.set_image(url=av.with_size(1024).url)
        embed.set_footer(text=f"ID {target.id}")

        link_view = discord.ui.View(timeout=None)
        link_view.add_item(
            discord.ui.Button(
                label="PNG",
                style=discord.ButtonStyle.link,
                url=av.with_format("png").with_size(1024).url,
            )
        )
        link_view.add_item(
            discord.ui.Button(
                label="WEBP",
                style=discord.ButtonStyle.link,
                url=av.with_format("webp").with_size(1024).url,
            )
        )
        if av.is_animated():
            link_view.add_item(
                discord.ui.Button(
                    label="GIF",
                    style=discord.ButtonStyle.link,
                    url=av.with_format("gif").with_size(1024).url,
                )
            )
        global_av = getattr(target, "avatar", None)
        if global_av and global_av.url != av.url:
            link_view.add_item(
                discord.ui.Button(
                    label="Global Avatar",
                    style=discord.ButtonStyle.link,
                    url=global_av.with_size(1024).url,
                )
            )

        await ctx.respond(embed=embed, view=link_view)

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
        embed = discord.Embed(
            description=item.content or "*no text*",
            color=ui.ACCENT,
            timestamp=datetime.fromtimestamp(item.deleted_at, tz=UTC),
        )
        embed.set_author(
            name=f"{item.author_display} (@{item.author_name})",
            icon_url=item.author_avatar,
        )

        if item.attachments:
            first_name, first_url = item.attachments[0]
            if first_name.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".webp")):
                embed.set_image(url=first_url)
            links = "\n".join(f"• [{name}]({url})" for name, url in item.attachments)
            embed.add_field(name="Attachments", value=links, inline=False)

        embed.set_footer(text=f"Snipe {index}/{len(bucket)} · Author ID {item.author_id}")
        await ctx.respond(embed=embed)


def setup(bot):
    bot.add_cog(Utility(bot))
