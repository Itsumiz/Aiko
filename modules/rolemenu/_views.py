import math
import re

import discord

from core import emoji, ui
from modules.rolemenu._store import RoleEntry, RolePanel, get_rolemenu_store
from modules.utility._cards import parse_color

_CUSTOM_EMOJI_RE = re.compile(r"^<a?:[a-zA-Z0-9_]+:\d+>$")
_SEC_PER_PAGE = 8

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
    ("Blurple", "5865F2"),
    ("Mint Green", "57F287"),
    ("Soft Pink", "F47FFF"),
    ("Sky Cyan", "38BDF8"),
    ("Amber Gold", "FEE75C"),
    ("Coral Red", "ED4245"),
]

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


_BMP_EMOJI = frozenset(
    "✨⭐❤️❤✅❌⚡☀️☀☁️☁❄️❄⚠️⚠♻️♻⏰⏱️⏳⌛⚙️⚙⚔️⚔️🛡️🛡✉️✉✏️✏✒️✒✂️✂✔️✔✖️✖➕➖➗♾️❗❓‼️⁉️☑️⭕⛔🚫🔴🟠🟡🟢🔵🟣⚫⚪🟤"
)


def parse_safe_emoji(raw: str | None) -> discord.PartialEmoji | str | None:
    """Validate a custom or Unicode emoji so Discord never rejects it with HTTP 400."""
    if not raw:
        return None
    s = raw.strip()
    if not s:
        return None
    if _CUSTOM_EMOJI_RE.match(s):
        return discord.PartialEmoji.from_str(s)
    if len(s) > 10 or any(c.isascii() and (c.isalnum() or c.isspace()) for c in s):
        return None
    if any(ord(c) >= 0x1F000 for c in s) or "\uFE0F" in s or any(c in _BMP_EMOJI for c in s):
        return s
    return None


def _entry_label(entry: RoleEntry, guild: discord.Guild | None, *, show_count: bool = False) -> str:
    role = guild.get_role(entry.role_id) if guild else None
    base = (entry.label.strip() or (role.name if role else f"Role {entry.role_id}"))[:70]
    if show_count and role is not None:
        return f"{base} ({len(role.members)})"[:80]
    return base[:80]


def _panel_meta_footer(panel: RolePanel) -> str:
    bits: list[str] = []
    if panel.footer:
        bits.append(panel.footer)
    mode_lbl = MODE_META.get(panel.mode, (panel.mode, ""))[0]
    bits.append(f"Mode: {mode_lbl}")
    if panel.max_roles > 0 and panel.mode != "switch":
        bits.append(f"Max {panel.max_roles}")
    if panel.required_role_id:
        bits.append("Role-gated")
    return " · ".join(bits)


