import colorsys
import random
import re
from datetime import UTC, datetime, timedelta

import discord

from core import emoji, time as timeutil, ui

DISCORD_EPOCH_MS = 1420070400000
_IMG_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".webp")
_CUSTOM_EMOJI_RE = re.compile(r"<(a?):([a-zA-Z0-9_]+):(\d+)>")
_HEX_RE = re.compile(r"^(?:#|0x)?([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
_RGB_RE = re.compile(r"^rgb\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*\)$", re.I)
_SNOWFLAKE_RE = re.compile(r"(\d{17,22})")
_CLOCK_RE = re.compile(r"^(\d{1,2})(?::(\d{2}))?(?::(\d{2}))?\s*(am|pm)?$", re.I)

_PUBLIC_BADGES: tuple[tuple[str, str], ...] = (
    ("staff", "Staff"),
    ("partner", "Partner"),
    ("hypesquad", "HypeSquad Events"),
    ("bug_hunter", "Bug Hunter"),
    ("bug_hunter_level_2", "Bug Hunter II"),
    ("hypesquad_bravery", "Bravery"),
    ("hypesquad_brilliance", "Brilliance"),
    ("hypesquad_balance", "Balance"),
    ("early_supporter", "Early Supporter"),
    ("verified_bot_developer", "Verified Bot Dev"),
    ("active_developer", "Active Dev"),
    ("discord_certified_moderator", "Mod Alumni"),
    ("verified_bot", "Verified Bot"),
)


def _accent_for(target: discord.abc.User, fetched: discord.User | None = None) -> int:
    color = getattr(target, "color", None)
    if color and getattr(color, "value", 0):
        return color.value
    accent = getattr(fetched or target, "accent_color", None)
    if accent and getattr(accent, "value", 0):
        return accent.value
    return ui.ACCENT


def _asset_links(asset: discord.Asset, size: int = 1024) -> str:
    links = [
        f"[PNG]({asset.with_format('png').with_size(size).url})",
        f"[WEBP]({asset.with_format('webp').with_size(size).url})",
    ]
    if asset.is_animated():
        links.append(f"[GIF]({asset.with_format('gif').with_size(size).url})")
    return " · ".join(links)


def build_avatar_view(target: discord.abc.User) -> discord.ui.DesignerView:
    av = target.display_avatar
    gallery = [discord.MediaGalleryItem(av.with_size(1024).url)]
    global_av = getattr(target, "avatar", None)
    if global_av and global_av.url != av.url:
        gallery.append(discord.MediaGalleryItem(global_av.with_size(1024).url))

    return discord.ui.DesignerView(
        discord.ui.Container(
            discord.ui.TextDisplay(
                f"### {emoji.get('user')} {target.display_name} (`@{target.name}`)\n"
                f"{_asset_links(av)}"
            ),
            discord.ui.MediaGallery(*gallery),
            discord.ui.TextDisplay(f"-# ID {target.id}"),
            color=_accent_for(target),
        )
    )


def build_banner_view(
    target: discord.abc.User,
    fetched: discord.User | None = None,
) -> discord.ui.DesignerView:
    profile = fetched or target
    banner = getattr(profile, "banner", None)
    accent = getattr(profile, "accent_color", None)
    color = _accent_for(target, fetched)

    if banner:
        accent_note = f" · Accent `#{accent.value:06X}`" if accent else ""
        return discord.ui.DesignerView(
            discord.ui.Container(
                discord.ui.TextDisplay(
                    f"### {emoji.get('banner')} {target.display_name} (`@{target.name}`)\n"
                    f"{_asset_links(banner)}{accent_note}"
                ),
                discord.ui.MediaGallery(discord.MediaGalleryItem(banner.with_size(1024).url)),
                discord.ui.TextDisplay(f"-# ID {target.id}"),
                color=color,
            )
        )

    if accent:
        return discord.ui.DesignerView(
            discord.ui.Container(
                discord.ui.Section(
                    discord.ui.TextDisplay(
                        f"### {emoji.get('banner')} {target.display_name} (`@{target.name}`)\n"
                        f"No banner image — accent color `#{accent.value:06X}`\n"
                        f"-# ID {target.id}"
                    ),
                    accessory=discord.ui.Thumbnail(target.display_avatar.url),
                ),
                color=accent.value,
            )
        )

    return ui.warn(f"**{target.display_name}** doesn't have a profile banner or accent color set.")


def build_userinfo_view(
    target: discord.abc.User,
    fetched: discord.User | None = None,
    guild: discord.Guild | None = None,
) -> discord.ui.DesignerView:
    profile = fetched or target
    created = discord.utils.format_dt(target.created_at, style="R")
    is_member = isinstance(target, discord.Member)

    badges: list[str] = []
    if is_member and guild and target.id == guild.owner_id:
        badges.append("Owner")
    if is_member and getattr(target, "guild_permissions", None) and target.guild_permissions.administrator:
        badges.append("Admin")
    if is_member and getattr(target, "premium_since", None):
        badges.append("Booster")
    if target.bot:
        badges.append("Bot")

    flags = getattr(profile, "public_flags", None)
    if flags:
        for attr, label in _PUBLIC_BADGES:
            if getattr(flags, attr, False) and label not in badges:
                badges.append(label)

    details: list[str] = []
    joined_at = getattr(target, "joined_at", None) if is_member else None
    if joined_at:
        details.append(f"**Created** {created} · **Joined** {discord.utils.format_dt(joined_at, style='R')}")
    else:
        details.append(f"**Created** {created}")

    accent = getattr(profile, "accent_color", None)
    if accent:
        details.append(f"**Accent** `#{accent.value:06X}`")
    if badges:
        details.append(f"**Badges** {' '.join(f'`{b}`' for b in badges[:8])}")

    if is_member and getattr(target, "roles", None):
        roles = [r.mention for r in reversed(target.roles) if not r.is_default()]
        if roles:
            role_str = " ".join(roles[:10]) + (f" +{len(roles) - 10}" if len(roles) > 10 else "")
            details.append(f"**Roles ({len(roles)})** {role_str}")

    items: list[discord.ui.ViewItem] = [
        discord.ui.Section(
            discord.ui.TextDisplay(
                f"### {emoji.get('user')} {target.display_name}\n"
                f"{target.mention} · `@{target.name}`\n"
                f"-# ID {target.id}"
            ),
            accessory=discord.ui.Thumbnail(target.display_avatar.url),
        ),
        discord.ui.Separator(),
        discord.ui.TextDisplay("\n".join(details)),
    ]

    banner = getattr(profile, "banner", None)
    if banner:
        items.append(discord.ui.MediaGallery(discord.MediaGalleryItem(banner.with_size(1024).url)))

    return discord.ui.DesignerView(
        discord.ui.Container(*items, color=_accent_for(target, fetched))
    )


def build_quote_view(
    *,
    content: str,
    author: discord.abc.User,
    created_at: datetime | None = None,
    attachments: list[discord.Attachment] | None = None,
    stickers: list[discord.StickerItem] | None = None,
    jump_url: str | None = None,
) -> discord.ui.DesignerView:
    text = (content or "").strip()
    if len(text) > 1500:
        text = text[:1497].rstrip() + "..."

    gallery: list[discord.MediaGalleryItem] = []
    other_files: list[str] = []
    for att in (attachments or [])[:10]:
        if att.filename.lower().endswith(_IMG_EXTS):
            gallery.append(discord.MediaGalleryItem(att.url))
        else:
            other_files.append(f"[{att.filename}]({att.url})")

    if not gallery and stickers:
        for st in stickers[:4]:
            if getattr(st, "url", None) and not st.url.endswith(".json"):
                gallery.append(discord.MediaGalleryItem(st.url))

    if text:
        quoted = "\n".join(f"> {line}" if line.strip() else ">" for line in text.splitlines())
    elif gallery:
        quoted = "> *(media)*"
    elif other_files:
        quoted = "> " + " · ".join(other_files)
    else:
        quoted = "> *(empty message)*"

    when = f" · {discord.utils.format_dt(created_at, style='D')}" if created_at else ""
    attribution = f"— **{author.display_name}** (`@{author.name}`){when}"
    if other_files and text:
        attribution = f"{' · '.join(other_files)}\n{attribution}"

    items: list[discord.ui.ViewItem] = [
        discord.ui.Section(
            discord.ui.TextDisplay(f"{quoted}\n\n-# {attribution}"),
            accessory=discord.ui.Thumbnail(author.display_avatar.url),
        )
    ]
    if gallery:
        items.append(discord.ui.MediaGallery(*gallery[:10]))

    if jump_url and jump_url.startswith("https://"):
        items.append(
            discord.ui.ActionRow(
                discord.ui.Button(
                    label="Jump to Message",
                    style=discord.ButtonStyle.link,
                    url=jump_url,
                )
            )
        )

    return discord.ui.DesignerView(
        discord.ui.Container(*items, color=_accent_for(author))
    )


def build_extract_view(message: discord.Message) -> discord.ui.DesignerView | None:
    gallery: list[discord.MediaGalleryItem] = []
    lines: list[str] = []

    seen_emojis: set[str] = set()
    for anim, name, eid in _CUSTOM_EMOJI_RE.findall(message.content or ""):
        if eid in seen_emojis:
            continue
        seen_emojis.add(eid)
        ext = "gif" if anim else "png"
        url = f"https://cdn.discordapp.com/emojis/{eid}.{ext}?size=256&quality=lossless"
        png = f"https://cdn.discordapp.com/emojis/{eid}.png?size=256"
        webp = f"https://cdn.discordapp.com/emojis/{eid}.webp?size=256"
        links = [f"[PNG]({png})", f"[WEBP]({webp})"]
        if anim:
            links.append(f"[GIF]({url})")
        lines.append(f"**`:{name}:`** · {' · '.join(links)}")
        if len(gallery) < 10:
            gallery.append(discord.MediaGalleryItem(url))

    for st in message.stickers:
        url = getattr(st, "url", None)
        if not url:
            continue
        lines.append(f"**Sticker `{st.name}`** · [Open]({url})")
        if not url.endswith(".json") and len(gallery) < 10:
            gallery.append(discord.MediaGalleryItem(url))

    for att in message.attachments:
        size_kb = max(1, att.size // 1024)
        lines.append(f"**`{att.filename}`** (`{size_kb} KB`) · [Download]({att.url})")
        if att.filename.lower().endswith(_IMG_EXTS) and len(gallery) < 10:
            gallery.append(discord.MediaGalleryItem(att.url))

    if not lines:
        return None

    items: list[discord.ui.ViewItem] = [
        discord.ui.TextDisplay(
            f"### {emoji.get('media')} Extracted Media ({len(lines)})\n"
            + "\n".join(lines[:20])
        )
    ]
    if gallery:
        items.append(discord.ui.MediaGallery(*gallery))

    return discord.ui.DesignerView(discord.ui.Container(*items, color=ui.ACCENT))


def build_raw_view(message: discord.Message) -> discord.ui.DesignerView:
    raw = (message.content or "").replace("```", "`\u200b``")
    if len(raw) > 1500:
        raw = raw[:1497] + "..."
    code = f"```md\n{raw}\n```" if raw else "*no text content*"

    created = discord.utils.format_dt(message.created_at, style="F")
    rel = discord.utils.format_dt(message.created_at, style="R")
    meta = [
        f"**Author** {message.author.mention} (`@{message.author.name}` · `{message.author.id}`)",
        f"**Sent** {created} ({rel})",
    ]
    if message.edited_at:
        meta.append(f"**Edited** {discord.utils.format_dt(message.edited_at, style='R')}")

    counts: list[str] = []
    if message.attachments:
        counts.append(f"`{len(message.attachments)}` files")
    if message.embeds:
        counts.append(f"`{len(message.embeds)}` embeds")
    if message.stickers:
        counts.append(f"`{len(message.stickers)}` stickers")
    if counts:
        meta.append(f"**Extras** {' · '.join(counts)}")

    items: list[discord.ui.ViewItem] = [
        discord.ui.TextDisplay(
            f"### {emoji.get('code')} Raw Message\n{code}"
        ),
        discord.ui.Separator(),
        discord.ui.TextDisplay(
            "\n".join(meta) + f"\n-# Message {message.id} · Channel {message.channel.id}"
        ),
    ]
    return discord.ui.DesignerView(discord.ui.Container(*items, color=ui.ACCENT))


def build_bookmark_view(message: discord.Message) -> discord.ui.DesignerView:
    text = (message.content or "").strip()
    if len(text) > 1800:
        text = text[:1797] + "..."

    gallery: list[discord.MediaGalleryItem] = []
    other: list[str] = []
    for att in message.attachments[:10]:
        if att.filename.lower().endswith(_IMG_EXTS):
            gallery.append(discord.MediaGalleryItem(att.url))
        else:
            other.append(f"• [{att.filename}]({att.url})")

    body = text or "*no text*"
    if other:
        body += "\n\n" + "\n".join(other)

    where = f"#{getattr(message.channel, 'name', 'dm')}"
    if message.guild:
        where = f"{message.guild.name} / {where}"

    items: list[discord.ui.ViewItem] = [
        discord.ui.Section(
            discord.ui.TextDisplay(
                f"### {emoji.get('bookmark')} Saved Message\n"
                f"**{message.author.display_name}** (`@{message.author.name}`)\n"
                f"-# {where} · {discord.utils.format_dt(message.created_at, style='f')}"
            ),
            accessory=discord.ui.Thumbnail(message.author.display_avatar.url),
        ),
        discord.ui.Separator(),
        discord.ui.TextDisplay(body),
    ]
    if gallery:
        items.append(discord.ui.MediaGallery(*gallery))

    if message.jump_url and message.jump_url.startswith("https://"):
        items.append(
            discord.ui.ActionRow(
                discord.ui.Button(
                    label="Jump to Message",
                    style=discord.ButtonStyle.link,
                    url=message.jump_url,
                )
            )
        )

    return discord.ui.DesignerView(discord.ui.Container(*items, color=ui.ACCENT))


def parse_timestamp_input(raw: str | None) -> int:
    now = datetime.now(UTC)
    if not raw or not raw.strip() or raw.strip().lower() == "now":
        return int(now.timestamp())

    text = raw.strip()
    if re.fullmatch(r"-?\d{9,13}", text):
        val = int(text)
        return val // 1000 if abs(val) > 10**11 else val

    low = text.lower()
    # Relative duration: "in 2h30m", "+2h", "-3h", "10d20m4s", "2h ago"
    sign = 1
    dur_str = low
    if dur_str.startswith("in "):
        dur_str = dur_str[3:].strip()
    elif dur_str.endswith(" ago"):
        sign = -1
        dur_str = dur_str[:-4].strip()
    elif dur_str.startswith("+"):
        dur_str = dur_str[1:].strip()
    elif dur_str.startswith("-"):
        sign = -1
        dur_str = dur_str[1:].strip()

    try:
        delta = timeutil.parse_duration(dur_str)
        return int((now + delta * sign).timestamp())
    except ValueError:
        pass

    # "today [HH:MM]" / "tomorrow [HH:MM]" / "yesterday [HH:MM]"
    day_offsets = {"today": 0, "tomorrow": 1, "yesterday": -1}
    first, *rest = low.split(maxsplit=1)
    if first in day_offsets:
        base = (now + timedelta(days=day_offsets[first])).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        if not rest:
            return int(base.timestamp())
        m = _CLOCK_RE.match(rest[0].strip())
        if m:
            hour, minute, sec = _parse_clock_match(m)
            return int(base.replace(hour=hour, minute=minute, second=sec).timestamp())

    # Clock-only "20:30" or "8pm" (today UTC, or tomorrow if already passed)
    m = _CLOCK_RE.match(low)
    if m and (":" in low or m.group(4)):
        hour, minute, sec = _parse_clock_match(m)
        target = now.replace(hour=hour, minute=minute, second=sec, microsecond=0)
        if target <= now:
            target += timedelta(days=1)
        return int(target.timestamp())

    # ISO / YYYY-MM-DD [HH:MM[:SS]]
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%dT%H:%M",
        "%Y-%m-%d",
        "%Y/%m/%d %H:%M",
        "%Y/%m/%d",
    ):
        try:
            dt = datetime.strptime(text, fmt).replace(tzinfo=UTC)
            return int(dt.timestamp())
        except ValueError:
            continue

    raise ValueError(
        f"Couldn't parse `{raw}`. Try `2h30m`, `in 10m`, `tomorrow 8pm`, `2026-12-31 23:59`, or a Unix timestamp."
    )


def _parse_clock_match(m: re.Match[str]) -> tuple[int, int, int]:
    hour = int(m.group(1))
    minute = int(m.group(2) or 0)
    sec = int(m.group(3) or 0)
    meridiem = (m.group(4) or "").lower()
    if meridiem:
        if not 1 <= hour <= 12:
            raise ValueError("Invalid 12-hour clock time.")
        if meridiem == "pm" and hour != 12:
            hour += 12
        elif meridiem == "am" and hour == 12:
            hour = 0
    if not (0 <= hour <= 23 and 0 <= minute <= 59 and 0 <= sec <= 59):
        raise ValueError("Invalid clock time.")
    return hour, minute, sec


class TimestampView(discord.ui.DesignerView):
    def __init__(self, ts: int, *, show_post: bool = False):
        super().__init__(timeout=300 if show_post else None)
        self.ts = ts

        rows = "\n".join(
            f"`<t:{ts}:{code}>` → <t:{ts}:{code}>"
            for code in ("R", "t", "T", "d", "D", "f", "F")
        )
        items: list[discord.ui.ViewItem] = [
            discord.ui.TextDisplay(
                f"### {emoji.get('clock')} Timestamp\n{rows}\n-# Unix `{ts}`"
            )
        ]
        if show_post:
            btn = discord.ui.Button(
                label="Post",
                emoji=emoji.obj("send"),
                style=discord.ButtonStyle.success,
            )
            btn.callback = self._on_post
            items.append(discord.ui.ActionRow(btn))

        self.add_item(discord.ui.Container(*items, color=ui.ACCENT))

    async def _on_post(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_message(
            view=ui.notice(f"{emoji.get('clock')} <t:{self.ts}:F> (<t:{self.ts}:R>)")
        )


def parse_snowflake(raw: str) -> int:
    m = _SNOWFLAKE_RE.search(raw.strip())
    if not m:
        raise ValueError(f"`{raw}` doesn't look like a valid Discord ID.")
    sf = int(m.group(1))
    if sf < (1 << 22):
        raise ValueError(f"`{sf}` is too small to be a Discord snowflake.")
    return sf


def build_snowflake_view(sf: int) -> discord.ui.DesignerView:
    ts_ms = (sf >> 22) + DISCORD_EPOCH_MS
    dt = datetime.fromtimestamp(ts_ms / 1000, tz=UTC)
    ts = int(dt.timestamp())
    worker = (sf & 0x3E0000) >> 17
    process = (sf & 0x1F000) >> 12
    increment = sf & 0xFFF

    return discord.ui.DesignerView(
        discord.ui.Container(
            discord.ui.TextDisplay(
                f"### {emoji.get('snowflake')} Snowflake `{sf}`\n"
                f"**Created** <t:{ts}:F> (<t:{ts}:R>)\n"
                f"**UTC** `{dt.strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]} UTC`\n"
                f"**Internals** Worker `{worker}` · Process `{process}` · Inc `{increment}`"
            ),
            color=ui.ACCENT,
        )
    )


def parse_color(raw: str | None) -> int:
    if not raw or not raw.strip():
        return random.randint(0, 0xFFFFFF)

    text = raw.strip()
    m = _HEX_RE.match(text)
    if m:
        hx = m.group(1)
        if len(hx) == 3:
            hx = "".join(c * 2 for c in hx)
        return int(hx, 16)

    m = _RGB_RE.match(text)
    if m:
        r, g, b = (int(m.group(i)) for i in (1, 2, 3))
        if all(0 <= c <= 255 for c in (r, g, b)):
            return (r << 16) | (g << 8) | b

    raise ValueError(f"Invalid color `{raw}` (use `#5865F2`, `5865F2`, or `rgb(88, 101, 242)`).")


class ColorView(discord.ui.DesignerView):
    def __init__(self, value: int, owner_id: int | None = None):
        super().__init__(timeout=300)
        self.owner_id = owner_id
        self._populate(value)

    def _populate(self, value: int) -> None:
        self.clear_items()
        r, g, b = (value >> 16) & 0xFF, (value >> 8) & 0xFF, value & 0xFF
        h, l, s = colorsys.rgb_to_hls(r / 255, g / 255, b / 255)
        hx = f"#{value:06X}"

        btn = discord.ui.Button(
            label="Random",
            emoji=emoji.obj("refresh"),
            style=discord.ButtonStyle.secondary,
        )
        btn.callback = self._on_random

        self.add_item(
            discord.ui.Container(
                discord.ui.Section(
                    discord.ui.TextDisplay(
                        f"### {emoji.get('color')} `{hx}`\n"
                        f"**RGB** `{r}, {g}, {b}` · **HSL** `{round(h * 360)}°, {round(s * 100)}%, {round(l * 100)}%`\n"
                        f"**Int** `{value}`"
                    ),
                    accessory=btn,
                ),
                color=value,
            )
        )

    async def _on_random(self, interaction: discord.Interaction) -> None:
        if self.owner_id and interaction.user.id != self.owner_id:
            return await interaction.response.send_message(
                view=ui.err("Only the command invoker can roll this color."),
                ephemeral=True,
            )
        self._populate(random.randint(0, 0xFFFFFF))
        await interaction.response.edit_message(view=self)
