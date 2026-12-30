import io
import math
import time
from collections import OrderedDict

import discord

from core import emoji, time as timeutil, ui
from modules.rolemenu._store import (
    EXPORT_SCHEMA_VERSION,
    MAX_COOLDOWN_SECONDS,
    MAX_EXCLUSIVE_GROUP,
    MAX_IMPORT_BYTES,
    MAX_TEMP_DURATION_SECONDS,
    MAX_URL_LENGTH,
    PanelStats,
    RoleEntry,
    RolePanel,
    export_panel_json,
    get_rolemenu_store,
    import_panel_config,
    is_http_url,
    parse_entry_duration,
    parse_safe_emoji,
    parse_schedule_inputs,
    validate_http_url,
)
from modules.utility._cards import parse_color

_SEC_PER_PAGE = 8
MAX_COOLDOWN_ENTRIES = 10_000

LAYOUT_META: dict[str, tuple[str, str]] = {
    "sections": ("CV2 Section Cards", "Styled row per role with description + inline button"),
    "buttons": ("Button Grid", "Up to 25 color-coded buttons across 5 rows"),
    "dropdown": ("Dropdown Menu", "Compact menu supporting up to 25 roles"),
}

MODE_META: dict[str, tuple[str, str]] = {
    "toggle": ("Toggle", "Pick to add, pick again to remove"),
    "switch": ("Switch (Unique)", "Only 1 role from this panel at a time — auto-swaps"),
    "add_only": ("Add-Only", "Claim roles without removing them"),
    "remove_only": ("Remove-Only", "Opt-out panel that only removes roles"),
}

_STYLE_MAP: dict[str, discord.ButtonStyle] = {
    "secondary": discord.ButtonStyle.secondary,
    "primary": discord.ButtonStyle.primary,
    "success": discord.ButtonStyle.success,
    "danger": discord.ButtonStyle.danger,
}

_COLOR_PRESETS = [
    ("Clean Dark (No Stripe)", "000000"),
    ("Blurple", "5865F2"),
    ("Mint Green", "57F287"),
    ("Soft Pink", "F47FFF"),
    ("Sky Cyan", "38BDF8"),
    ("Amber Gold", "FEE75C"),
]


def _container_color(color: int | None) -> int | None:
    """Return None (Clean Dark, no left accent stripe) when color is 0 or None."""
    return None if not color else int(color)

STARTER_PACKS: dict[str, dict] = {
    "colors": {
        "name": "Aesthetic Colors",
        "title": "Name Colors",
        "description": "Pick a color to tint your name. Selecting a new color automatically replaces your old one.",
        "layout": "buttons",
        "mode": "switch",
        "color": 0xF47FFF,
        "roles": [
            ("Rose", 0xFB7185, "🌸", "Soft rose pink", "danger"),
            ("Peach", 0xFDBA74, "🍑", "Warm sunset peach", "secondary"),
            ("Honey", 0xFDE047, "🍯", "Golden honey yellow", "secondary"),
            ("Mint", 0x6EE7B7, "🌿", "Fresh mint green", "success"),
            ("Sky", 0x38BDF8, "☁️", "Clear sky blue", "primary"),
            ("Lavender", 0xC084FC, "💜", "Dreamy lavender", "primary"),
            ("Noir", 0x1F2937, "🖤", "Minimal charcoal", "secondary"),
        ],
    },
    "pronouns": {
        "name": "Pronouns",
        "title": "Pronouns",
        "description": "Let everyone know how to refer to you. Pick as many as you like.",
        "layout": "sections",
        "mode": "toggle",
        "color": 0x5865F2,
        "roles": [
            ("He / Him", 0x60A5FA, "💙", "Uses he/him pronouns", "secondary"),
            ("She / Her", 0xF472B6, "🩷", "Uses she/her pronouns", "secondary"),
            ("They / Them", 0xA78BFA, "💜", "Uses they/them pronouns", "secondary"),
            ("Any Pronouns", 0x34D399, "✨", "Comfortable with any pronouns", "success"),
        ],
    },
    "pings": {
        "name": "Notification Pings",
        "title": "Notification Roles",
        "description": "Choose what you want to be pinged for — opt out anytime.",
        "layout": "sections",
        "mode": "toggle",
        "color": 0x57F287,
        "roles": [
            ("Announcements", 0xFBBF24, "📢", "Server news and major updates", "success"),
            ("Events", 0x38BDF8, "🎉", "Game nights, movie nights, and community events", "primary"),
            ("Giveaways", 0xF47FFF, "🎁", "Raffles, Nitro drops, and prize events", "primary"),
            ("Changelog", 0x94A3B8, "🛠️", "Bot updates and server tweaks", "secondary"),
        ],
    },
    "hobbies": {
        "name": "Interests & Games",
        "title": "Interests",
        "description": "Find people who share your hobbies and unlock interest pings.",
        "layout": "buttons",
        "mode": "toggle",
        "color": 0x38BDF8,
        "roles": [
            ("Gaming", 0x818CF8, "🎮", "Co-op & multiplayer squads", "primary"),
            ("Art & Design", 0xF472B6, "🎨", "Drawing, editing & creative showcase", "secondary"),
            ("Music", 0x34D399, "🎧", "Listening parties & playlists", "success"),
            ("Tech & Code", 0x38BDF8, "💻", "Dev talk, bots & setups", "primary"),
            ("Anime & Movies", 0xFB923C, "🍿", "Watch parties & recommendations", "secondary"),
        ],
    },
}


# ── Bounded Per-Panel Cooldown Tracker ───────────────────────────────────────


class RolePanelCooldowns:
    """Bounded in-memory per-(guild, panel, user) click cooldown tracker."""

    def __init__(self, max_entries: int = MAX_COOLDOWN_ENTRIES):
        self._max_entries = max(1, int(max_entries))
        self._entries: OrderedDict[tuple[int, int, int], float] = OrderedDict()

    def remaining(
        self,
        guild_id: int,
        panel_id: int,
        user_id: int,
        cooldown_seconds: int,
        *,
        now: float | None = None,
    ) -> float:
        if cooldown_seconds <= 0:
            return 0.0
        key = (guild_id, panel_id, user_id)
        last = self._entries.get(key)
        if last is None:
            return 0.0
        cur = time.monotonic() if now is None else now
        rem = cooldown_seconds - (cur - last)
        if rem <= 0:
            self._entries.pop(key, None)
            return 0.0
        return rem

    def mark(
        self,
        guild_id: int,
        panel_id: int,
        user_id: int,
        *,
        now: float | None = None,
    ) -> None:
        key = (guild_id, panel_id, user_id)
        cur = time.monotonic() if now is None else now
        self._entries[key] = cur
        self._entries.move_to_end(key)
        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)

    def clear(
        self,
        guild_id: int | None = None,
        panel_id: int | None = None,
        user_id: int | None = None,
    ) -> None:
        if guild_id is None and panel_id is None and user_id is None:
            self._entries.clear()
            return
        for key in list(self._entries):
            g_id, p_id, u_id = key
            if (
                (guild_id is None or g_id == guild_id)
                and (panel_id is None or p_id == panel_id)
                and (user_id is None or u_id == user_id)
            ):
                self._entries.pop(key, None)


_FALLBACK_COOLDOWNS = RolePanelCooldowns()


def get_rolemenu_cooldowns(bot) -> RolePanelCooldowns:
    if bot is None:
        return _FALLBACK_COOLDOWNS
    if not hasattr(bot, "_rolemenu_cooldowns"):
        bot._rolemenu_cooldowns = RolePanelCooldowns()
    return bot._rolemenu_cooldowns


def _get_store_if_available(bot):
    if bot is None:
        return None
    if hasattr(bot, "_rolemenu_store"):
        return bot._rolemenu_store
    db = getattr(bot, "db", None)
    if db is not None and getattr(db, "conn", None) is not None:
        return get_rolemenu_store(bot)
    return None


def _safe_record_stats(
    bot,
    panel_id: int,
    *,
    clicks: int = 0,
    grants: int = 0,
    removals: int = 0,
    denied: int = 0,
    granted_role_ids: list[int] | tuple[int, ...] = (),
) -> None:
    """Persist analytics safely; any DB error must never interrupt role clicks."""
    if not panel_id or panel_id <= 0:
        return
    try:
        store = _get_store_if_available(bot)
        if store is not None:
            store.record_interaction(
                panel_id,
                clicks=clicks,
                grants=grants,
                removals=removals,
                denied=denied,
                granted_role_ids=granted_role_ids,
            )
    except Exception:
        pass


# ── Audit Log, Stats, and Export CV2 Builders ────────────────────────────────


def _format_audit_roles(roles: list | tuple) -> str:
    parts: list[str] = []
    for r in roles:
        if isinstance(r, str):
            parts.append(r)
        elif hasattr(r, "mention"):
            parts.append(str(r.mention))
        elif hasattr(r, "name"):
            parts.append(f"`@{r.name}`")
        else:
            parts.append(str(r))
    if not parts:
        return "*none*"
    joined = ", ".join(parts)
    if len(joined) > 600:
        return joined[:597] + "..."
    return joined


def build_audit_log_view(
    panel: RolePanel,
    member: discord.abc.User,
    *,
    action: str,
    roles: list | tuple = (),
    reason: str = "",
) -> discord.ui.DesignerView:
    """Build a compact CV2 audit log card matching Aiko's verify/logs convention."""
    act = action.strip().lower()
    if act == "grant":
        heading = f"{emoji.get('on')} Role Granted"
        color = ui.GREEN
    elif act == "remove":
        heading = f"{emoji.get('off')} Role Removed"
        color = ui.YELLOW
    else:
        act = "deny"
        heading = f"{emoji.get('warn')} Role Action Denied"
        color = ui.RED

    user_mention = getattr(member, "mention", f"<@{member.id}>")
    user_label = str(member)
    panel_label = f"#{panel.panel_id} {panel.title}" if panel.panel_id else panel.title
    roles_txt = _format_audit_roles(roles)

    lines = [
        f"### {heading}",
        f"**User** {user_mention} (`{user_label}` · `{member.id}`)",
        f"**Panel** {panel_label} · **Action** `{act}`",
        f"**Role(s)** {roles_txt}",
    ]
    clean_reason = (reason or "").strip()[:300]
    if clean_reason:
        lines.append(f"**Reason** {clean_reason}")

    body = discord.ui.TextDisplay("\n".join(lines))
    avatar = getattr(member, "display_avatar", None)
    avatar_url = getattr(avatar, "url", "") if avatar is not None else ""
    if is_http_url(avatar_url):
        content: discord.ui.ViewItem = discord.ui.Section(
            body,
            accessory=discord.ui.Thumbnail(avatar_url),
        )
    else:
        content = body

    return discord.ui.DesignerView(discord.ui.Container(content, color=color))


async def _send_audit_log(
    guild: discord.Guild | None,
    panel: RolePanel,
    member: discord.abc.User,
    *,
    action: str,
    roles: list | tuple = (),
    reason: str = "",
) -> None:
    if guild is None or not panel.log_channel_id:
        return
    log_ch = guild.get_channel(panel.log_channel_id)
    if log_ch is None or not callable(getattr(log_ch, "send", None)):
        return
    try:
        view = build_audit_log_view(panel, member, action=action, roles=roles, reason=reason)
        await log_ch.send(view=view)
    except Exception:
        pass


def build_panel_stats_view(
    bot,
    panel: RolePanel,
    guild: discord.Guild | None = None,
) -> discord.ui.DesignerView:
    """Build a CV2 analytics card showing per-panel counters and top granted entries."""
    store = _get_store_if_available(bot)
    stats = (
        store.get_stats(panel.panel_id)
        if store is not None and panel.panel_id
        else PanelStats(
            panel_id=panel.panel_id,
            clicks=panel.clicks,
            grants=panel.grants,
            removals=panel.removals,
            denied=panel.denied,
        )
    )

    meta_bits = [
        f"`{LAYOUT_META.get(panel.layout, (panel.layout, ''))[0]}`",
        f"`{MODE_META.get(panel.mode, (panel.mode, ''))[0]}`",
        f"`{len(panel.entries)}` roles",
    ]
    if panel.cooldown_seconds > 0:
        meta_bits.append(f"Cooldown `{timeutil.format_duration(panel.cooldown_seconds)}`")
    if panel.exclusive_group:
        meta_bits.append(f"Group `{panel.exclusive_group}`")
    if panel.log_channel_id:
        meta_bits.append(f"Log <#{panel.log_channel_id}>")

    entry_map = {e.role_id: e for e in panel.entries}
    top = stats.top_entries(limit=10)
    if top:
        rank_lines: list[str] = []
        for idx, (rid, count) in enumerate(top, start=1):
            role = guild.get_role(rid) if guild else None
            entry = entry_map.get(rid)
            label = (entry.label.strip() if entry and entry.label.strip() else (role.name if role else f"Role {rid}"))
            mention = role.mention if role else f"`{label}`"
            rank_lines.append(f"`#{idx}` {mention} — **{count:,}** {'grant' if count == 1 else 'grants'}")
        top_md = f"**{emoji.get('trophy')} Top Roles**\n" + "\n".join(rank_lines)
    else:
        top_md = f"**{emoji.get('trophy')} Top Roles**\n*No role grants recorded yet.*"

    items: list[discord.ui.ViewItem] = [
        discord.ui.TextDisplay(
            f"### {emoji.get('info')} Panel #{panel.panel_id} Stats · {panel.title}\n"
            + " · ".join(meta_bits)
            + f"\n**Clicks** `{stats.clicks:,}` · **Grants** `+{stats.grants:,}` · "
            f"**Removals** `-{stats.removals:,}` · **Denied** `{stats.denied:,}`"
        ),
        discord.ui.Separator(),
        discord.ui.TextDisplay(top_md),
    ]
    return discord.ui.DesignerView(discord.ui.Container(*items, color=panel.color))