def _header_items(panel: RolePanel) -> list[discord.ui.ViewItem]:
    title_md = f"### {emoji.get('roles')} {panel.title}"
    desc_md = panel.description.strip()
    head_text = discord.ui.TextDisplay(f"{title_md}\n{desc_md}" if desc_md else title_md)

    items: list[discord.ui.ViewItem] = []
    if panel.thumbnail_url.startswith(("http://", "https://")):
        items.append(discord.ui.Section(head_text, accessory=discord.ui.Thumbnail(panel.thumbnail_url)))
    else:
        items.append(head_text)

    if panel.banner_url.startswith(("http://", "https://")):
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
) -> None:
    guild = interaction.guild
    member = interaction.user
    if not guild or not isinstance(member, discord.Member) or not guild.me:
        return await interaction.response.send_message(view=ui.err("Server only."), ephemeral=True)

    await interaction.response.defer(ephemeral=True)

    # 1. Gate checks
    if panel.required_role_id and not any(r.id == panel.required_role_id for r in member.roles):
        return await interaction.followup.send(
            view=ui.card(
                f"{emoji.get('lock')} Role Required",
                f"You need <@&{panel.required_role_id}> to use this panel.",
                color=ui.RED,
            ),
            ephemeral=True,
        )
    if panel.blocked_role_id and any(r.id == panel.blocked_role_id for r in member.roles):
        return await interaction.followup.send(
            view=ui.card(
                f"{emoji.get('err')} Access Blocked",
                f"Members with <@&{panel.blocked_role_id}> cannot use this panel.",
                color=ui.RED,
            ),
            ephemeral=True,
        )

    # 2. Validate picked IDs against SQLite state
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
        return await interaction.followup.send(view=ui.warn("No assignable roles selected."), ephemeral=True)

    member_role_ids = {r.id for r in member.roles}
    panel_roles_held = [
        r for r in (guild.get_role(rid) for rid in allowed_ids)
        if r is not None and r.id in member_role_ids and not r.managed and r < bot_top
    ]

    to_add: list[discord.Role] = []
    to_remove: list[discord.Role] = []
    limit_blocked: list[str] = []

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
                continue
            if panel.max_roles > 0 and (held_count + len(to_add)) >= panel.max_roles:
                limit_blocked.append(role.name)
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
                    limit_blocked.append(role.name)
                    continue
                to_add.append(role)

    added: list[str] = []
    removed: list[str] = []

    if to_remove:
        try:
            await member.remove_roles(*to_remove, reason=f"Role Studio panel #{panel.panel_id}")
            removed.extend(r.mention for r in to_remove)
        except discord.HTTPException:
            for r in to_remove:
                try:
                    await member.remove_roles(r, reason=f"Role Studio panel #{panel.panel_id}")
                    removed.append(r.mention)
                except discord.HTTPException:
                    failed.append(r.name)

    if to_add:
        try:
            await member.add_roles(*to_add, reason=f"Role Studio panel #{panel.panel_id}")
            added.extend(r.mention for r in to_add)
        except discord.HTTPException:
            for r in to_add:
                try:
                    await member.add_roles(r, reason=f"Role Studio panel #{panel.panel_id}")
                    added.append(r.mention)
                except discord.HTTPException:
                    failed.append(r.name)

    # Refresh live panel message if member counts are displayed (or dropdown needs selection reset)
    if (added or removed) and panel.show_counts and interaction.message:
        try:
            fresh = build_live_panel_view(bot, panel, page=page)
            await interaction.message.edit(view=fresh)
        except discord.HTTPException:
            pass

    lines: list[str] = []
    if added:
        lines.append(f"**{emoji.get('on')} Added** {', '.join(added)}")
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

    color = ui.GREEN if (added or removed) and not limit_blocked else (ui.YELLOW if limit_blocked else ui.ACCENT)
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
        panel = get_rolemenu_store(self.bot).get(panel_id)
        guild = self.bot.get_guild(guild_id or (panel.guild_id if panel else 0))

        # Boot fallback registration (registers all 8 section slots + pagination)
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
            rows.append(discord.ui.ActionRow(p_btn, n_btn))
            self.add_item(discord.ui.Container(*rows, color=ui.ACCENT))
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

        items: list[discord.ui.ViewItem] = _header_items(panel)
        items.append(discord.ui.Separator())

        if not chunk:
            items.append(discord.ui.TextDisplay("*No roles configured yet.*"))
        else:
            for slot, entry in enumerate(chunk):
                role = guild.get_role(entry.role_id) if guild else None
                name = entry.label.strip() or (role.name if role else f"Role {entry.role_id}")
                em = parse_safe_emoji(entry.emoji)
                em_prefix = f"{em} " if em else ""
                cnt = f" · `{len(role.members)}` members" if (panel.show_counts and role is not None) else ""
                desc_line = f"\n-# {entry.description}" if entry.description else ""
                role_mention = role.mention if role else f"**{name}**"
                title_line = f"{em_prefix}**{name}** ({role_mention}){cnt}" if entry.label.strip() and role else f"{em_prefix}{role_mention}{cnt}"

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

        items.append(discord.ui.TextDisplay(f"-# {_panel_meta_footer(panel)}"))
        self.add_item(discord.ui.Container(*items, color=panel.color))

    def _resolve_panel(self, interaction: discord.Interaction) -> RolePanel | None:
        store = get_rolemenu_store(self.bot)
        pid = self.state.get("panel_id")
        if pid:
            return store.get(pid)
        if interaction.message:
            return store.get_by_message(interaction.message.id)
        return None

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
        panel = get_rolemenu_store(self.bot).get(panel_id)
        guild = self.bot.get_guild(guild_id or (panel.guild_id if panel else 0))

        # Boot fallback registration (all 25 button slots: 1 Container + 5 ActionRows + 25 Buttons = 31 <= 40)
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
            self.add_item(discord.ui.Container(*rows, color=ui.ACCENT))
            return

        items: list[discord.ui.ViewItem] = _header_items(panel)
        items.append(discord.ui.Separator())

        entries = panel.entries[:25]
        if not entries:
            items.append(discord.ui.TextDisplay("*No roles configured yet.*"))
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

        items.append(discord.ui.TextDisplay(f"-# {_panel_meta_footer(panel)}"))
        self.add_item(discord.ui.Container(*items, color=panel.color))

    def _resolve_panel(self, interaction: discord.Interaction) -> RolePanel | None:
        store = get_rolemenu_store(self.bot)
        pid = self.state.get("panel_id")
        if pid:
            return store.get(pid)
        if interaction.message:
            return store.get_by_message(interaction.message.id)
        return None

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
        panel = get_rolemenu_store(self.bot).get(panel_id)
        guild = self.bot.get_guild(guild_id or (panel.guild_id if panel else 0))

        if panel is None:
            sel = discord.ui.Select(
                placeholder="Choose roles...",
                options=[discord.SelectOption(label="Role", value="0")],
                custom_id="aiko:rp:dd",
            )
            sel.callback = self._on_pick
            self.add_item(discord.ui.Container(discord.ui.ActionRow(sel), color=ui.ACCENT))
            return

        options: list[discord.SelectOption] = []
        for entry in panel.entries[:25]:
            role = guild.get_role(entry.role_id) if guild else None
            if guild and (not role or role.managed or role.is_default()):
                continue
            lbl = _entry_label(entry, guild, show_count=panel.show_counts)
            desc = entry.description or (f"@{role.name}" if role else None)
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

        items: list[discord.ui.ViewItem] = _header_items(panel)
        items.append(discord.ui.Separator())
        items.append(discord.ui.ActionRow(sel))
        items.append(discord.ui.TextDisplay(f"-# {_panel_meta_footer(panel)}"))
        self.add_item(discord.ui.Container(*items, color=panel.color))

    async def _on_pick(self, interaction: discord.Interaction) -> None:
        store = get_rolemenu_store(self.bot)
        pid = self.state.get("panel_id")
        panel = store.get(pid) if pid else (store.get_by_message(interaction.message.id) if interaction.message else None)
        if not panel or panel.guild_id != interaction.guild_id:
            return await interaction.response.send_message(view=ui.err("This role panel is no longer active."), ephemeral=True)
        raw_vals = interaction.data.get("values", []) if interaction.data else []
        picked = [int(v) for v in raw_vals if isinstance(v, str) and v.isdigit() and v != "0"]
        await apply_role_selection(self.bot, interaction, panel, picked, is_dropdown=True)


