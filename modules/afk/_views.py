import discord

from core import emoji, ui
from modules.afk._store import AfkRecord, MissedPing


def build_afk_set_view(member: discord.Member, rec: AfkRecord) -> discord.ui.DesignerView:
    return discord.ui.DesignerView(
        discord.ui.Container(
            discord.ui.Section(
                discord.ui.TextDisplay(
                    f"### {emoji.get('clock')} AFK Enabled\n"
                    f"**Reason** {rec.reason}\n"
                    f"-# I'll notify anyone who pings you and summarize missed mentions when you return."
                ),
                accessory=discord.ui.Thumbnail(member.display_avatar.url),
            ),
            color=ui.ACCENT,
        )
    )


def build_afk_notice_view(entries: list[tuple[discord.Member, AfkRecord]]) -> discord.ui.DesignerView:
    items: list[discord.ui.ViewItem] = []
    for idx, (member, rec) in enumerate(entries[:4]):
        if idx > 0:
            items.append(discord.ui.Separator())
        items.append(
            discord.ui.Section(
                discord.ui.TextDisplay(
                    f"**{member.display_name}** is AFK · since <t:{rec.since}:R>\n"
                    f"> {rec.reason}"
                ),
                accessory=discord.ui.Thumbnail(member.display_avatar.url),
            )
        )
    return discord.ui.DesignerView(discord.ui.Container(*items, color=ui.YELLOW))


def build_welcome_back_view(
    member: discord.Member,
    rec: AfkRecord,
    pings: list[MissedPing],
) -> discord.ui.DesignerView:
    containers: list[discord.ui.ViewItem] = [
        discord.ui.Container(
            discord.ui.Section(
                discord.ui.TextDisplay(
                    f"### {emoji.get('ok')} Welcome back, {member.display_name}!\n"
                    f"You were AFK since <t:{rec.since}:R> · **{len(pings)}** missed {'ping' if len(pings) == 1 else 'pings'}"
                ),
                accessory=discord.ui.Thumbnail(member.display_avatar.url),
            ),
            color=ui.GREEN,
        )
    ]

    if pings:
        rows: list[discord.ui.ViewItem] = [
            discord.ui.TextDisplay(f"### {emoji.get('bell')} Missed Mentions")
        ]
        for p in pings[:5]:
            jump = f"https://discord.com/channels/{p.guild_id}/{p.channel_id}/{p.message_id}"
            body = p.snippet or "*attachment / no text*"
            rows.append(
                discord.ui.Section(
                    discord.ui.TextDisplay(f"<@{p.author_id}> in <#{p.channel_id}> · <t:{p.created_at}:R>\n> {body}"),
                    accessory=discord.ui.Button(label="Jump", style=discord.ButtonStyle.link, url=jump),
                )
            )
        if len(pings) > 5:
            rows.append(discord.ui.TextDisplay(f"-# +{len(pings) - 5} earlier mentions"))
        containers.append(discord.ui.Container(*rows, color=ui.ACCENT))

    return discord.ui.DesignerView(*containers)