def build_panel_export_payload(panel: RolePanel) -> tuple[discord.ui.DesignerView, discord.File]:
    """Build a CV2 file card and JSON attachment for exporting a panel configuration."""
    filename = f"rolepanel-{panel.panel_id or 'draft'}.json"
    raw = export_panel_json(panel).encode("utf-8")
    file = discord.File(io.BytesIO(raw), filename=filename)
    view = discord.ui.DesignerView(
        discord.ui.Container(
            discord.ui.TextDisplay(
                f"### {emoji.get('transcript')} Panel Export · {panel.title}\n"
                f"Exported `{len(panel.entries)}` role(s) · `schema v{EXPORT_SCHEMA_VERSION}`.\n"
                f"-# Import into any server with matching roles via `/roles import` or Studio → Live Panels → Import."
            ),
            discord.ui.File(f"attachment://{filename}"),
            color=ui.GREEN,
        )
    )
    return view, file


def _entry_label(entry: RoleEntry, guild: discord.Guild | None, *, show_count: bool = False) -> str:
    role = guild.get_role(entry.role_id) if guild else None
    base = (entry.label.strip() or (role.name if role else f"Role {entry.role_id}"))[:70]
    suffix_parts: list[str] = []
    if show_count and role is not None:
        suffix_parts.append(f"({len(role.members)})")
    if entry.duration_seconds > 0:
        suffix_parts.append(f"[{timeutil.format_duration(entry.duration_seconds)}]")
    suffix = (" " + " ".join(suffix_parts)) if suffix_parts else ""
    max_base = max(1, 80 - len(suffix))
    return f"{base[:max_base]}{suffix}"[:80]


def schedule_closed_reason(panel: RolePanel, *, now: int | None = None) -> str | None:
    """Return a clear user-facing denial reason if the panel is outside its schedule window."""
    state = panel.schedule_state(now=now)
    if state == "upcoming" and panel.opens_at is not None:
        return f"This role panel is not open yet — opens <t:{panel.opens_at}:R> (<t:{panel.opens_at}:f>)."
    if state == "closed" and panel.closes_at is not None:
        return f"This role panel closed <t:{panel.closes_at}:R> (<t:{panel.closes_at}:f>)."
    return None


def _schedule_summary_md(panel: RolePanel, *, now: int | None = None) -> str:
    if panel.opens_at is None and panel.closes_at is None:
        return "*always open*"
    bits: list[str] = []
    state = panel.schedule_state(now=now)
    if panel.opens_at is not None:
        label = "Opens" if state == "upcoming" else "Opened"
        bits.append(f"{label} <t:{panel.opens_at}:R>")
    if panel.closes_at is not None:
        label = "Closed" if state == "closed" else "Closes"
        bits.append(f"{label} <t:{panel.closes_at}:R>")
    return " · ".join(bits)


def _panel_meta_footer(panel: RolePanel, *, now: int | None = None) -> str:
    bits: list[str] = []
    if panel.footer:
        bits.append(panel.footer)
    mode_lbl = MODE_META.get(panel.mode, (panel.mode, ""))[0]
    bits.append(f"Mode: {mode_lbl}")
    if panel.max_roles > 0 and panel.mode != "switch":
        bits.append(f"Max {panel.max_roles}")
    if panel.cooldown_seconds > 0:
        bits.append(f"Cooldown {timeutil.format_duration(panel.cooldown_seconds)}")
    if panel.exclusive_group:
        bits.append(f"Group: {panel.exclusive_group}")
    if panel.required_role_id:
        bits.append("Role-gated")
    if panel.opens_at is not None or panel.closes_at is not None:
        state = panel.schedule_state(now=now)
        if state == "upcoming" and panel.opens_at is not None:
            bits.append(f"Opens <t:{panel.opens_at}:R>")
        elif state == "closed" and panel.closes_at is not None:
            bits.append(f"Closed <t:{panel.closes_at}:R>")
        elif panel.closes_at is not None:
            bits.append(f"Closes <t:{panel.closes_at}:R>")
    return " · ".join(bits)


def _build_closed_panel_items(
    panel: RolePanel,
    *,
    state: str,
    custom_id: str | None = None,
    on_click=None,
    preview: bool = False,
    now: int | None = None,
) -> tuple[list[discord.ui.ViewItem], int]:
    """Render a distinct closed/upcoming CV2 card (analogous to Verify lockdown)."""
    if state == "upcoming":
        color = ui.YELLOW
        title_md = f"### {emoji.get('clock')} {panel.title} — Opens Soon"
        body_lines = [
            f"**{emoji.get('lock')} Panel Not Open Yet**",
            f"Opens <t:{panel.opens_at}:R> (<t:{panel.opens_at}:f>).",
        ]
        if panel.closes_at is not None:
            body_lines.append(f"Closes <t:{panel.closes_at}:R>.")
        btn_label = "Opens Soon"
        btn_emoji = emoji.obj("clock")
        btn_style = discord.ButtonStyle.secondary
        prefix_tag = "Opens Soon"
    else:
        color = ui.RED
        title_md = f"### {emoji.get('lock')} {panel.title} — Closed"
        body_lines = [
            f"**{emoji.get('warn')} Role Panel Closed**",
            f"This panel closed <t:{panel.closes_at}:R> (<t:{panel.closes_at}:f>).",
        ]
        btn_label = "Panel Closed"
        btn_emoji = emoji.obj("lock")
        btn_style = discord.ButtonStyle.danger
        prefix_tag = "Closed"

    if panel.description.strip():
        body_lines.append(f"-# {panel.description.strip()[:240]}")

    head_text = discord.ui.TextDisplay(f"{title_md}\n" + "\n".join(body_lines))
    items: list[discord.ui.ViewItem] = []
    if is_http_url(panel.thumbnail_url):
        items.append(discord.ui.Section(head_text, accessory=discord.ui.Thumbnail(panel.thumbnail_url)))
    else:
        items.append(head_text)

    if is_http_url(panel.banner_url):
        items.append(discord.ui.MediaGallery(discord.MediaGalleryItem(panel.banner_url)))

    items.append(discord.ui.Separator())

    btn_kwargs: dict = {
        "label": btn_label,
        "emoji": btn_emoji,
        "style": btn_style,
        "disabled": preview,
    }
    if custom_id:
        btn_kwargs["custom_id"] = custom_id
    btn = discord.ui.Button(**btn_kwargs)
    if on_click is not None:
        btn.callback = on_click
    items.append(discord.ui.ActionRow(btn))

    footer_prefix = f"LIVE PREVIEW · {prefix_tag}" if preview else prefix_tag
    items.append(discord.ui.TextDisplay(f"-# {footer_prefix} · {_panel_meta_footer(panel, now=now)}"))
    return items, color


async def _handle_closed_button_click(
    bot,
    interaction: discord.Interaction,
    panel: RolePanel | None,
    *,
    now_ts: int | None = None,
) -> None:
    if not panel or panel.guild_id != interaction.guild_id:
        return await interaction.response.send_message(
            view=ui.err("This role panel is no longer active."),
            ephemeral=True,
        )
    if panel.is_open(now=now_ts):
        if interaction.message:
            try:
                await interaction.message.edit(view=build_live_panel_view(bot, panel))
            except discord.HTTPException:
                pass
        return await interaction.response.send_message(
            view=ui.ok("This role panel is now open! Go ahead and pick your roles above."),
            ephemeral=True,
        )

    state = panel.schedule_state(now=now_ts)
    reason = schedule_closed_reason(panel, now=now_ts) or "This role panel is currently closed."
    _safe_record_stats(bot, panel.panel_id, clicks=1, denied=1)
    await _send_audit_log(
        interaction.guild,
        panel,
        interaction.user,
        action="deny",
        reason=reason,
    )
    heading = (
        f"{emoji.get('clock')} Panel Not Open Yet"
        if state == "upcoming"
        else f"{emoji.get('lock')} Role Panel Closed"
    )
    color = ui.YELLOW if state == "upcoming" else ui.RED
    await interaction.response.send_message(
        view=ui.card(heading, reason, color=color),
        ephemeral=True,
    )


async def sweep_expired_temp_roles(bot, *, now: int | None = None) -> int:
    """Remove expired temporary roles, write audit logs when configured, and clean up expiry rows."""
    store = _get_store_if_available(bot)
    if store is None:
        return 0

    try:
        due = store.get_due_temp_roles(now=now)
    except Exception:
        return 0

    removed_count = 0
    for rec in due:
        try:
            guild = bot.get_guild(rec.guild_id) if hasattr(bot, "get_guild") else None
            if guild is None:
                continue

            role = guild.get_role(rec.role_id)
            if role is None:
                continue

            member = guild.get_member(rec.user_id) if hasattr(guild, "get_member") else None
            if member is None and callable(getattr(guild, "fetch_member", None)):
                try:
                    member = await guild.fetch_member(rec.user_id)
                except Exception:
                    member = None
            if member is None:
                continue

            if not any(r.id == role.id for r in getattr(member, "roles", ())):
                continue

            bot_member = getattr(guild, "me", None)
            if bot_member is not None and (
                getattr(role, "managed", False)
                or (callable(getattr(role, "is_default", None)) and role.is_default())
                or role >= bot_member.top_role
            ):
                continue

            try:
                await member.remove_roles(
                    role,
                    reason=f"Temporary role expired (panel #{rec.panel_id})",
                )
            except Exception:
                continue

            removed_count += 1
            _safe_record_stats(bot, rec.panel_id, removals=1)
            panel = store.get(rec.panel_id)
            if panel is not None and panel.log_channel_id:
                await _send_audit_log(
                    guild,
                    panel,
                    member,
                    action="remove",
                    roles=[role],
                    reason="Temporary role expired",
                )
        except Exception:
            pass
        finally:
            try:
                store.clear_temp_role(rec.guild_id, rec.user_id, rec.role_id)
            except Exception:
                pass

    return removed_count


async def refresh_flipped_scheduled_panels(
    bot,
    state_cache: dict[int, str],
    *,
    now: int | None = None,
) -> int:
    """Best-effort live message refresh when a scheduled panel transitions between open/upcoming/closed."""
    store = _get_store_if_available(bot)
    if store is None:
        return 0

    try:
        panels = store.list_scheduled_live_panels()
    except Exception:
        return 0

    active_ids = {p.panel_id for p in panels}
    for stale_id in [pid for pid in state_cache if pid not in active_ids]:
        state_cache.pop(stale_id, None)

    refreshed = 0
    for panel in panels:
        cur_state = panel.schedule_state(now=now)
        prev_state = state_cache.get(panel.panel_id)
        state_cache[panel.panel_id] = cur_state
        if prev_state is None or prev_state == cur_state:
            continue
        if not panel.channel_id or not panel.message_id:
            continue
        try:
            guild = bot.get_guild(panel.guild_id) if hasattr(bot, "get_guild") else None
            channel = (
                guild.get_channel(panel.channel_id)
                if guild is not None and hasattr(guild, "get_channel")
                else (bot.get_channel(panel.channel_id) if hasattr(bot, "get_channel") else None)
            )
            if channel is None and callable(getattr(bot, "fetch_channel", None)):
                try:
                    channel = await bot.fetch_channel(panel.channel_id)
                except Exception:
                    channel = None
            if channel is None or not callable(getattr(channel, "fetch_message", None)):
                continue
            msg = await channel.fetch_message(panel.message_id)
            fresh_view = build_live_panel_view(bot, panel, now=now)
            await msg.edit(view=fresh_view)
            refreshed += 1
        except Exception:
            pass

    return refreshed


def _build_hero_container(panel: RolePanel) -> discord.ui.Container:
    """Container 1 (Niko-style Hero Card): big # Title, clean description, optional Thumbnail & Banner."""
    title_md = f"# {panel.title}"
    desc_md = panel.description.strip()
    parts = [title_md]
    if desc_md:
        parts.append(desc_md)
    if panel.footer.strip():
        parts.append(f"-# {panel.footer.strip()}")
    head_text = discord.ui.TextDisplay("\n".join(parts))

    items: list[discord.ui.ViewItem] = []
    if is_http_url(panel.thumbnail_url):
        items.append(discord.ui.Section(head_text, accessory=discord.ui.Thumbnail(panel.thumbnail_url)))
    else:
        items.append(head_text)

    if is_http_url(panel.banner_url):
        items.append(discord.ui.MediaGallery(discord.MediaGalleryItem(panel.banner_url)))

    return discord.ui.Container(*items, color=_container_color(panel.color))