def build_live_panel_view(bot, panel: RolePanel, *, page: int = 1) -> ui.PersistentView:
    if panel.layout == "buttons":
        return ButtonRolePanelView(bot, panel_id=panel.panel_id, guild_id=panel.guild_id)
    if panel.layout == "dropdown":
        return DropdownRolePanelView(bot, panel_id=panel.panel_id, guild_id=panel.guild_id)
    return SectionRolePanelView(bot, panel_id=panel.panel_id, guild_id=panel.guild_id, page=page)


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
            max_length=300,
            required=False,
        )
        self.banner_in = discord.ui.InputText(
            placeholder="https://... (banner image URL)",
            value=p.banner_url,
            max_length=300,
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
        p.thumbnail_url = (self.thumb_in.value or "").strip()
        up = self.banner_up.values or []
        p.banner_url = up[0].url if up else (self.banner_in.value or "").strip()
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
        self.pos_in = discord.ui.InputText(
            placeholder=f"Order position 1–{len(studio.panel.entries)} (optional)",
            value=str(entry_idx + 1),
            max_length=3,
            required=False,
        )

        super().__init__(
            discord.ui.Label("Label", self.label_in),
            discord.ui.Label("Emoji", self.emoji_in),
            discord.ui.Label("Description", self.desc_in),
            discord.ui.Label("Button Color", self.style_in),
            discord.ui.Label("Order Position", self.pos_in),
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

        e = entries[self.entry_idx]
        e.label = (self.label_in.value or "").strip()[:70]
        e.emoji = raw_em
        e.description = (self.desc_in.value or "").strip()[:100]
        e.style = self.style_in.value or "secondary"

        raw_pos = (self.pos_in.value or "").strip()
        if raw_pos.isdigit():
            new_idx = max(0, min(len(entries) - 1, int(raw_pos) - 1))
            if new_idx != self.entry_idx:
                moved = entries.pop(self.entry_idx)
                entries.insert(new_idx, moved)

        await self.studio.refresh(interaction, status=f"Styled `{e.label or e.role_id}`.")


class MaxRolesModal(discord.ui.DesignerModal):
    def __init__(self, studio: "RoleStudioView"):
        self.studio = studio
        self.max_in = discord.ui.InputText(
            placeholder="0 = unlimited, or 1–25",
            value=str(studio.panel.max_roles),
            max_length=3,
        )
        super().__init__(
            discord.ui.Label("Max Roles per Member (0 = unlimited)", self.max_in),
            title="Panel Role Limit",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        raw = (self.max_in.value or "0").strip()
        if not raw.isdigit():
            return await interaction.response.send_message(view=ui.err("Enter a whole number (0–25)."), ephemeral=True)
        self.studio.panel.max_roles = max(0, min(25, int(raw)))
        await self.studio.refresh(interaction, status=f"Set max roles to `{self.studio.panel.max_roles or 'unlimited'}`.")


# ── Live-Preview Two-Container CV2 Role Studio ───────────────────────────────


def _build_preview_container(panel: RolePanel, guild: discord.Guild | None) -> discord.ui.Container:
    """Faithful live CV2 preview capped strictly <= 17 nodes so Studio stays well below 40."""
    items: list[discord.ui.ViewItem] = _header_items(panel)
    items.append(discord.ui.Separator())

    entries = panel.entries[:25]
    if not entries:
        items.append(discord.ui.TextDisplay("*Pick roles below or load a **Starter Pack** to preview live.*"))
    elif panel.layout == "sections":
        action_word = {"toggle": "Toggle", "switch": "Switch", "add_only": "Claim", "remove_only": "Remove"}.get(panel.mode, "Select")
        for entry in entries[:4]:
            role = guild.get_role(entry.role_id) if guild else None
            name = entry.label.strip() or (role.name if role else f"Role {entry.role_id}")
            em = parse_safe_emoji(entry.emoji)
            em_p = f"{em} " if em else ""
            cnt = f" · `{len(role.members)}`" if (panel.show_counts and role) else ""
            desc = f"\n-# {entry.description}" if entry.description else ""
            items.append(
                discord.ui.Section(
                    discord.ui.TextDisplay(f"{em_p}**{name}**{cnt}{desc}"),
                    accessory=discord.ui.Button(
                        label=action_word,
                        emoji=em,
                        style=_STYLE_MAP.get(entry.style, discord.ButtonStyle.secondary),
                        disabled=True,
                    ),
                )
            )
        if len(entries) > 4:
            items.append(discord.ui.TextDisplay(f"-# +{len(entries) - 4} more role rows will appear when posted"))

    elif panel.layout == "buttons":
        shown = entries[:10]
        for start in range(0, len(shown), 5):
            chunk = shown[start : start + 5]
            items.append(
                discord.ui.ActionRow(
                    *(
                        discord.ui.Button(
                            label=_entry_label(e, guild, show_count=panel.show_counts),
                            emoji=parse_safe_emoji(e.emoji),
                            style=_STYLE_MAP.get(e.style, discord.ButtonStyle.secondary),
                            disabled=True,
                        )
                        for e in chunk
                    )
                )
            )
        if len(entries) > 10:
            items.append(discord.ui.TextDisplay(f"-# +{len(entries) - 10} more buttons (all {len(entries)} shown when posted)"))

    else:  # dropdown
        opts = [
            discord.SelectOption(
                label=_entry_label(e, guild, show_count=panel.show_counts)[:100],
                value=str(e.role_id),
                description=e.description[:100] if e.description else None,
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

    items.append(discord.ui.TextDisplay(f"-# LIVE PREVIEW · {_panel_meta_footer(panel)}"))
    return discord.ui.Container(*items, color=panel.color)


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
        self.panel = panel or RolePanel(panel_id=0, guild_id=guild_id, channel_id=channel_id)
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
        tag = f"Editing Panel #{self.panel.panel_id}" if editing_live else "New Draft"
        target_ch = self.panel.channel_id or self.channel_id
        status_txt = f"\n*{self.status}*" if self.status else ""

        deck: list[discord.ui.ViewItem] = [
            discord.ui.Section(
                discord.ui.TextDisplay(
                    f"### {emoji.get('settings')} Role Studio · {tag}\n"
                    f"**Layout** `{layout_lbl}` · **Mode** `{mode_lbl}` · **Roles** `{len(self.panel.entries)}/25` · <#{target_ch}>"
                    f"{status_txt}"
                ),
                accessory=pub_btn,
            ),
            discord.ui.Separator(),
        ]

        # Navigation tabs (always 1 ActionRow)
        tab_defs = [
            ("Build", "build"),
            ("Style Roles", "style"),
            ("Gates", "gates"),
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

        # Tab-specific interactive controls (kept <= 3 ActionRows -> total view <= 35 CV2 nodes)
        if self.tab == "build":
            role_sel = discord.ui.RoleSelect(
                placeholder="Pick up to 25 roles for this panel...",
                min_values=1,
                max_values=25,
            )
            role_sel.callback = self._on_pick_roles

            layout_sel = discord.ui.Select(
                placeholder="Layout & Mode...",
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
                    discord.ui.ActionRow(role_sel),
                    discord.ui.ActionRow(layout_sel),
                    discord.ui.ActionRow(text_btn, media_btn, reset_btn),
                ]
            )

        elif self.tab == "style":
            if not self.panel.entries:
                deck.append(discord.ui.TextDisplay("*Add roles on the **Build** tab first to customize labels, emojis, descriptions, and button colors.*"))
            else:
                entry_sel = discord.ui.Select(
                    placeholder="Pick a role to customize label, emoji, color & order...",
                    options=[
                        discord.SelectOption(
                            label=f"#{i + 1} {_entry_label(e, guild)}"[:100],
                            value=str(i),
                            description=(f"{e.style} · {e.description}" if e.description else f"Button style: {e.style}")[:100],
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

        elif self.tab == "gates":
            req_txt = f"<@&{self.panel.required_role_id}>" if self.panel.required_role_id else "*anyone*"
            blk_txt = f"<@&{self.panel.blocked_role_id}>" if self.panel.blocked_role_id else "*none*"
            max_txt = f"`{self.panel.max_roles}`" if self.panel.max_roles else "`unlimited`"
            deck.append(
                discord.ui.TextDisplay(
                    f"**Required Role** {req_txt} · **Blocked Role** {blk_txt} · **Max Roles** {max_txt}"
                )
            )

            req_sel = discord.ui.RoleSelect(placeholder="Set Required Role (must have to use)...")
            req_sel.callback = self._on_req_role

            blk_sel = discord.ui.RoleSelect(placeholder="Set Blocked Role (cannot use)...")
            blk_sel.callback = self._on_blk_role

            max_btn = discord.ui.Button(label="Set Max Limit", emoji=emoji.obj("settings"), style=discord.ButtonStyle.secondary)
            max_btn.callback = self._on_max_limit

            clr_btn = discord.ui.Button(label="Clear All Gates", emoji=emoji.obj("close"), style=discord.ButtonStyle.danger)
            clr_btn.callback = self._on_clear_gates

            deck.extend(
                [
                    discord.ui.ActionRow(req_sel),
                    discord.ui.ActionRow(blk_sel),
                    discord.ui.ActionRow(max_btn, clr_btn),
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
            if not panels:
                deck.append(discord.ui.TextDisplay("*No published role panels in this server yet.*"))
            else:
                panel_sel = discord.ui.Select(
                    placeholder="Pick a live panel to edit in-place...",
                    options=[
                        discord.SelectOption(
                            label=f"#{p.panel_id} {p.title}"[:100],
                            value=str(p.panel_id),
                            description=f"{LAYOUT_META[p.layout][0]} · {MODE_META[p.mode][0]} · {len(p.entries)} roles",
                            default=(p.panel_id == self.panel.panel_id),
                        )
                        for p in panels
                    ],
                )
                panel_sel.callback = self._on_load_panel
                deck.append(discord.ui.ActionRow(panel_sel))

                if editing_live:
                    repost_btn = discord.ui.Button(label="Repost in Current Channel", emoji=emoji.obj("send"), style=discord.ButtonStyle.secondary)
                    repost_btn.callback = self._on_repost

                    del_btn = discord.ui.Button(label="Delete Panel", emoji=emoji.obj("delete"), style=discord.ButtonStyle.danger)
                    del_btn.callback = self._on_delete_panel

                    deck.append(discord.ui.ActionRow(repost_btn, del_btn))

        self.add_item(discord.ui.Container(*deck, color=ui.ACCENT))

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
        kind, val = vals[0].split(":", 1)
        if kind == "layout":
            self.panel.layout = val
            await self.refresh(interaction, status=f"Switched layout to `{LAYOUT_META[val][0]}`.")
        elif kind == "mode":
            self.panel.mode = val
            await self.refresh(interaction, status=f"Switched mode to `{MODE_META[val][0]}`.")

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
            self.panel.channel_id = int(vals[0])
            self.channel_id = int(vals[0])
            await self.refresh(interaction, status=f"Target channel set to <#{self.channel_id}>.")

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

    async def _on_max_limit(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(MaxRolesModal(self))

    async def _on_clear_gates(self, interaction: discord.Interaction) -> None:
        self.panel.required_role_id = None
        self.panel.blocked_role_id = None
        self.panel.max_roles = 0
        await self.refresh(interaction, status="Cleared all role gates & limits.")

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
        await self.refresh(interaction, tab="build", status=f"Loaded live Panel #{loaded.panel_id} for editing.")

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