def _header_items(panel: RolePanel) -> list[discord.ui.ViewItem]:
    title_md = f"# {panel.title}"
    desc_md = panel.description.strip()
    head_text = discord.ui.TextDisplay(f"{title_md}\n{desc_md}" if desc_md else title_md)

    items: list[discord.ui.ViewItem] = []
    if is_http_url(panel.thumbnail_url):
        items.append(discord.ui.Section(head_text, accessory=discord.ui.Thumbnail(panel.thumbnail_url)))
    else:
        items.append(head_text)

    if is_http_url(panel.banner_url):
        items.append(discord.ui.MediaGallery(discord.MediaGalleryItem(panel.banner_url)))

    return items


# ── Role Application Engine (shared across all 3 layouts) ────────────────────


async def apply_role_selection(
    bot,
    interaction: discord.Interaction,
    panel: RolePanel,
    picked_ids: list[int],
    *,
    is_dropdown: bool = False,
    page: int = 1,
    now_mono: float | None = None,
    now_ts: int | None = None,
) -> None:
    guild = interaction.guild
    member = interaction.user
    if not guild or not isinstance(member, discord.Member) or not guild.me:
        return await interaction.response.send_message(view=ui.err("Server only."), ephemeral=True)

    await interaction.response.defer(ephemeral=True)

    picked_roles_for_log = [
        r for rid in picked_ids if (r := guild.get_role(rid)) is not None
    ]

    # 0. Schedule window check (enforced before gates/cooldowns)
    sched_state = panel.schedule_state(now=now_ts)
    if sched_state != "open":
        reason = schedule_closed_reason(panel, now=now_ts) or "This role panel is currently closed."
        _safe_record_stats(bot, panel.panel_id, clicks=1, denied=1)
        await _send_audit_log(
            guild,
            panel,
            member,
            action="deny",
            roles=picked_roles_for_log,
            reason=reason,
        )
        if interaction.message and bot is not None:
            try:
                closed_view = build_live_panel_view(bot, panel, page=page, now=now_ts)
                await interaction.message.edit(view=closed_view)
            except Exception:
                pass
        heading = (
            f"{emoji.get('clock')} Panel Not Open Yet"
            if sched_state == "upcoming"
            else f"{emoji.get('lock')} Role Panel Closed"
        )
        return await interaction.followup.send(
            view=ui.card(
                heading,
                reason,
                color=ui.YELLOW if sched_state == "upcoming" else ui.RED,
            ),
            ephemeral=True,
        )

    # 1. Gate checks
    if panel.required_role_id and not any(r.id == panel.required_role_id for r in member.roles):
        _safe_record_stats(bot, panel.panel_id, clicks=1, denied=1)
        await _send_audit_log(
            guild,
            panel,
            member,
            action="deny",
            roles=picked_roles_for_log,
            reason=f"Missing required role <@&{panel.required_role_id}>",
        )
        return await interaction.followup.send(
            view=ui.card(
                f"{emoji.get('lock')} Role Required",
                f"You need <@&{panel.required_role_id}> to use this panel.",
                color=ui.RED,
            ),
            ephemeral=True,
        )
    if panel.blocked_role_id and any(r.id == panel.blocked_role_id for r in member.roles):
        _safe_record_stats(bot, panel.panel_id, clicks=1, denied=1)
        await _send_audit_log(
            guild,
            panel,
            member,
            action="deny",
            roles=picked_roles_for_log,
            reason=f"Blocked by role <@&{panel.blocked_role_id}>",
        )
        return await interaction.followup.send(
            view=ui.card(
                f"{emoji.get('err')} Access Blocked",
                f"Members with <@&{panel.blocked_role_id}> cannot use this panel.",
                color=ui.RED,
            ),
            ephemeral=True,
        )

    # 2. Per-panel click cooldown check (0 = off)
    if panel.cooldown_seconds > 0:
        rem = get_rolemenu_cooldowns(bot).remaining(
            guild.id,
            panel.panel_id,
            member.id,
            panel.cooldown_seconds,
            now=now_mono,
        )
        if rem > 0:
            wait_str = timeutil.format_duration(max(1, math.ceil(rem)))
            _safe_record_stats(bot, panel.panel_id, clicks=1, denied=1)
            await _send_audit_log(
                guild,
                panel,
                member,
                action="deny",
                roles=picked_roles_for_log,
                reason=f"Cooldown active ({wait_str} remaining)",
            )
            return await interaction.followup.send(
                view=ui.warn(
                    f"Please wait **{wait_str}** before using this role panel again."
                ),
                ephemeral=True,
            )

    # 3. Validate picked IDs against SQLite state
    allowed_ids = set(panel.role_ids)
    bot_top = guild.me.top_role
    valid_picked: list[discord.Role] = []
    failed: list[str] = []

    for rid in picked_ids:
        if rid not in allowed_ids:
            continue
        role = guild.get_role(rid)
        if not role or role.managed or role.is_default() or role >= bot_top:
            if role:
                failed.append(role.name)
            continue
        valid_picked.append(role)

    if not valid_picked and not failed:
        _safe_record_stats(bot, panel.panel_id, clicks=1)
        return await interaction.followup.send(view=ui.warn("No assignable roles selected."), ephemeral=True)

    member_role_ids = {r.id for r in member.roles}
    panel_roles_held = [
        r for r in (guild.get_role(rid) for rid in allowed_ids)
        if r is not None and r.id in member_role_ids and not r.managed and r < bot_top
    ]

    to_add: list[discord.Role] = []
    to_remove: list[discord.Role] = []
    to_extend: list[tuple[discord.Role, int]] = []
    limit_blocked_roles: list[discord.Role] = []
    entry_map = {e.role_id: e for e in panel.entries}

    if panel.mode == "switch":
        chosen = valid_picked[0]
        if chosen.id in member_role_ids:
            # Clicking/picking your active unique role clears it
            to_remove.append(chosen)
        else:
            to_add.append(chosen)
            for held in panel_roles_held:
                if held.id != chosen.id:
                    to_remove.append(held)

    elif panel.mode == "add_only":
        held_count = len(panel_roles_held)
        for role in valid_picked:
            if role.id in member_role_ids:
                ent = entry_map.get(role.id)
                if ent is not None and ent.duration_seconds > 0:
                    to_extend.append((role, ent.duration_seconds))
                continue
            if panel.max_roles > 0 and (held_count + len(to_add)) >= panel.max_roles:
                limit_blocked_roles.append(role)
                continue
            to_add.append(role)

    elif panel.mode == "remove_only":
        for role in valid_picked:
            if role.id in member_role_ids:
                to_remove.append(role)

    else:  # toggle
        # First process removals so freeing a slot counts toward max_roles
        for role in valid_picked:
            if role.id in member_role_ids:
                to_remove.append(role)
        projected = len(panel_roles_held) - len(to_remove)
        for role in valid_picked:
            if role.id not in member_role_ids:
                if panel.max_roles > 0 and (projected + len(to_add)) >= panel.max_roles:
                    limit_blocked_roles.append(role)
                    continue
                to_add.append(role)

    actually_removed_own: list[discord.Role] = []
    actually_added: list[discord.Role] = []
    actually_removed_exclusive: list[discord.Role] = []
    added: list[str] = []
    removed: list[str] = []
    extended: list[str] = []
    temp_added_notes: list[str] = []

    if to_remove:
        try:
            await member.remove_roles(*to_remove, reason=f"Role Studio panel #{panel.panel_id}")
            actually_removed_own.extend(to_remove)
            removed.extend(r.mention for r in to_remove)
        except discord.HTTPException:
            for r in to_remove:
                try:
                    await member.remove_roles(r, reason=f"Role Studio panel #{panel.panel_id}")
                    actually_removed_own.append(r)
                    removed.append(r.mention)
                except discord.HTTPException:
                    failed.append(r.name)

    if to_add:
        try:
            await member.add_roles(*to_add, reason=f"Role Studio panel #{panel.panel_id}")
            actually_added.extend(to_add)
        except discord.HTTPException:
            for r in to_add:
                try:
                    await member.add_roles(r, reason=f"Role Studio panel #{panel.panel_id}")
                    actually_added.append(r)
                except discord.HTTPException:
                    failed.append(r.name)

    # 3b. Record/extend/clear temporary role expiries (failure-isolated)
    store = _get_store_if_available(bot)
    for r in actually_removed_own:
        if store is not None:
            try:
                store.clear_temp_role(guild.id, member.id, r.id)
            except Exception:
                pass

    for r in actually_added:
        ent = entry_map.get(r.id)
        dur = ent.duration_seconds if ent is not None else 0
        if dur > 0:
            rec = None
            if store is not None:
                try:
                    rec = store.record_temp_role(
                        guild.id,
                        member.id,
                        r.id,
                        panel.panel_id,
                        dur,
                        now=now_ts,
                    )
                except Exception:
                    rec = None
            exp_ts = rec.expires_at if rec is not None else ((int(time.time()) if now_ts is None else int(now_ts)) + dur)
            added.append(f"{r.mention} (expires <t:{exp_ts}:R>)")
            temp_added_notes.append(f"{r.name}: {timeutil.format_duration(dur)}")
        else:
            if store is not None:
                try:
                    store.clear_temp_role(guild.id, member.id, r.id)
                except Exception:
                    pass
            added.append(r.mention)

    for r, dur in to_extend:
        rec = None
        if store is not None:
            try:
                rec = store.record_temp_role(
                    guild.id,
                    member.id,
                    r.id,
                    panel.panel_id,
                    dur,
                    now=now_ts,
                )
            except Exception:
                rec = None
        exp_ts = rec.expires_at if rec is not None else ((int(time.time()) if now_ts is None else int(now_ts)) + dur)
        extended.append(f"{r.mention} (expires <t:{exp_ts}:R>)")

    # 4. Exclusive group across panels: when a member gains a role, remove held roles from peer panels in same group
    peer_removed_map: dict[int, tuple[RolePanel, list[discord.Role]]] = {}
    if actually_added and panel.exclusive_group.strip():
        if store is not None:
            try:
                peers = store.list_group_peers(
                    guild.id,
                    panel.exclusive_group,
                    exclude_panel_id=panel.panel_id,
                )
            except Exception:
                peers = []

            gained_ids = {r.id for r in actually_added}
            already_removed_ids = {r.id for r in actually_removed_own}
            peer_role_owners: dict[int, list[RolePanel]] = {}
            for peer in peers:
                for rid in peer.role_ids:
                    if rid in gained_ids or rid in already_removed_ids:
                        continue
                    peer_role_owners.setdefault(rid, []).append(peer)

            if peer_role_owners:
                current_held = {r.id: r for r in member.roles}
                exclusive_to_remove: list[discord.Role] = []
                for rid in peer_role_owners:
                    role = current_held.get(rid)
                    if role is None:
                        continue
                    if role.managed or role.is_default() or role >= bot_top:
                        continue
                    exclusive_to_remove.append(role)

                if exclusive_to_remove:
                    try:
                        await member.remove_roles(
                            *exclusive_to_remove,
                            reason=f"Role Studio exclusive group '{panel.exclusive_group}' (panel #{panel.panel_id})",
                        )
                        actually_removed_exclusive.extend(exclusive_to_remove)
                        removed.extend(r.mention for r in exclusive_to_remove)
                    except discord.HTTPException:
                        for r in exclusive_to_remove:
                            try:
                                await member.remove_roles(
                                    r,
                                    reason=f"Role Studio exclusive group '{panel.exclusive_group}' (panel #{panel.panel_id})",
                                )
                                actually_removed_exclusive.append(r)
                                removed.append(r.mention)
                            except discord.HTTPException:
                                failed.append(r.name)

                    for r in actually_removed_exclusive:
                        try:
                            store.clear_temp_role(guild.id, member.id, r.id)
                        except Exception:
                            pass
                        for owner_peer in peer_role_owners.get(r.id, ()):
                            if owner_peer.panel_id not in peer_removed_map:
                                peer_removed_map[owner_peer.panel_id] = (owner_peer, [])
                            peer_removed_map[owner_peer.panel_id][1].append(r)

    # 5. Mark cooldown after role changes
    if panel.cooldown_seconds > 0 and (actually_added or actually_removed_own or actually_removed_exclusive or extended):
        get_rolemenu_cooldowns(bot).mark(guild.id, panel.panel_id, member.id, now=now_mono)

    # 6. Record analytics (failure-isolated)
    _safe_record_stats(
        bot,
        panel.panel_id,
        clicks=1,
        grants=len(actually_added),
        removals=len(actually_removed_own),
        denied=len(limit_blocked_roles),
        granted_role_ids=[r.id for r in actually_added],
    )
    for peer_pid, (_peer_panel, peer_roles) in peer_removed_map.items():
        _safe_record_stats(bot, peer_pid, removals=len(peer_roles))

    # 7. Audit logs (failure-isolated)
    if actually_removed_own:
        await _send_audit_log(guild, panel, member, action="remove", roles=actually_removed_own)
    if actually_removed_exclusive:
        excl_reason = f"Exclusive group `{panel.exclusive_group}`"
        await _send_audit_log(
            guild,
            panel,
            member,
            action="remove",
            roles=actually_removed_exclusive,
            reason=excl_reason,
        )
        for _peer_pid, (peer_panel, peer_roles) in peer_removed_map.items():
            if peer_panel.log_channel_id and peer_panel.log_channel_id != panel.log_channel_id:
                await _send_audit_log(
                    guild,
                    peer_panel,
                    member,
                    action="remove",
                    roles=peer_roles,
                    reason=excl_reason,
                )
    if actually_added:
        grant_reason = (
            "Temporary (" + ", ".join(temp_added_notes) + ")"
            if temp_added_notes
            else ""
        )
        await _send_audit_log(
            guild,
            panel,
            member,
            action="grant",
            roles=actually_added,
            reason=grant_reason,
        )
    if limit_blocked_roles:
        await _send_audit_log(
            guild,
            panel,
            member,
            action="deny",
            roles=limit_blocked_roles,
            reason=f"Max {panel.max_roles} roles limit reached",
        )

    # 8. Refresh live panel message if member counts are displayed
    if (added or removed) and panel.show_counts and interaction.message:
        try:
            fresh = build_live_panel_view(bot, panel, page=page)
            await interaction.message.edit(view=fresh)
        except discord.HTTPException:
            pass

    limit_blocked = [r.name for r in limit_blocked_roles]
    lines: list[str] = []
    if added:
        lines.append(f"**{emoji.get('on')} Added** {', '.join(added)}")
    if extended:
        lines.append(f"**{emoji.get('clock')} Extended** {', '.join(extended)}")
    if removed:
        lines.append(f"**{emoji.get('off')} Removed** {', '.join(removed)}")
    if limit_blocked:
        lines.append(f"**{emoji.get('warn')} Max `{panel.max_roles}` limit** skipped {', '.join(f'`@{n}`' for n in limit_blocked)}")
    if failed:
        lines.append(f"**{emoji.get('err')} Could not assign** {', '.join(f'`@{n}`' for n in failed)}")

    if not lines:
        if panel.mode == "add_only":
            lines.append("You already have those role(s) (`Add-Only` panel).")
        elif panel.mode == "remove_only":
            lines.append("You don't have those role(s) to remove.")
        else:
            lines.append("No roles changed.")

    color = ui.GREEN if (added or removed or extended) and not limit_blocked else (ui.YELLOW if limit_blocked else ui.ACCENT)
    await interaction.followup.send(
        view=ui.notice("\n".join(lines), color=color),
        ephemeral=True,
    )


# ── 3 Focused Persistent Public Views (Each <= 37 CV2 nodes!) ────────────────


class SectionRolePanelView(ui.PersistentView):
    """Layout 1: CV2 Section Cards — each role gets a styled row + description + inline action button."""

    def build(self) -> None:
        panel_id = self.state.get("panel_id")
        guild_id = self.state.get("guild_id")
        page = max(1, int(self.state.get("page", 1)))
        now_ts = self.state.get("now")
        panel = get_rolemenu_store(self.bot).get(panel_id)
        guild = self.bot.get_guild(guild_id or (panel.guild_id if panel else 0))

        # Boot fallback registration (registers all 8 section slots + pagination + closed button)
        if panel is None:
            rows: list[discord.ui.ViewItem] = [discord.ui.TextDisplay("### Roles")]
            for slot in range(_SEC_PER_PAGE):
                btn = discord.ui.Button(
                    label="Role",
                    style=discord.ButtonStyle.secondary,
                    custom_id=f"aiko:rp:sec:{slot}",
                )
                btn.callback = self._make_slot(slot)
                rows.append(discord.ui.Section(discord.ui.TextDisplay("Role"), accessory=btn))
            p_btn = discord.ui.Button(label="Prev", style=discord.ButtonStyle.secondary, custom_id="aiko:rp:sec:prev")
            p_btn.callback = self._on_prev
            n_btn = discord.ui.Button(label="Next", style=discord.ButtonStyle.secondary, custom_id="aiko:rp:sec:next")
            n_btn.callback = self._on_next
            c_btn = discord.ui.Button(label="Closed", style=discord.ButtonStyle.danger, custom_id="aiko:rp:sec:closed")
            c_btn.callback = self._on_closed
            rows.append(discord.ui.ActionRow(p_btn, n_btn, c_btn))
            self.add_item(discord.ui.Container(*rows, color=ui.ACCENT))
            return

        sched_state = panel.schedule_state(now=now_ts)
        if sched_state != "open":
            closed_items, closed_color = _build_closed_panel_items(
                panel,
                state=sched_state,
                custom_id="aiko:rp:sec:closed",
                on_click=self._on_closed,
                now=now_ts,
            )
            self.add_item(discord.ui.Container(*closed_items, color=closed_color))
            return

        entries = panel.entries[:25]
        total_pages = max(1, math.ceil(len(entries) / _SEC_PER_PAGE))
        page = min(page, total_pages)
        start = (page - 1) * _SEC_PER_PAGE
        chunk = entries[start : start + _SEC_PER_PAGE]

        action_word = {
            "toggle": "Toggle",
            "switch": "Switch",
            "add_only": "Claim",
            "remove_only": "Remove",
        }.get(panel.mode, "Select")

        # Container 1: Niko-style Hero Card
        self.add_item(_build_hero_container(panel))

        # Container 2: Blockquote Role Section Rows
        items: list[discord.ui.ViewItem] = [
            discord.ui.TextDisplay(f"## Roles\n-# {_panel_meta_footer(panel, now=now_ts)}"),
            discord.ui.Separator(divider=True, spacing=discord.SeparatorSpacingSize.large),
        ]

        if not chunk:
            items.append(discord.ui.TextDisplay("> *No roles configured yet.*"))
        else:
            for slot, entry in enumerate(chunk):
                role = guild.get_role(entry.role_id) if guild else None
                name = entry.label.strip() or (role.name if role else f"Role {entry.role_id}")
                em = parse_safe_emoji(entry.emoji)
                em_prefix = f"{em} " if em else ""
                cnt = f" · `{len(role.members)}`" if (panel.show_counts and role is not None) else ""
                dur_tag = (
                    f" · {emoji.get('clock')} `{timeutil.format_duration(entry.duration_seconds)}`"
                    if entry.duration_seconds > 0
                    else ""
                )
                role_mention = role.mention if role else f"**{name}**"
                title_line = (
                    f"> {em_prefix}**{name}** ({role_mention}){cnt}{dur_tag}"
                    if entry.label.strip() and role and entry.label.strip().lower() != role.name.lower()
                    else f"> {em_prefix}**{name}**{cnt}{dur_tag}"
                )
                desc_line = f"\n> - {entry.description}" if entry.description else ""

                btn = discord.ui.Button(
                    label=action_word,
                    emoji=em,
                    style=_STYLE_MAP.get(entry.style, discord.ButtonStyle.secondary),
                    custom_id=f"aiko:rp:sec:{slot}",
                )
                btn.callback = self._make_slot(slot)
                items.append(
                    discord.ui.Section(
                        discord.ui.TextDisplay(f"{title_line}{desc_line}"),
                        accessory=btn,
                    )
                )

        if total_pages > 1:
            p_btn = discord.ui.Button(
                label="Prev",
                emoji=emoji.obj("prev"),
                style=discord.ButtonStyle.secondary,
                custom_id="aiko:rp:sec:prev",
                disabled=page <= 1,
            )
            p_btn.callback = self._on_prev
            ind = discord.ui.Button(
                label=f"{page} / {total_pages}",
                style=discord.ButtonStyle.secondary,
                custom_id="aiko:rp:sec:ind",
                disabled=True,
            )
            n_btn = discord.ui.Button(
                label="Next",
                emoji=emoji.obj("next"),
                style=discord.ButtonStyle.secondary,
                custom_id="aiko:rp:sec:next",
                disabled=page >= total_pages,
            )
            n_btn.callback = self._on_next
            items.append(discord.ui.ActionRow(p_btn, ind, n_btn))

        self.add_item(discord.ui.Container(*items, color=_container_color(panel.color)))

    def _resolve_panel(self, interaction: discord.Interaction) -> RolePanel | None:
        store = get_rolemenu_store(self.bot)
        pid = self.state.get("panel_id")
        if pid:
            return store.get(pid)
        if interaction.message:
            return store.get_by_message(interaction.message.id)
        return None

    async def _on_closed(self, interaction: discord.Interaction) -> None:
        await _handle_closed_button_click(self.bot, interaction, self._resolve_panel(interaction))

    def _recover_page(self, interaction: discord.Interaction) -> int:
        if "page" in self.state:
            return int(self.state["page"])
        if interaction.message and interaction.message.components:
            def _walk(comps):
                for c in comps:
                    if getattr(c, "custom_id", None) == "aiko:rp:sec:ind":
                        lbl = getattr(c, "label", "") or ""
                        first = lbl.split("/")[0].strip()
                        if first.isdigit():
                            return int(first)
                    sub = getattr(c, "children", None) or getattr(c, "components", None) or []
                    found = _walk(sub)
                    if found is not None:
                        return found
                return None

            p = _walk(interaction.message.components)
            if p is not None:
                return p
        return 1

    def _make_slot(self, slot: int):
        async def _cb(interaction: discord.Interaction) -> None:
            panel = self._resolve_panel(interaction)
            if not panel or panel.guild_id != interaction.guild_id:
                return await interaction.response.send_message(view=ui.err("This role panel is no longer active."), ephemeral=True)
            page = self._recover_page(interaction)
            idx = (page - 1) * _SEC_PER_PAGE + slot
            if not 0 <= idx < len(panel.entries):
                return await interaction.response.send_message(view=ui.err("That role button is outdated."), ephemeral=True)
            await apply_role_selection(self.bot, interaction, panel, [panel.entries[idx].role_id], page=page)

        return _cb

    async def _on_prev(self, interaction: discord.Interaction) -> None:
        panel = self._resolve_panel(interaction)
        if not panel:
            return
        cur = self._recover_page(interaction)
        await self.renew(interaction, panel_id=panel.panel_id, guild_id=panel.guild_id, page=max(1, cur - 1))

    async def _on_next(self, interaction: discord.Interaction) -> None:
        panel = self._resolve_panel(interaction)
        if not panel:
            return
        cur = self._recover_page(interaction)
        await self.renew(interaction, panel_id=panel.panel_id, guild_id=panel.guild_id, page=cur + 1)


class ButtonRolePanelView(ui.PersistentView):
    """Layout 2: Button Grid — up to 25 color-coded buttons across 5 rows inside a CV2 Container."""

    def build(self) -> None:
        panel_id = self.state.get("panel_id")
        guild_id = self.state.get("guild_id")
        now_ts = self.state.get("now")
        panel = get_rolemenu_store(self.bot).get(panel_id)
        guild = self.bot.get_guild(guild_id or (panel.guild_id if panel else 0))

        # Boot fallback registration (all 25 button slots + closed button: 33 <= 40)
        if panel is None:
            rows: list[discord.ui.ViewItem] = []
            for r in range(5):
                btns = []
                for c in range(5):
                    idx = r * 5 + c
                    b = discord.ui.Button(label="Role", style=discord.ButtonStyle.secondary, custom_id=f"aiko:rp:btn:{idx}")
                    b.callback = self._make_btn(idx)
                    btns.append(b)
                rows.append(discord.ui.ActionRow(*btns))
            c_btn = discord.ui.Button(label="Closed", style=discord.ButtonStyle.danger, custom_id="aiko:rp:btn:closed")
            c_btn.callback = self._on_closed
            rows.append(discord.ui.ActionRow(c_btn))
            self.add_item(discord.ui.Container(*rows, color=ui.ACCENT))
            return

        sched_state = panel.schedule_state(now=now_ts)
        if sched_state != "open":
            closed_items, closed_color = _build_closed_panel_items(
                panel,
                state=sched_state,
                custom_id="aiko:rp:btn:closed",
                on_click=self._on_closed,
                now=now_ts,
            )
            self.add_item(discord.ui.Container(*closed_items, color=closed_color))
            return

        # Container 1: Niko-style Hero Card
        self.add_item(_build_hero_container(panel))

        # Container 2: Button Grid (up to 25 buttons across 5 ActionRows)
        items: list[discord.ui.ViewItem] = [
            discord.ui.TextDisplay(f"## Choose Roles\n-# {_panel_meta_footer(panel, now=now_ts)}"),
            discord.ui.Separator(divider=True, spacing=discord.SeparatorSpacingSize.large),
        ]

        entries = panel.entries[:25]
        if not entries:
            items.append(discord.ui.TextDisplay("> *No roles configured yet.*"))
        else:
            for start in range(0, len(entries), 5):
                chunk = entries[start : start + 5]
                btns: list[discord.ui.Button] = []
                for offset, entry in enumerate(chunk):
                    idx = start + offset
                    b = discord.ui.Button(
                        label=_entry_label(entry, guild, show_count=panel.show_counts),
                        emoji=parse_safe_emoji(entry.emoji),
                        style=_STYLE_MAP.get(entry.style, discord.ButtonStyle.secondary),
                        custom_id=f"aiko:rp:btn:{idx}",
                    )
                    b.callback = self._make_btn(idx)
                    btns.append(b)
                items.append(discord.ui.ActionRow(*btns))

        self.add_item(discord.ui.Container(*items, color=_container_color(panel.color)))

    def _resolve_panel(self, interaction: discord.Interaction) -> RolePanel | None:
        store = get_rolemenu_store(self.bot)
        pid = self.state.get("panel_id")
        if pid:
            return store.get(pid)
        if interaction.message:
            return store.get_by_message(interaction.message.id)
        return None

    async def _on_closed(self, interaction: discord.Interaction) -> None:
        await _handle_closed_button_click(self.bot, interaction, self._resolve_panel(interaction))

    def _make_btn(self, idx: int):
        async def _cb(interaction: discord.Interaction) -> None:
            panel = self._resolve_panel(interaction)
            if not panel or panel.guild_id != interaction.guild_id:
                return await interaction.response.send_message(view=ui.err("This role panel is no longer active."), ephemeral=True)
            if not 0 <= idx < len(panel.entries):
                return await interaction.response.send_message(view=ui.err("That role button is outdated."), ephemeral=True)
            await apply_role_selection(self.bot, interaction, panel, [panel.entries[idx].role_id])

        return _cb


class DropdownRolePanelView(ui.PersistentView):
    """Layout 3: Dropdown Menu — up to 25 roles with custom emoji & description per option."""

    def build(self) -> None:
        panel_id = self.state.get("panel_id")
        guild_id = self.state.get("guild_id")
        now_ts = self.state.get("now")
        panel = get_rolemenu_store(self.bot).get(panel_id)
        guild = self.bot.get_guild(guild_id or (panel.guild_id if panel else 0))

        if panel is None:
            sel = discord.ui.Select(
                placeholder="Choose roles...",
                options=[discord.SelectOption(label="Role", value="0")],
                custom_id="aiko:rp:dd",
            )
            sel.callback = self._on_pick
            c_btn = discord.ui.Button(label="Closed", style=discord.ButtonStyle.danger, custom_id="aiko:rp:dd:closed")
            c_btn.callback = self._on_closed
            self.add_item(
                discord.ui.Container(
                    discord.ui.ActionRow(sel),
                    discord.ui.ActionRow(c_btn),
                    color=ui.ACCENT,
                )
            )
            return

        sched_state = panel.schedule_state(now=now_ts)
        if sched_state != "open":
            closed_items, closed_color = _build_closed_panel_items(
                panel,
                state=sched_state,
                custom_id="aiko:rp:dd:closed",
                on_click=self._on_closed,
                now=now_ts,
            )
            self.add_item(discord.ui.Container(*closed_items, color=closed_color))
            return

        options: list[discord.SelectOption] = []
        for entry in panel.entries[:25]:
            role = guild.get_role(entry.role_id) if guild else None
            if guild and (not role or role.managed or role.is_default()):
                continue
            lbl = _entry_label(entry, guild, show_count=panel.show_counts)
            if entry.description:
                desc = entry.description
            elif entry.duration_seconds > 0:
                desc = f"Temporary · {timeutil.format_duration(entry.duration_seconds)}"
            elif role:
                desc = f"@{role.name}"
            else:
                desc = None
            options.append(
                discord.SelectOption(
                    label=lbl[:100],
                    value=str(entry.role_id),
                    description=desc[:100] if desc else None,
                    emoji=parse_safe_emoji(entry.emoji),
                )
            )

        has_opts = bool(options)
        if not options:
            options = [discord.SelectOption(label="No roles configured", value="0")]

        if panel.mode == "switch":
            max_vals = 1
        elif panel.max_roles > 0:
            max_vals = min(len(options), panel.max_roles)
        else:
            max_vals = len(options)

        sel = discord.ui.Select(
            placeholder=(panel.placeholder or "Choose roles...")[:100],
            options=options,
            min_values=1,
            max_values=max(1, max_vals),
            disabled=not has_opts,
            custom_id="aiko:rp:dd",
        )
        sel.callback = self._on_pick

        # Container 1: Niko-style Hero Card
        self.add_item(_build_hero_container(panel))

        # Container 2: Role Directory + Dropdown Menu
        preview_lines: list[str] = []
        for entry in panel.entries[:12]:
            role = guild.get_role(entry.role_id) if guild else None
            if guild and (not role or role.managed or role.is_default()):
                continue
            em = parse_safe_emoji(entry.emoji)
            em_p = f"{em} " if em else ""
            lbl = _entry_label(entry, guild, show_count=panel.show_counts)
            note = f" — {entry.description}" if entry.description else ""
            preview_lines.append(f"> - {em_p}**{lbl}**{note}")

        items: list[discord.ui.ViewItem] = [
            discord.ui.TextDisplay(f"## Select Roles\n-# {_panel_meta_footer(panel, now=now_ts)}"),
            discord.ui.Separator(divider=True, spacing=discord.SeparatorSpacingSize.large),
        ]
        if preview_lines:
            extra = f"\n> - *+{len(panel.entries) - len(preview_lines)} more in menu*" if len(panel.entries) > len(preview_lines) else ""
            items.append(discord.ui.TextDisplay("\n".join(preview_lines) + extra))
        items.append(discord.ui.ActionRow(sel))
        self.add_item(discord.ui.Container(*items, color=_container_color(panel.color)))

    def _resolve_panel(self, interaction: discord.Interaction) -> RolePanel | None:
        store = get_rolemenu_store(self.bot)
        pid = self.state.get("panel_id")
        if pid:
            return store.get(pid)
        if interaction.message:
            return store.get_by_message(interaction.message.id)
        return None

    async def _on_closed(self, interaction: discord.Interaction) -> None:
        await _handle_closed_button_click(self.bot, interaction, self._resolve_panel(interaction))

    async def _on_pick(self, interaction: discord.Interaction) -> None:
        panel = self._resolve_panel(interaction)
        if not panel or panel.guild_id != interaction.guild_id:
            return await interaction.response.send_message(view=ui.err("This role panel is no longer active."), ephemeral=True)
        raw_vals = interaction.data.get("values", []) if interaction.data else []
        picked = [int(v) for v in raw_vals if isinstance(v, str) and v.isdigit() and v != "0"]
        await apply_role_selection(self.bot, interaction, panel, picked, is_dropdown=True)


def build_live_panel_view(
    bot,
    panel: RolePanel,
    *,
    page: int = 1,
    now: int | None = None,
) -> ui.PersistentView:
    extra: dict = {}
    if now is not None:
        extra["now"] = int(now)
    if panel.layout == "buttons":
        return ButtonRolePanelView(bot, panel_id=panel.panel_id, guild_id=panel.guild_id, **extra)
    if panel.layout == "dropdown":
        return DropdownRolePanelView(bot, panel_id=panel.panel_id, guild_id=panel.guild_id, **extra)
    return SectionRolePanelView(bot, panel_id=panel.panel_id, guild_id=panel.guild_id, page=page, **extra)


# ── Studio Modals ────────────────────────────────────────────────────────────


class DesignModal(discord.ui.DesignerModal):
    def __init__(self, studio: "RoleStudioView"):
        self.studio = studio
        p = studio.panel
        cur_hex = f"{p.color:06X}"

        self.title_in = discord.ui.InputText(value=p.title, max_length=120)
        self.desc_in = discord.ui.InputText(
            style=discord.InputTextStyle.paragraph,
            value=p.description,
            max_length=1200,
            required=False,
        )
        self.footer_in = discord.ui.InputText(value=p.footer, max_length=160, required=False)
        self.color_in = discord.ui.RadioGroup(
            options=[
                discord.RadioGroupOption(label=lbl, value=hx, default=(cur_hex == hx))
                for lbl, hx in _COLOR_PRESETS
            ],
            required=False,
        )
        self.hex_in = discord.ui.InputText(
            placeholder="Optional custom hex e.g. #FF77AA",
            max_length=16,
            required=False,
        )
        super().__init__(
            discord.ui.Label("Panel Title", self.title_in),
            discord.ui.Label("Description (Markdown supported)", self.desc_in),
            discord.ui.Label("Footer", self.footer_in),
            discord.ui.Label("Accent Color", self.color_in),
            discord.ui.Label("Custom Hex Override", self.hex_in),
            title="Panel Text & Color",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        p = self.studio.panel
        p.title = (self.title_in.value or "Pick Your Roles").strip()[:120]
        p.description = (self.desc_in.value or "").strip()[:1200]
        p.footer = (self.footer_in.value or "").strip()[:160]
        raw_hex = (self.hex_in.value or "").strip()
        if raw_hex:
            try:
                p.color = parse_color(raw_hex)
            except ValueError as err:
                return await interaction.response.send_message(view=ui.err(str(err)), ephemeral=True)
        elif self.color_in.value:
            p.color = int(self.color_in.value, 16)
        await self.studio.refresh(interaction, status="Updated text & accent color.")


class MediaModal(discord.ui.DesignerModal):
    def __init__(self, studio: "RoleStudioView"):
        self.studio = studio
        p = studio.panel

        self.thumb_in = discord.ui.InputText(
            placeholder="https://... (top-right thumbnail)",
            value=p.thumbnail_url,
            max_length=MAX_URL_LENGTH,
            required=False,
        )
        self.banner_in = discord.ui.InputText(
            placeholder="https://... (banner image URL)",
            value=p.banner_url,
            max_length=MAX_URL_LENGTH,
            required=False,
        )
        self.banner_up = discord.ui.FileUpload(min_values=0, max_values=1, required=False)
        self.placeholder_in = discord.ui.InputText(
            placeholder="Dropdown placeholder text",
            value=p.placeholder,
            max_length=80,
            required=False,
        )
        self.counts_in = discord.ui.Checkbox(default=p.show_counts)

        super().__init__(
            discord.ui.Label("Thumbnail URL", self.thumb_in),
            discord.ui.Label("Banner Image URL", self.banner_in),
            discord.ui.Label("Or Upload Banner Image", self.banner_up),
            discord.ui.Label("Dropdown Placeholder", self.placeholder_in),
            discord.ui.Label("Show Live Member Counts", self.counts_in, description="e.g. Gamer (42)"),
            title="Media & Display Options",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        p = self.studio.panel
        raw_thumb = (self.thumb_in.value or "").strip()
        up = self.banner_up.values or []
        raw_banner = up[0].url if up else (self.banner_in.value or "").strip()
        try:
            thumb_url = validate_http_url(raw_thumb, max_length=MAX_URL_LENGTH)
            banner_url = validate_http_url(raw_banner, max_length=MAX_URL_LENGTH)
        except ValueError as err:
            return await interaction.response.send_message(view=ui.err(str(err)), ephemeral=True)

        p.thumbnail_url = thumb_url
        p.banner_url = banner_url
        p.placeholder = (self.placeholder_in.value or "Choose roles...").strip()[:80]
        p.show_counts = bool(self.counts_in.value)
        await self.studio.refresh(interaction, status="Updated media & display options.")


class StyleRoleModal(discord.ui.DesignerModal):
    def __init__(self, studio: "RoleStudioView", entry_idx: int, role_name: str):
        self.studio = studio
        self.entry_idx = entry_idx
        e = studio.panel.entries[entry_idx]

        self.label_in = discord.ui.InputText(
            placeholder=f"Defaults to {role_name}",
            value=e.label or role_name,
            max_length=70,
            required=False,
        )
        self.emoji_in = discord.ui.InputText(
            placeholder="Unicode emoji (🔥) or custom (<:name:id>)",
            value=e.emoji,
            max_length=64,
            required=False,
        )
        self.desc_in = discord.ui.InputText(
            placeholder="Short description shown on Section Cards & Dropdown",
            value=e.description,
            max_length=100,
            required=False,
        )
        self.style_in = discord.ui.RadioGroup(
            options=[
                discord.RadioGroupOption(label="Gray (Secondary)", value="secondary", default=e.style == "secondary"),
                discord.RadioGroupOption(label="Blurple (Primary)", value="primary", default=e.style == "primary"),
                discord.RadioGroupOption(label="Green (Success)", value="success", default=e.style == "success"),
                discord.RadioGroupOption(label="Red (Danger)", value="danger", default=e.style == "danger"),
            ]
        )
        self.duration_in = discord.ui.InputText(
            placeholder="e.g. 7d, 12h, 30m (blank or 0 = permanent)",
            value=timeutil.format_duration(e.duration_seconds) if e.duration_seconds > 0 else "",
            max_length=32,
            required=False,
        )

        super().__init__(
            discord.ui.Label("Label", self.label_in),
            discord.ui.Label("Emoji", self.emoji_in),
            discord.ui.Label("Description", self.desc_in),
            discord.ui.Label("Button Color", self.style_in),
            discord.ui.Label(
                "Temp Duration (0 = permanent)",
                self.duration_in,
                description="Auto-removes role after e.g. 30m, 12h, 7d (max 365d)",
            ),
            title=f"Style @{role_name}"[:45],
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        entries = self.studio.panel.entries
        if not 0 <= self.entry_idx < len(entries):
            return await interaction.response.send_message(view=ui.err("Role entry no longer exists."), ephemeral=True)

        raw_em = (self.emoji_in.value or "").strip()
        if raw_em and parse_safe_emoji(raw_em) is None:
            return await interaction.response.send_message(
                view=ui.err("Invalid emoji — use a standard Unicode emoji (e.g. `🔥`) or custom `<:name:id>`."),
                ephemeral=True,
            )

        try:
            dur_seconds = parse_entry_duration(self.duration_in.value)
        except ValueError as err:
            return await interaction.response.send_message(
                view=ui.err(f"Invalid duration: {err}"),
                ephemeral=True,
            )

        e = entries[self.entry_idx]
        e.label = (self.label_in.value or "").strip()[:70]
        e.emoji = raw_em
        e.description = (self.desc_in.value or "").strip()[:100]
        e.style = self.style_in.value or "secondary"
        e.duration_seconds = dur_seconds

        dur_note = f" (temp `{timeutil.format_duration(dur_seconds)}`)" if dur_seconds > 0 else ""
        await self.studio.refresh(interaction, status=f"Styled `{e.label or e.role_id}`{dur_note}.")


class ReorderRoleModal(discord.ui.DesignerModal):
    def __init__(self, studio: "RoleStudioView"):
        self.studio = studio
        count = len(studio.panel.entries)
        self.from_in = discord.ui.InputText(
            placeholder=f"Current slot number (1–{count})",
            max_length=3,
        )
        self.to_in = discord.ui.InputText(
            placeholder=f"New slot number (1–{count})",
            max_length=3,
        )
        super().__init__(
            discord.ui.Label("Move Role From Position", self.from_in),
            discord.ui.Label("Move To Position", self.to_in),
            title="Reorder Panel Roles",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        entries = self.studio.panel.entries
        count = len(entries)
        raw_from = (self.from_in.value or "").strip()
        raw_to = (self.to_in.value or "").strip()
        if not raw_from.isdigit() or not raw_to.isdigit():
            return await interaction.response.send_message(
                view=ui.err(f"Enter whole numbers between `1` and `{count}`."),
                ephemeral=True,
            )
        src = int(raw_from) - 1
        dst = int(raw_to) - 1
        if not (0 <= src < count and 0 <= dst < count):
            return await interaction.response.send_message(
                view=ui.err(f"Positions must be between `1` and `{count}`."),
                ephemeral=True,
            )
        moved = entries.pop(src)
        entries.insert(dst, moved)
        await self.studio.refresh(
            interaction,
            status=f"Moved `{moved.label or moved.role_id}` from #{src + 1} to #{dst + 1}.",
        )


class ScheduleModal(discord.ui.DesignerModal):
    def __init__(self, studio: "RoleStudioView"):
        self.studio = studio
        p = studio.panel
        self.opens_in = discord.ui.InputText(
            placeholder="e.g. 2h, 'in 2h for 3d', or 'clear' (blank = keep)",
            max_length=64,
            required=False,
        )
        self.closes_in = discord.ui.InputText(
            placeholder="e.g. 3d, 'for 3d', or 'clear' (blank = keep)",
            max_length=64,
            required=False,
        )
        self.clear_chk = discord.ui.Checkbox(default=False)
        super().__init__(
            discord.ui.Label(
                "Opens In (or 'in 2h for 3d' shorthand)",
                self.opens_in,
                description=f"Current: {'set' if p.opens_at else 'immediate'}",
            ),
            discord.ui.Label(
                "Closes In (from now, or 'for 3d' after open)",
                self.closes_in,
                description=f"Current: {'set' if p.closes_at else 'never closes'}",
            ),
            discord.ui.Label(
                "Clear Schedule",
                self.clear_chk,
                description="Check to remove both open and close times (always open)",
            ),
            title="Panel Schedule Window",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        p = self.studio.panel
        if self.clear_chk.value:
            p.opens_at = None
            p.closes_at = None
            return await self.studio.refresh(interaction, status="Cleared panel schedule (always open).")

        try:
            opens_at, closes_at = parse_schedule_inputs(
                self.opens_in.value or "",
                self.closes_in.value or "",
                existing_opens_at=p.opens_at,
                existing_closes_at=p.closes_at,
            )
        except ValueError as err:
            return await interaction.response.send_message(
                view=ui.err(f"Invalid schedule: {err}"),
                ephemeral=True,
            )

        p.opens_at = opens_at
        p.closes_at = closes_at
        await self.studio.refresh(
            interaction,
            status=f"Updated schedule: {_schedule_summary_md(p)}.",
        )


class MaxRolesModal(discord.ui.DesignerModal):
    def __init__(self, studio: "RoleStudioView"):
        self.studio = studio
        p = studio.panel
        self.max_in = discord.ui.InputText(
            placeholder="0 = unlimited, or 1–25",
            value=str(p.max_roles),
            max_length=3,
            required=False,
        )
        self.cooldown_in = discord.ui.InputText(
            placeholder=f"0 = off, or 1–{MAX_COOLDOWN_SECONDS}",
            value=str(p.cooldown_seconds),
            max_length=6,
            required=False,
        )
        self.group_in = discord.ui.InputText(
            placeholder="Optional group name (e.g. teams, colors) — blank = none",
            value=p.exclusive_group,
            max_length=MAX_EXCLUSIVE_GROUP,
            required=False,
        )
        super().__init__(
            discord.ui.Label("Max Roles per Member (0 = unlimited)", self.max_in),
            discord.ui.Label("Click Cooldown in Seconds (0 = off)", self.cooldown_in),
            discord.ui.Label(
                "Exclusive Group Across Panels",
                self.group_in,
                description="Gaining a role here removes roles from other panels in the same group",
            ),
            title="Panel Limits, Cooldown & Group",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        raw_max = (self.max_in.value or "0").strip() or "0"
        if not raw_max.isdigit() or not (0 <= int(raw_max) <= 25):
            return await interaction.response.send_message(view=ui.err("Max roles must be a whole number (0–25)."), ephemeral=True)

        raw_cd = (self.cooldown_in.value or "0").strip() or "0"
        if not raw_cd.isdigit() or not (0 <= int(raw_cd) <= MAX_COOLDOWN_SECONDS):
            return await interaction.response.send_message(
                view=ui.err(f"Cooldown must be a whole number (0–{MAX_COOLDOWN_SECONDS})."),
                ephemeral=True,
            )

        group = (self.group_in.value or "").strip()[:MAX_EXCLUSIVE_GROUP]
        self.studio.panel.max_roles = int(raw_max)
        self.studio.panel.cooldown_seconds = int(raw_cd)
        self.studio.panel.exclusive_group = group
        cd_lbl = timeutil.format_duration(int(raw_cd)) if int(raw_cd) > 0 else "off"
        grp_lbl = group or "none"
        await self.studio.refresh(
            interaction,
            status=f"Updated rules: max `{int(raw_max) or 'unlimited'}`, cooldown `{cd_lbl}`, group `{grp_lbl}`.",
        )


class ImportPanelModal(discord.ui.DesignerModal):
    def __init__(self, bot, *, studio: "RoleStudioView | None" = None, channel_id: int | None = None):
        self.bot = bot
        self.studio = studio
        self.channel_id = channel_id or (studio.channel_id if studio else None)
        self.file_in = discord.ui.FileUpload(min_values=0, max_values=1, required=False)
        self.json_in = discord.ui.InputText(
            style=discord.InputTextStyle.paragraph,
            placeholder='{"schema_version": 1, "title": "...", "entries": [...]}',
            max_length=4000,
            required=False,
        )
        super().__init__(
            discord.ui.Label(
                "Upload Panel JSON File",
                self.file_in,
                description="Exported via /roles export (optional if pasting JSON below)",
            ),
            discord.ui.Label(
                "Or Paste Panel JSON",
                self.json_in,
                description="Creates a brand-new panel in this server",
            ),
            title="Import Role Panel Config",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        if not guild:
            return await interaction.response.send_message(view=ui.err("Server only."), ephemeral=True)

        files = self.file_in.values or []
        pasted = (self.json_in.value or "").strip()
        if not files and not pasted:
            return await interaction.response.send_message(
                view=ui.warn("Upload a JSON file or paste exported JSON to import."),
                ephemeral=True,
            )

        await interaction.response.defer(ephemeral=True)

        raw_payload: bytes | str
        if files:
            att = files[0]
            if att.size > MAX_IMPORT_BYTES:
                return await interaction.followup.send(
                    view=ui.err(f"Import file too large (max {MAX_IMPORT_BYTES // 1024} KB)."),
                    ephemeral=True,
                )
            try:
                raw_payload = await att.read()
            except discord.HTTPException as err:
                return await interaction.followup.send(
                    view=ui.err(f"Failed to read uploaded file (`{err.status}`)."),
                    ephemeral=True,
                )
        else:
            raw_payload = pasted

        store = get_rolemenu_store(self.bot)
        try:
            created = import_panel_config(
                store,
                guild,
                raw_payload,
                channel_id=self.channel_id or interaction.channel_id,
            )
        except ValueError as err:
            return await interaction.followup.send(view=ui.err(f"Import failed: {err}"), ephemeral=True)

        if self.studio is not None:
            self.studio.panel = created
            if created.channel_id:
                self.studio.channel_id = created.channel_id
            await self.studio.refresh(
                interaction,
                tab="build",
                status=f"Imported new Panel #{created.panel_id} (`{len(created.entries)}` roles) — click **Publish Panel**!",
            )
            return

        await interaction.followup.send(
            view=ui.card(
                f"{emoji.get('ok')} Role Panel Imported",
                f"Created new Panel **#{created.panel_id} {created.title}** "
                f"(`{LAYOUT_META[created.layout][0]}` · `{MODE_META[created.mode][0]}` · `{len(created.entries)}` roles).\n"
                "Open `/roles edit` to preview and publish it!",
                color=ui.GREEN,
            ),
            ephemeral=True,
        )


# ── Live-Preview Two-Container CV2 Role Studio ───────────────────────────────


def _build_preview_container(
    panel: RolePanel,
    guild: discord.Guild | None,
    *,
    now: int | None = None,
) -> discord.ui.Container:
    """Faithful live CV2 preview capped strictly <= 17 nodes so Studio stays well below 40."""
    sched_state = panel.schedule_state(now=now)
    if sched_state != "open":
        closed_items, closed_color = _build_closed_panel_items(
            panel,
            state=sched_state,
            preview=True,
            now=now,
        )
        return discord.ui.Container(*closed_items, color=closed_color)

    items: list[discord.ui.ViewItem] = _header_items(panel)
    items.append(discord.ui.Separator(divider=True, spacing=discord.SeparatorSpacingSize.large))

    entries = panel.entries[:25]
    if not entries:
        items.append(discord.ui.TextDisplay("> *Pick roles below or load a **Starter Pack** to preview live.*"))
    elif panel.layout == "sections":
        action_word = {"toggle": "Toggle", "switch": "Switch", "add_only": "Claim", "remove_only": "Remove"}.get(panel.mode, "Select")
        for entry in entries[:3]:
            role = guild.get_role(entry.role_id) if guild else None
            name = entry.label.strip() or (role.name if role else f"Role {entry.role_id}")
            em = parse_safe_emoji(entry.emoji)
            em_p = f"{em} " if em else ""
            cnt = f" · `{len(role.members)}`" if (panel.show_counts and role) else ""
            dur_tag = (
                f" · {emoji.get('clock')} `{timeutil.format_duration(entry.duration_seconds)}`"
                if entry.duration_seconds > 0
                else ""
            )
            desc = f"\n> - {entry.description}" if entry.description else ""
            items.append(
                discord.ui.Section(
                    discord.ui.TextDisplay(f"> {em_p}**{name}**{cnt}{dur_tag}{desc}"),
                    accessory=discord.ui.Button(
                        label=action_word,
                        emoji=em,
                        style=_STYLE_MAP.get(entry.style, discord.ButtonStyle.secondary),
                        disabled=True,
                    ),
                )
            )
        if len(entries) > 3:
            items.append(discord.ui.TextDisplay(f"-# +{len(entries) - 3} more role rows will appear when posted"))

    elif panel.layout == "buttons":
        shown = entries[:5]
        items.append(
            discord.ui.ActionRow(
                *(
                    discord.ui.Button(
                        label=_entry_label(e, guild, show_count=panel.show_counts),
                        emoji=parse_safe_emoji(e.emoji),
                        style=_STYLE_MAP.get(e.style, discord.ButtonStyle.secondary),
                        disabled=True,
                    )
                    for e in shown
                )
            )
        )
        if len(entries) > 5:
            items.append(discord.ui.TextDisplay(f"-# +{len(entries) - 5} more buttons (all {len(entries)} shown when posted)"))

    else:  # dropdown
        opts = [
            discord.SelectOption(
                label=_entry_label(e, guild, show_count=panel.show_counts)[:100],
                value=str(e.role_id),
                description=(
                    e.description
                    or (f"Temporary · {timeutil.format_duration(e.duration_seconds)}" if e.duration_seconds > 0 else "")
                )[:100]
                or None,
                emoji=parse_safe_emoji(e.emoji),
            )
            for e in entries[:25]
        ]
        items.append(
            discord.ui.ActionRow(
                discord.ui.Select(
                    placeholder=(panel.placeholder or "Choose roles...")[:100],
                    options=opts,
                    disabled=True,
                )
            )
        )

    items.append(discord.ui.TextDisplay(f"-# LIVE PREVIEW · {_panel_meta_footer(panel, now=now)}"))
    return discord.ui.Container(*items, color=_container_color(panel.color))


class RoleStudioView(discord.ui.DesignerView):
    """
    Live-preview CV2 Role Panel Studio.
    Container 1 = Live preview of the exact panel.
    Container 2 = Tabbed control deck (Build / Style / Gates / Packs / Live Panels).
    """

    def __init__(
        self,
        bot,
        *,
        owner_id: int,
        guild_id: int,
        channel_id: int,
        panel: RolePanel | None = None,
        tab: str = "build",
        status: str = "",
    ):
        super().__init__(timeout=900)
        self.bot = bot
        self.owner_id = owner_id
        self.guild_id = guild_id
        self.channel_id = channel_id
        self.panel = panel or RolePanel(panel_id=0, guild_id=guild_id, channel_id=channel_id, color=0)
        self.tab = tab  # build | style | gates | packs | manage
        self.status = status
        self._build()

    def _build(self) -> None:
        self.clear_items()
        guild = self.bot.get_guild(self.guild_id)

        # Container 1: Live Preview
        self.add_item(_build_preview_container(self.panel, guild))

        # Container 2: Control Deck
        editing_live = bool(self.panel.panel_id and self.panel.message_id)
        pub_btn = discord.ui.Button(
            label="Update Live Panel" if editing_live else "Publish Panel",
            emoji=emoji.obj("send"),
            style=discord.ButtonStyle.success,
            disabled=not self.panel.entries,
        )
        pub_btn.callback = self._on_publish

        layout_lbl = LAYOUT_META[self.panel.layout][0]
        mode_lbl = MODE_META[self.panel.mode][0]
        if editing_live:
            tag = f"Editing Panel #{self.panel.panel_id}"
        elif self.panel.panel_id:
            tag = f"Draft Panel #{self.panel.panel_id}"
        else:
            tag = "New Draft"
        target_ch = self.panel.channel_id or self.channel_id

        header_lines = [
            f"### {emoji.get('settings')} Role Studio · {tag}",
            f"**Layout** `{layout_lbl}` · **Mode** `{mode_lbl}` · **Roles** `{len(self.panel.entries)}/25` · <#{target_ch}>",
        ]
        if self.panel.panel_id:
            store = _get_store_if_available(self.bot)
            fresh = store.get(self.panel.panel_id) if store is not None else None
            c = fresh.clicks if fresh else self.panel.clicks
            g = fresh.grants if fresh else self.panel.grants
            rm = fresh.removals if fresh else self.panel.removals
            dn = fresh.denied if fresh else self.panel.denied
            header_lines.append(
                f"**Stats** `{c:,}` clicks · `+{g:,}` grants · `-{rm:,}` removals · `{dn:,}` denied"
            )
        if self.tab == "gates":
            req_txt = f"<@&{self.panel.required_role_id}>" if self.panel.required_role_id else "*anyone*"
            blk_txt = f"<@&{self.panel.blocked_role_id}>" if self.panel.blocked_role_id else "*none*"
            max_txt = f"`{self.panel.max_roles}`" if self.panel.max_roles else "`unlimited`"
            cd_txt = f"`{timeutil.format_duration(self.panel.cooldown_seconds)}`" if self.panel.cooldown_seconds else "`off`"
            grp_txt = f"`{self.panel.exclusive_group}`" if self.panel.exclusive_group else "*none*"
            log_txt = f"<#{self.panel.log_channel_id}>" if self.panel.log_channel_id else "*off*"
            header_lines.append(
                f"**Req** {req_txt} · **Blk** {blk_txt} · **Max** {max_txt} · "
                f"**CD** {cd_txt} · **Group** {grp_txt} · **Log** {log_txt}\n"
                f"**Schedule** {_schedule_summary_md(self.panel)}"
            )
        if self.status:
            header_lines.append(f"*{self.status}*")

        deck: list[discord.ui.ViewItem] = [
            discord.ui.Section(
                discord.ui.TextDisplay("\n".join(header_lines)),
                accessory=pub_btn,
            ),
            discord.ui.Separator(),
        ]

        # Navigation tabs (always 1 ActionRow)
        tab_defs = [
            ("Build", "build"),
            ("Style Roles", "style"),
            ("Gates & Log", "gates"),
            ("Starter Packs", "packs"),
            ("Live Panels", "manage"),
        ]
        tab_btns: list[discord.ui.Button] = []
        for lbl, key in tab_defs:
            b = discord.ui.Button(
                label=lbl,
                style=discord.ButtonStyle.success if self.tab == key else discord.ButtonStyle.secondary,
            )
            b.callback = self._make_tab(key)
            tab_btns.append(b)
        deck.append(discord.ui.ActionRow(*tab_btns))

        # Tab-specific interactive controls (kept strictly <= 38 total CV2 nodes)
        if self.tab == "build":
            ch_sel = discord.ui.ChannelSelect(
                placeholder="Destination channel (where panel posts)...",
                channel_types=[discord.ChannelType.text, discord.ChannelType.news],
            )
            ch_sel.callback = self._on_channel

            role_sel = discord.ui.RoleSelect(
                placeholder="Pick up to 25 roles for this panel...",
                min_values=1,
                max_values=25,
            )
            role_sel.callback = self._on_pick_roles

            layout_sel = discord.ui.Select(
                placeholder="Layout & Mode...",
                min_values=1,
                max_values=2,
                options=[
                    discord.SelectOption(
                        label=f"Layout: {lbl}",
                        value=f"layout:{k}",
                        description=desc,
                        default=(self.panel.layout == k),
                    )
                    for k, (lbl, desc) in LAYOUT_META.items()
                ]
                + [
                    discord.SelectOption(
                        label=f"Mode: {lbl}",
                        value=f"mode:{k}",
                        description=desc,
                        default=(self.panel.mode == k),
                    )
                    for k, (lbl, desc) in MODE_META.items()
                ],
            )
            layout_sel.callback = self._on_layout_mode

            text_btn = discord.ui.Button(label="Text & Color", emoji=emoji.obj("edit"), style=discord.ButtonStyle.secondary)
            text_btn.callback = self._on_design

            media_btn = discord.ui.Button(label="Media & Counts", emoji=emoji.obj("media"), style=discord.ButtonStyle.secondary)
            media_btn.callback = self._on_media

            reset_btn = discord.ui.Button(label="New Draft", emoji=emoji.obj("add"), style=discord.ButtonStyle.secondary)
            reset_btn.callback = self._on_new_draft

            deck.extend(
                [
                    discord.ui.ActionRow(ch_sel),
                    discord.ui.ActionRow(role_sel),
                    discord.ui.ActionRow(layout_sel),
                    discord.ui.ActionRow(text_btn, media_btn, reset_btn),
                ]
            )

        elif self.tab == "style":
            if not self.panel.entries:
                deck.append(discord.ui.TextDisplay("*Add roles on the **Build** tab first to customize labels, emojis, descriptions, durations, and button colors.*"))
            else:
                entry_sel = discord.ui.Select(
                    placeholder="Pick a role to customize label, emoji, color & temp duration...",
                    options=[
                        discord.SelectOption(
                            label=f"#{i + 1} {_entry_label(e, guild)}"[:100],
                            value=str(i),
                            description=(
                                (f"Temp {timeutil.format_duration(e.duration_seconds)} · " if e.duration_seconds > 0 else "")
                                + (f"{e.style} · {e.description}" if e.description else f"Button style: {e.style}")
                            )[:100],
                            emoji=parse_safe_emoji(e.emoji),
                        )
                        for i, e in enumerate(self.panel.entries[:25])
                    ],
                )
                entry_sel.callback = self._on_style_role
                deck.append(discord.ui.ActionRow(entry_sel))

                ch_sel = discord.ui.ChannelSelect(
                    placeholder="Change target channel...",
                    channel_types=[discord.ChannelType.text, discord.ChannelType.news],
                )
                ch_sel.callback = self._on_channel
                deck.append(discord.ui.ActionRow(ch_sel))

                if len(self.panel.entries) > 1:
                    reorder_btn = discord.ui.Button(
                        label="Reorder Roles",
                        emoji=emoji.obj("settings"),
                        style=discord.ButtonStyle.secondary,
                    )
                    reorder_btn.callback = self._on_reorder
                    deck.append(discord.ui.ActionRow(reorder_btn))

        elif self.tab == "gates":
            req_sel = discord.ui.RoleSelect(placeholder="Set Required Role (must have to use)...")
            req_sel.callback = self._on_req_role

            blk_sel = discord.ui.RoleSelect(placeholder="Set Blocked Role (cannot use)...")
            blk_sel.callback = self._on_blk_role

            log_sel = discord.ui.ChannelSelect(
                placeholder="Set Audit Log channel (grant/remove/deny)...",
                channel_types=[discord.ChannelType.text, discord.ChannelType.news],
            )
            log_sel.callback = self._on_log_channel

            max_btn = discord.ui.Button(
                label="Limits, CD & Group",
                emoji=emoji.obj("settings"),
                style=discord.ButtonStyle.secondary,
            )
            max_btn.callback = self._on_max_limit

            sched_btn = discord.ui.Button(
                label="Schedule",
                emoji=emoji.obj("clock"),
                style=discord.ButtonStyle.secondary,
            )
            sched_btn.callback = self._on_schedule

            clr_log_btn = discord.ui.Button(
                label="Clear Log",
                emoji=emoji.obj("logs"),
                style=discord.ButtonStyle.secondary,
                disabled=self.panel.log_channel_id is None,
            )
            clr_log_btn.callback = self._on_clear_log

            clr_btn = discord.ui.Button(
                label="Clear Gates",
                emoji=emoji.obj("close"),
                style=discord.ButtonStyle.danger,
            )
            clr_btn.callback = self._on_clear_gates

            deck.extend(
                [
                    discord.ui.ActionRow(req_sel),
                    discord.ui.ActionRow(blk_sel),
                    discord.ui.ActionRow(log_sel),
                    discord.ui.ActionRow(max_btn, sched_btn, clr_log_btn, clr_btn),
                ]
            )

        elif self.tab == "packs":
            deck.append(
                discord.ui.TextDisplay(
                    "Pick a **Starter Pack** below — Aiko creates any missing roles with curated hex colors and loads a ready-to-post CV2 panel into the preview."
                )
            )
            pack_sel = discord.ui.Select(
                placeholder="Choose a one-click Starter Pack...",
                options=[
                    discord.SelectOption(
                        label=meta["name"],
                        value=key,
                        description=f"{len(meta['roles'])} roles · {LAYOUT_META[meta['layout']][0]} · {MODE_META[meta['mode']][0]}",
                    )
                    for key, meta in STARTER_PACKS.items()
                ],
            )
            pack_sel.callback = self._on_apply_pack
            deck.append(discord.ui.ActionRow(pack_sel))

        else:  # manage live panels
            panels = get_rolemenu_store(self.bot).list_guild(self.guild_id, limit=25)
            imp_btn = discord.ui.Button(
                label="Import",
                emoji=emoji.obj("sync"),
                style=discord.ButtonStyle.secondary,
            )
            imp_btn.callback = self._on_import

            if not panels:
                deck.append(discord.ui.TextDisplay("*No published role panels in this server yet.*"))
                deck.append(discord.ui.ActionRow(imp_btn))
            else:
                panel_sel = discord.ui.Select(
                    placeholder="Pick a panel to edit, inspect stats, or export...",
                    options=[
                        discord.SelectOption(
                            label=f"#{p.panel_id} {p.title}"[:100],
                            value=str(p.panel_id),
                            description=(
                                f"{LAYOUT_META[p.layout][0]} · {len(p.entries)} roles · "
                                f"{p.clicks} clicks (+{p.grants}/-{p.removals})"
                            )[:100],
                            default=(p.panel_id == self.panel.panel_id),
                        )
                        for p in panels
                    ],
                )
                panel_sel.callback = self._on_load_panel
                deck.append(discord.ui.ActionRow(panel_sel))

                if self.panel.panel_id:
                    stats_btn = discord.ui.Button(
                        label="Stats",
                        emoji=emoji.obj("info"),
                        style=discord.ButtonStyle.secondary,
                    )
                    stats_btn.callback = self._on_stats

                    exp_btn = discord.ui.Button(
                        label="Export",
                        emoji=emoji.obj("transcript"),
                        style=discord.ButtonStyle.secondary,
                    )
                    exp_btn.callback = self._on_export

                    del_btn = discord.ui.Button(
                        label="Delete",
                        emoji=emoji.obj("delete"),
                        style=discord.ButtonStyle.danger,
                    )
                    del_btn.callback = self._on_delete_panel

                    btns: list[discord.ui.Button] = [stats_btn, exp_btn, imp_btn]
                    if editing_live:
                        repost_btn = discord.ui.Button(
                            label="Repost",
                            emoji=emoji.obj("send"),
                            style=discord.ButtonStyle.secondary,
                        )
                        repost_btn.callback = self._on_repost
                        btns.append(repost_btn)
                    btns.append(del_btn)
                    deck.append(discord.ui.ActionRow(*btns))
                else:
                    deck.append(discord.ui.ActionRow(imp_btn))

        self.add_item(discord.ui.Container(*deck, color=None))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(view=ui.err("Only the admin who opened this studio can edit it."), ephemeral=True)
            return False
        if not (isinstance(interaction.user, discord.Member) and interaction.user.guild_permissions.manage_roles):
            await interaction.response.send_message(view=ui.err("Missing permissions: `manage_roles`."), ephemeral=True)
            return False
        return True

    async def refresh(self, interaction: discord.Interaction, *, tab: str | None = None, status: str = "") -> None:
        if tab is not None:
            self.tab = tab
        self.status = status
        self._build()
        if interaction.response.is_done():
            await interaction.edit_original_response(view=self)
        else:
            await interaction.response.edit_message(view=self)

    def _make_tab(self, key: str):
        async def _cb(interaction: discord.Interaction) -> None:
            await self.refresh(interaction, tab=key)

        return _cb

    async def _on_pick_roles(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        if not guild or not guild.me:
            return
        vals = interaction.data.get("values", []) if interaction.data else []
        existing = {e.role_id: e for e in self.panel.entries}
        bot_top = guild.me.top_role

        new_entries: list[RoleEntry] = []
        skipped: list[str] = []
        for raw_id in vals[:25]:
            rid = int(raw_id)
            role = guild.get_role(rid)
            if not role or role.managed or role.is_default() or role >= bot_top:
                if role:
                    skipped.append(role.name)
                continue
            if rid in existing:
                new_entries.append(existing[rid])
            else:
                new_entries.append(RoleEntry(role_id=rid, label=role.name[:70]))

        self.panel.entries = new_entries
        note = f"Loaded `{len(new_entries)}` roles."
        if skipped:
            note += f" Skipped unassignable: {', '.join(skipped[:4])}."
        await self.refresh(interaction, status=note)

    async def _on_layout_mode(self, interaction: discord.Interaction) -> None:
        vals = interaction.data.get("values", []) if interaction.data else []
        if not vals:
            return
        changed = []
        for raw in vals:
            kind, val = raw.split(":", 1)
            if kind == "layout" and val in LAYOUT_META and self.panel.layout != val:
                self.panel.layout = val
                changed.append(f"layout `{LAYOUT_META[val][0]}`")
            elif kind == "mode" and val in MODE_META and self.panel.mode != val:
                self.panel.mode = val
                changed.append(f"mode `{MODE_META[val][0]}`")
        await self.refresh(
            interaction,
            status=f"Switched {' and '.join(changed)}." if changed else "Layout & mode unchanged.",
        )

    async def _on_design(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(DesignModal(self))

    async def _on_media(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(MediaModal(self))

    async def _on_new_draft(self, interaction: discord.Interaction) -> None:
        self.panel = RolePanel(panel_id=0, guild_id=self.guild_id, channel_id=self.channel_id)
        await self.refresh(interaction, tab="build", status="Started a fresh draft.")

    async def _on_style_role(self, interaction: discord.Interaction) -> None:
        vals = interaction.data.get("values", []) if interaction.data else []
        if not vals or not vals[0].isdigit():
            return
        idx = int(vals[0])
        if not 0 <= idx < len(self.panel.entries):
            return
        guild = interaction.guild
        role = guild.get_role(self.panel.entries[idx].role_id) if guild else None
        rname = role.name if role else f"Role {self.panel.entries[idx].role_id}"
        await interaction.response.send_modal(StyleRoleModal(self, idx, rname))

    async def _on_channel(self, interaction: discord.Interaction) -> None:
        vals = interaction.data.get("values", []) if interaction.data else []
        if vals:
            cid = int(vals[0])
            if self.panel.channel_id and self.panel.channel_id != cid:
                self.panel.message_id = None
            self.panel.channel_id = cid
            self.channel_id = cid
            await self.refresh(interaction, status=f"Destination channel set to <#{self.channel_id}>.")

    async def _on_req_role(self, interaction: discord.Interaction) -> None:
        vals = interaction.data.get("values", []) if interaction.data else []
        if vals:
            self.panel.required_role_id = int(vals[0])
            await self.refresh(interaction, status="Updated Required Role gate.")

    async def _on_blk_role(self, interaction: discord.Interaction) -> None:
        vals = interaction.data.get("values", []) if interaction.data else []
        if vals:
            self.panel.blocked_role_id = int(vals[0])
            await self.refresh(interaction, status="Updated Blocked Role gate.")

    async def _on_log_channel(self, interaction: discord.Interaction) -> None:
        vals = interaction.data.get("values", []) if interaction.data else []
        if vals:
            self.panel.log_channel_id = int(vals[0])
            await self.refresh(interaction, status=f"Audit log channel set to <#{self.panel.log_channel_id}>.")

    async def _on_clear_log(self, interaction: discord.Interaction) -> None:
        self.panel.log_channel_id = None
        await self.refresh(interaction, status="Cleared audit log channel.")

    async def _on_max_limit(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(MaxRolesModal(self))

    async def _on_reorder(self, interaction: discord.Interaction) -> None:
        if len(self.panel.entries) < 2:
            return await interaction.response.send_message(view=ui.warn("Need at least 2 roles to reorder."), ephemeral=True)
        await interaction.response.send_modal(ReorderRoleModal(self))

    async def _on_schedule(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(ScheduleModal(self))

    async def _on_clear_gates(self, interaction: discord.Interaction) -> None:
        self.panel.required_role_id = None
        self.panel.blocked_role_id = None
        self.panel.max_roles = 0
        self.panel.cooldown_seconds = 0
        self.panel.exclusive_group = ""
        self.panel.opens_at = None
        self.panel.closes_at = None
        await self.refresh(interaction, status="Cleared all role gates, limits, cooldown, group & schedule.")

    async def _on_stats(self, interaction: discord.Interaction) -> None:
        if not self.panel.panel_id:
            return await interaction.response.send_message(view=ui.warn("Publish or select a saved panel first."), ephemeral=True)
        store = get_rolemenu_store(self.bot)
        fresh = store.get(self.panel.panel_id) or self.panel
        await interaction.response.send_message(
            view=build_panel_stats_view(self.bot, fresh, interaction.guild),
            ephemeral=True,
        )

    async def _on_export(self, interaction: discord.Interaction) -> None:
        if not self.panel.entries:
            return await interaction.response.send_message(view=ui.warn("Add at least 1 role before exporting."), ephemeral=True)
        view, file = build_panel_export_payload(self.panel)
        await interaction.response.send_message(view=view, file=file, ephemeral=True)

    async def _on_import(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(ImportPanelModal(self.bot, studio=self, channel_id=self.channel_id))

    async def _on_apply_pack(self, interaction: discord.Interaction) -> None:
        vals = interaction.data.get("values", []) if interaction.data else []
        if not vals or vals[0] not in STARTER_PACKS or not interaction.guild or not interaction.guild.me:
            return
        guild = interaction.guild
        if not guild.me.guild_permissions.manage_roles:
            return await interaction.response.send_message(
                view=ui.err("I need `Manage Roles` permission to create starter pack roles."),
                ephemeral=True,
            )

        pack = STARTER_PACKS[vals[0]]
        await interaction.response.defer(ephemeral=True)

        existing_by_name = {r.name.lower(): r for r in guild.roles if not r.managed and not r.is_default()}
        entries: list[RoleEntry] = []
        created = 0

        for name, hex_col, em, desc, style in pack["roles"]:
            role = existing_by_name.get(name.lower())
            if role is None:
                try:
                    role = await guild.create_role(
                        name=name,
                        colour=discord.Colour(hex_col),
                        reason=f"Aiko Starter Pack: {pack['name']}",
                    )
                    created += 1
                except discord.HTTPException:
                    continue
            elif role >= guild.me.top_role:
                continue
            entries.append(RoleEntry(role_id=role.id, label=name, description=desc, emoji=em, style=style))

        self.panel = RolePanel(
            panel_id=0,
            guild_id=guild.id,
            channel_id=self.channel_id,
            title=pack["title"],
            description=pack["description"],
            color=pack["color"],
            layout=pack["layout"],
            mode=pack["mode"],
            entries=entries,
        )
        await self.refresh(
            interaction,
            tab="build",
            status=f"Loaded **{pack['name']}** (`{created}` roles created) — hit **Publish Panel**!",
        )

    async def _on_load_panel(self, interaction: discord.Interaction) -> None:
        vals = interaction.data.get("values", []) if interaction.data else []
        if not vals or not vals[0].isdigit():
            return
        loaded = get_rolemenu_store(self.bot).get(int(vals[0]))
        if not loaded or loaded.guild_id != self.guild_id:
            return await interaction.response.send_message(view=ui.err("Panel not found."), ephemeral=True)
        self.panel = loaded
        if loaded.channel_id:
            self.channel_id = loaded.channel_id
        await self.refresh(interaction, tab="build", status=f"Loaded Panel #{loaded.panel_id} for editing.")

    async def _on_publish(self, interaction: discord.Interaction) -> None:
        if not self.panel.entries or not interaction.guild:
            return await interaction.response.send_message(view=ui.warn("Pick at least 1 role first."), ephemeral=True)

        await interaction.response.defer(ephemeral=True)
        store = get_rolemenu_store(self.bot)

        # Case 1: Editing an existing live panel in-place!
        if self.panel.panel_id and self.panel.message_id and self.panel.channel_id:
            updated = store.update(self.panel)
            if updated is None:
                return await interaction.followup.send(view=ui.err("Panel no longer exists."), ephemeral=True)
            ch = interaction.guild.get_channel(updated.channel_id)
            if isinstance(ch, (discord.TextChannel, discord.Thread)):
                try:
                    msg = await ch.fetch_message(updated.message_id)
                    live_view = build_live_panel_view(self.bot, updated)
                    await msg.edit(view=live_view)
                    live_view.track(msg)
                    self._record_schedule_state(updated)
                    self.panel = updated
                    await self.refresh(interaction, status=f"Updated live Panel #{updated.panel_id} in place!")
                    jump = discord.ui.Button(label="Jump to Panel", style=discord.ButtonStyle.link, url=msg.jump_url)
                    return await interaction.followup.send(
                        view=ui.card(f"{emoji.get('ok')} Panel Updated", f"Updated **#{updated.panel_id} {updated.title}** live in {ch.mention}.", color=ui.GREEN, actions=[jump]),
                        ephemeral=True,
                    )
                except discord.NotFound:
                    pass
                except discord.HTTPException as err:
                    return await interaction.followup.send(view=ui.err(f"Update failed (`{err.status}`)."), ephemeral=True)

        # Case 2: Publish a new live message
        target_ch = interaction.guild.get_channel(self.panel.channel_id or self.channel_id)
        if not isinstance(target_ch, (discord.TextChannel, discord.Thread)):
            return await interaction.followup.send(view=ui.err("Target channel not found."), ephemeral=True)

        self.panel.channel_id = target_ch.id
        saved = store.update(self.panel) if self.panel.panel_id else store.create(self.panel)
        if saved is None:
            saved = store.create(self.panel)

        live_view = build_live_panel_view(self.bot, saved)
        try:
            msg = await target_ch.send(view=live_view)
        except discord.HTTPException as err:
            return await interaction.followup.send(view=ui.err(f"Failed to send panel (`{err.status}`)."), ephemeral=True)

        store.bind_message(saved.panel_id, target_ch.id, msg.id)
        saved.message_id = msg.id
        live_view.track(msg)
        self._record_schedule_state(saved)
        self.panel = saved

        await self.refresh(interaction, status=f"Published Panel #{saved.panel_id} to {target_ch.mention}!")
        jump = discord.ui.Button(label="Jump to Panel", style=discord.ButtonStyle.link, url=msg.jump_url)
        await interaction.followup.send(
            view=ui.card(
                f"{emoji.get('ok')} Role Panel Published",
                f"Posted **#{saved.panel_id} {saved.title}** (`{LAYOUT_META[saved.layout][0]}` · `{MODE_META[saved.mode][0]}`) in {target_ch.mention}.",
                color=ui.GREEN,
                actions=[jump],
            ),
            ephemeral=True,
        )

    def _record_schedule_state(self, panel: RolePanel) -> None:
        cog = self.bot.get_cog("RoleStudio") if hasattr(self.bot, "get_cog") else None
        if cog is not None and hasattr(cog, "_schedule_states"):
            if panel.opens_at is not None or panel.closes_at is not None:
                cog._schedule_states[panel.panel_id] = panel.schedule_state()
            else:
                cog._schedule_states.pop(panel.panel_id, None)

    async def _on_repost(self, interaction: discord.Interaction) -> None:
        self.panel.message_id = None
        self.panel.channel_id = interaction.channel_id
        self.channel_id = interaction.channel_id
        await self._on_publish(interaction)

    async def _on_delete_panel(self, interaction: discord.Interaction) -> None:
        if not self.panel.panel_id or not interaction.guild:
            return
        store = get_rolemenu_store(self.bot)
        pid = self.panel.panel_id
        if self.panel.channel_id and self.panel.message_id:
            ch = interaction.guild.get_channel(self.panel.channel_id)
            if isinstance(ch, (discord.TextChannel, discord.Thread)):
                try:
                    msg = await ch.fetch_message(self.panel.message_id)
                    await msg.delete()
                except discord.HTTPException:
                    pass
            self.bot.db.untrack_view(self.panel.message_id)
        store.delete(self.guild_id, pid)
        self.panel = RolePanel(panel_id=0, guild_id=self.guild_id, channel_id=self.channel_id)
        await self.refresh(interaction, tab="manage", status=f"Deleted Panel #{pid}.")
