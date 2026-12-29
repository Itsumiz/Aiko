import math
from dataclasses import dataclass

import discord
from discord.ext import bridge, commands

from core import emoji, ui

ITEMS_PER_PAGE = 7

FOLDER_EMOJIS: dict[str, str] = {
    "help": "📖",
    "info": "⚡",
    "prefix": "🏷️",
    "tickets": "🎫",
    "dev": "🛠️",
    "mod": "🛡️",
    "moderation": "🛡️",
    "fun": "🎲",
    "music": "🎵",
    "welcome": "👋",
    "roles": "🎭",
    "logs": "📜",
    "levels": "⭐",
    "giveaways": "🎉",
    "utility": "🔧",
    "tags": "📌",
    "suggestions": "💡",
    "starboard": "⭐",
    "automod": "🛡️",
    "reminders": "⏰",
    "tempvc": "🔊",
    "sticky": "📌",
    "afk": "⏰",
    "announce": "📣",
    "applications": "📝",
    "audit": "🔍",
    "boosts": "🚀",
    "events": "📅",
    "modplus": "⚖️",
    "raffles": "🏆",
    "schedules": "🗓️",
    "servercfg": "⚙️",
    "shield": "🛡️",
    "todo": "✅",
    "verify": "✔️",
    "rolemenu": "🎭",
}

CATEGORY_DESCRIPTIONS: dict[str, str] = {
    "dev": "Owner module reloading and command sync",
    "help": "Command directory and usage lookup",
    "info": "Bot latency and runtime status",
    "logs": "Server audit log channels and toggles",
    "mod": "Bans, timeouts, warnings, cases, and channel locks",
    "prefix": "Custom per-server command prefixes",
    "roles": "Role management and self-role panels",
    "tags": "Reusable text snippets and quick triggers",
    "tickets": "Private support ticket panels and transcripts",
    "utility": "Avatars, banners, profiles, quotes, timestamps, and user-install tools",
    "welcome": "Join/leave welcome cards and automatic member roles",
    "suggestions": "Community suggestions with voting and staff approval",
    "giveaways": "Timed giveaways with live entry counters and rerolls",
    "starboard": "Reaction highlights mirrored to a starboard channel",
    "automod": "Automated invite, link, mention, spam, and caps protection",
    "reminders": "Personal timed reminders delivered via DM",
    "tempvc": "Join-to-create temporary voice channels with live controls",
    "sticky": "Channel sticky notices that stay at the bottom of chat",
    "afk": "Away status with missed-mention recap on return",
    "announce": "Announcement composer with presets and media",
    "applications": "Application forms with staff review",
    "audit": "Audit attribution and invite tracking",
    "boosts": "Server boost announcements and booster roles",
    "events": "Events with RSVP tracking",
    "modplus": "Member dossier, temp-bans, and unified mod timeline",
    "raffles": "Raffles with timed draws and rerolls",
    "schedules": "Scheduled recurring announcements",
    "servercfg": "Per-server module toggles and settings",
    "shield": "Raid and content shield protection",
    "todo": "Personal todo lists with pins",
    "verify": "Member verification gate and panels",
    "rolemenu": "Self-role button and dropdown panels",
}

PERM_LABELS: dict[str, str] = {
    "manage_guild": "Manage Server",
    "administrator": "Admin",
    "moderate_members": "Timeout Members",
    "kick_members": "Kick",
    "ban_members": "Ban",
    "manage_messages": "Manage Messages",
    "manage_channels": "Manage Channels",
    "manage_roles": "Manage Roles",
}


@dataclass(slots=True)
class CategoryMeta:
    key: str
    label: str
    summary: str
    commands: list[commands.Command]


@dataclass(slots=True)
class HelpEntry:
    usage: str
    description: str
    permission: str = ""


def _folder_for_command(cmd: commands.Command) -> tuple[str, str]:
    cog = cmd.cog
    mod = cog.__class__.__module__ if cog else "core"
    parts = mod.split(".")

    if len(parts) >= 2 and parts[0] == "modules":
        folder = parts[1]
    else:
        folder = (cmd.cog_name or "general").lower()

    label = getattr(cog, "category", None) or folder.title()
    return folder, label


def _collect_categories(bot) -> dict[str, CategoryMeta]:
    cats: dict[str, CategoryMeta] = {}
    for cmd in sorted(bot.commands, key=lambda c: c.name):
        if cmd.hidden:
            continue
        key, label = _folder_for_command(cmd)
        if key not in cats:
            cats[key] = CategoryMeta(
                key=key,
                label=label,
                summary=CATEGORY_DESCRIPTIONS.get(key, f"{label} commands"),
                commands=[],
            )
        cats[key].commands.append(cmd)
    return dict(sorted(cats.items()))


def _mapped_subcommand(group: commands.Group) -> tuple[str | None, str | None]:
    meta = getattr(group.callback, "__custom_map_to__", None)
    if isinstance(meta, dict):
        return meta.get("name"), meta.get("description")
    return None, None


def _clean_signature(cmd: commands.Command) -> str:
    parts: list[str] = []
    for name, param in cmd.clean_params.items():
        if name == "proof":
            continue
        if param.default is param.empty:
            parts.append(f"<{name}>")
        else:
            parts.append(f"[{name}]")
    return " ".join(parts)


def _extract_permissions(cmd: commands.Command) -> list[str]:
    tags: list[str] = []

    def add(tag: str) -> None:
        if tag not in tags:
            tags.append(tag)

    hint = getattr(cmd.callback, "__help_perm__", None)
    if hint:
        add(hint)

    for check in cmd.checks:
        qname = getattr(check, "__qualname__", "")
        freevars = {}
        if getattr(check, "__code__", None) and getattr(check, "__closure__", None):
            freevars = {
                k: v.cell_contents
                for k, v in zip(check.__code__.co_freevars, check.__closure__, strict=False)
            }

        if "is_owner" in qname:
            add("Owner Only")
        elif "guild_only" in qname:
            add("Server Only")
        elif "dm_only" in qname:
            add("DM Only")
        elif "is_nsfw" in qname:
            add("NSFW")
        elif "bot_has_permissions" in qname:
            for p, enabled in freevars.get("perms", {}).items():
                if enabled:
                    add(f"Bot: {PERM_LABELS.get(p, p.replace('_', ' ').title())}")
        elif "has_permissions" in qname:
            for p, enabled in freevars.get("perms", {}).items():
                if enabled:
                    add(PERM_LABELS.get(p, p.replace("_", " ").title()))
        elif "has_role" in qname or "has_any_role" in qname:
            add("Role Required")

    return tags


def _perm_text(cmd: commands.Command, *, include_scope: bool = False) -> str:
    tags = _extract_permissions(cmd)
    if not include_scope:
        tags = [t for t in tags if t != "Server Only"]
    return ", ".join(tags)


def _category_entries(cat: CategoryMeta, prefix: str) -> list[HelpEntry]:
    """Flatten a category into clean, scannable command entries."""
    entries: list[HelpEntry] = []

    for cmd in cat.commands:
        desc = cmd.description or cmd.help or "No description."
        if isinstance(cmd, commands.Group):
            mapped, mapped_desc = _mapped_subcommand(cmd)
            if mapped:
                sig = _clean_signature(cmd)
                sig_str = f" {sig}" if sig else ""
                base = f"/{cmd.name} {mapped}{sig_str}" if prefix == "/" else f"{prefix}{cmd.name}{sig_str}"
                entries.append(
                    HelpEntry(
                        usage=base,
                        description=mapped_desc or desc,
                        permission=_perm_text(cmd),
                    )
                )

            for sub in sorted(cmd.commands, key=lambda s: s.name):
                if sub.hidden:
                    continue
                sig = _clean_signature(sub)
                sig_str = f" {sig}" if sig else ""
                entries.append(
                    HelpEntry(
                        usage=f"{prefix}{sub.qualified_name}{sig_str}",
                        description=sub.description or sub.help or "",
                        permission=_perm_text(sub),
                    )
                )
        else:
            sig = _clean_signature(cmd)
            sig_str = f" {sig}" if sig else ""
            entries.append(
                HelpEntry(
                    usage=f"{prefix}{cmd.name}{sig_str}",
                    description=desc,
                    permission=_perm_text(cmd),
                )
            )

    return entries


def _is_hybrid(bot, cmd: commands.Command) -> bool:
    root_name = cmd.root_parent.name if cmd.root_parent else cmd.name
    slash_names = {
        c.name for c in (*bot.pending_application_commands, *bot.application_commands)
    }
    return root_name in slash_names


def _usage(cmd: commands.Command, prefix: str) -> str:
    sig = _clean_signature(cmd)
    sig_str = f" {sig}" if sig else ""
    if prefix == "/" and isinstance(cmd, commands.Group):
        mapped, _ = _mapped_subcommand(cmd)
        if mapped:
            return f"/{cmd.qualified_name} {mapped}{sig_str}"
    return f"{prefix}{cmd.qualified_name}{sig_str}"


def _active_prefix(ctx: bridge.BridgeContext) -> str:
    if isinstance(ctx, bridge.BridgeApplicationContext):
        return "/"
    return getattr(ctx, "clean_prefix", None) or getattr(ctx, "prefix", None) or "/"


def _resolve_query(bot, query: str) -> tuple[str, CategoryMeta | commands.Command] | None:
    cleaned = query.strip().lstrip("/").lower()
    if not cleaned:
        return None

    cats = _collect_categories(bot)
    if cleaned in cats:
        return ("category", cats[cleaned])
    for cat in cats.values():
        if cleaned == cat.label.lower():
            return ("category", cat)

    cmd = bot.get_command(cleaned)
    if cmd and not cmd.hidden:
        return ("command", cmd)

    parts = cleaned.split()
    if len(parts) == 2:
        parent = bot.get_command(parts[0])
        if isinstance(parent, commands.Group):
            mapped, _ = _mapped_subcommand(parent)
            if mapped and mapped.lower() == parts[1]:
                return ("command", parent)

    return None


async def _autocomplete_help(ctx: discord.AutocompleteContext) -> list[str]:
    q = (ctx.value or "").lower()
    choices: list[str] = list(_collect_categories(ctx.bot))

    for cmd in sorted(ctx.bot.commands, key=lambda c: c.name):
        if cmd.hidden:
            continue
        choices.append(cmd.name)
        if isinstance(cmd, commands.Group):
            mapped, _ = _mapped_subcommand(cmd)
            if mapped:
                choices.append(f"{cmd.name} {mapped}")
            for sub in sorted(cmd.commands, key=lambda s: s.name):
                if not sub.hidden:
                    choices.append(sub.qualified_name)

    seen: set[str] = set()
    unique = [c for c in choices if not (c in seen or seen.add(c))]
    return [c for c in unique if q in c.lower()][:25]


class HelpView(ui.PersistentView):
    """Clean, per-category paginated Components V2 help browser."""

    def build(self) -> None:
        guild_id = self.state.get("guild_id")
        prefix = self.state.get("prefix") or self.bot.db.get_prefixes(guild_id)[0]
        section = self.state.get("section") or "overview"
        target = self.state.get("target")
        page = max(0, int(self.state.get("page") or 0))

        cats = _collect_categories(self.bot)
        prefixes = self.bot.db.get_prefixes(guild_id)
        all_prefixes = " or ".join(f"`{p}`" for p in [*prefixes, "/"])

        items: list[discord.ui.ViewItem] = []
        total_pages = 1

        # --- Content ---
        if target and (cmd := self.bot.get_command(target)):
            section = _folder_for_command(cmd)[0]
            items.append(discord.ui.TextDisplay(self._render_command(cmd, prefix)))
        elif section in cats:
            cat = cats[section]
            entries = _category_entries(cat, prefix)
            total_pages = max(1, math.ceil(len(entries) / ITEMS_PER_PAGE))
            page = min(page, total_pages - 1)
            chunk = entries[page * ITEMS_PER_PAGE : (page + 1) * ITEMS_PER_PAGE]
            items.append(
                discord.ui.TextDisplay(
                    self._render_category(cat, chunk, page, total_pages, prefix)
                )
            )
        else:
            section = "overview"
            header_text = (
                f"### {emoji.get('overview')} Aiko Help\n"
                f"Pick a category below to view commands."
            )
            avatar_url = self.bot.user.display_avatar.url if self.bot.user else None
            if avatar_url:
                items.append(
                    discord.ui.Section(
                        discord.ui.TextDisplay(header_text),
                        accessory=discord.ui.Thumbnail(avatar_url),
                    )
                )
            else:
                items.append(discord.ui.TextDisplay(header_text))
            items.append(discord.ui.Separator())
            items.append(
                discord.ui.TextDisplay(self._render_overview(cats, prefix, all_prefixes))
            )

        # --- Category dropdown (single control for switching sections, including Overview) ---
        options = [
            discord.SelectOption(
                label="Overview",
                value="overview",
                emoji=emoji.obj("overview"),
                description="All categories",
                default=(section == "overview" and not target),
            )
        ]
        for cat in cats.values():
            count = len(_category_entries(cat, prefix))
            options.append(
                discord.SelectOption(
                    label=cat.label,
                    value=cat.key,
                    emoji=emoji.obj(cat.key),
                    description=f"{count} command{'s' if count != 1 else ''}",
                    default=(section == cat.key and not target),
                )
            )

        select = discord.ui.Select(
            placeholder="Select a category...",
            options=options[:25],
            custom_id="aiko:help:category",
        )
        select.callback = self._on_select

        # --- Controls row: only show pagination buttons when the current section has >1 page ---
        prev_btn = discord.ui.Button(
            label="◀",
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:help:prev",
            disabled=(page <= 0),
        )
        page_btn = discord.ui.Button(
            label=f"{page + 1} / {total_pages}",
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:help:indicator",
            disabled=True,
        )
        next_btn = discord.ui.Button(
            label="▶",
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:help:next",
            disabled=(page >= total_pages - 1),
        )
        close_btn = discord.ui.Button(
            label="Close",
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:help:close",
        )

        prev_btn.callback = self._on_prev
        next_btn.callback = self._on_next
        close_btn.callback = self._on_close

        items.append(discord.ui.Separator())
        items.append(discord.ui.ActionRow(select))
        # Keep prev/next registered on the fallback handler (section == 'overview' & no guild_id),
        # and only render them on multi-page categories for real users.
        show_pager = total_pages > 1 or guild_id is None
        if show_pager and not target:
            items.append(discord.ui.ActionRow(prev_btn, page_btn, next_btn, close_btn))
        else:
            items.append(discord.ui.ActionRow(close_btn))

        self.add_item(discord.ui.Container(*items, color=ui.ACCENT))

    def _render_overview(
        self,
        cats: dict[str, CategoryMeta],
        prefix: str,
        all_prefixes: str,
    ) -> str:
        lines = [f"{emoji.get(cat.key)} **{cat.label}** — {cat.summary}" for cat in cats.values()]
        lines.append(
            f"\n-# Use {all_prefixes} before any command · `{prefix}help <command>` for details"
        )
        return "\n".join(lines)

    def _render_category(
        self,
        cat: CategoryMeta,
        entries: list[HelpEntry],
        page: int,
        total_pages: int,
        prefix: str,
    ) -> str:
        page_tag = f" ({page + 1}/{total_pages})" if total_pages > 1 else ""
        lines = [f"### {emoji.get(cat.key)} {cat.label}{page_tag}"]

        for entry in entries:
            perm = f" · *{entry.permission}*" if entry.permission else ""
            lines.append(f"`{entry.usage}`{perm}\n-# {entry.description}")

        lines.append(f"\n-# Run `{prefix}help <command>` for aliases and full details")
        return "\n".join(lines)

    def _render_command(self, cmd: commands.Command, prefix: str) -> str:
        key, label = _folder_for_command(cmd)
        desc = cmd.description or cmd.help or "No description."
        perms = _perm_text(cmd, include_scope=True) or "Everyone"
        mode = "Slash & Prefix" if _is_hybrid(self.bot, cmd) else "Prefix only"

        if isinstance(cmd, commands.Group):
            sub_count = len([s for s in cmd.commands if not s.hidden])
            kind = f"Command group ({sub_count} subcommands)"
        elif cmd.parent:
            kind = f"Subcommand of {cmd.parent.qualified_name}"
        else:
            kind = "Command"

        usage_str = f"`{_usage(cmd, prefix)}`"
        if prefix != "/" and isinstance(cmd, commands.Group):
            mapped, _ = _mapped_subcommand(cmd)
            if mapped:
                usage_str += f" (slash: `/{cmd.qualified_name} {mapped}`)"

        lines = [
            f"### {emoji.get(key)} `{prefix}{cmd.qualified_name}`",
            desc,
            "",
            f"**Category** {label} · **Type** {kind}",
            f"**Usage** {usage_str}",
            f"**Available** {mode} · **Permissions** {perms}",
        ]
        if cmd.aliases:
            aliases = ", ".join(f"`{a}`" for a in cmd.aliases)
            lines.append(f"**Aliases** {aliases}")

        if isinstance(cmd, commands.Group):
            subs = [s for s in sorted(cmd.commands, key=lambda s: s.name) if not s.hidden]
            if subs:
                lines.append("\n**Subcommands**")
                for sub in subs:
                    sig = _clean_signature(sub)
                    sig_str = f" {sig}" if sig else ""
                    sub_desc = sub.description or sub.help or ""
                    lines.append(f"• `{prefix}{sub.qualified_name}{sig_str}` — {sub_desc}")

        return "\n".join(lines)

    def _ctx_state(self, interaction: discord.Interaction) -> tuple[int | None, str, str, int]:
        guild_id = interaction.guild_id
        prefix = self.state.get("prefix")
        section = self.state.get("section")
        page = self.state.get("page")

        if (page is None or section is None or prefix is None) and interaction.message:
            cats = _collect_categories(self.bot)
            for comp in self._walk_raw_components(interaction.message.components):
                cid = getattr(comp, "custom_id", None)
                if page is None and cid == "aiko:help:indicator":
                    label = getattr(comp, "label", "") or ""
                    if "/" in label:
                        left = label.split("/", 1)[0].strip()
                        if left.isdigit():
                            page = max(0, int(left) - 1)
                content = getattr(comp, "content", None) or ""
                if section is None and content.startswith("### "):
                    first = content.splitlines()[0].lower()
                    for key, cat in cats.items():
                        if cat.label.lower() in first:
                            section = key
                            break
                if prefix is None and "help <command>`" in content:
                    before = content.split("help <command>`", 1)[0]
                    if "`" in before:
                        prefix = before.rsplit("`", 1)[1]

        if not prefix:
            prefix = self.bot.db.get_prefixes(guild_id)[0]
        return guild_id, prefix, section or "overview", int(page or 0)

    @staticmethod
    def _walk_raw_components(components):
        for comp in components or ():
            yield comp
            for attr in ("children", "components", "items"):
                sub = getattr(comp, attr, None)
                if sub:
                    yield from HelpView._walk_raw_components(sub)
            acc = getattr(comp, "accessory", None)
            if acc:
                yield acc

    async def _on_select(self, interaction: discord.Interaction) -> None:
        guild_id, prefix, _, _ = self._ctx_state(interaction)
        values = interaction.data.get("values", []) if interaction.data else []
        chosen = values[0] if values else "overview"
        await self.renew(
            interaction,
            guild_id=guild_id,
            prefix=prefix,
            section=chosen,
            page=0,
            target=None,
        )

    async def _on_prev(self, interaction: discord.Interaction) -> None:
        guild_id, prefix, section, page = self._ctx_state(interaction)
        await self.renew(
            interaction,
            guild_id=guild_id,
            prefix=prefix,
            section=section,
            page=max(0, page - 1),
            target=None,
        )

    async def _on_next(self, interaction: discord.Interaction) -> None:
        guild_id, prefix, section, page = self._ctx_state(interaction)
        await self.renew(
            interaction,
            guild_id=guild_id,
            prefix=prefix,
            section=section,
            page=page + 1,
            target=None,
        )

    async def _on_close(self, interaction: discord.Interaction) -> None:
        owner_id = self.state.get("author_id")
        if (
            owner_id
            and interaction.user
            and interaction.user.id != owner_id
            and not (
                isinstance(interaction.user, discord.Member)
                and interaction.user.guild_permissions.manage_messages
            )
        ):
            return await interaction.response.send_message(
                view=ui.err("Only the person who opened this help menu can close it."),
                ephemeral=True,
            )
        try:
            await interaction.response.defer()
            if interaction.message:
                await interaction.message.delete()
        except discord.HTTPException:
            pass


class Help(commands.Cog):
    emoji = "📖"
    category = "Help"

    def __init__(self, bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or not self.bot.user or not message.content:
            return
        content = message.content.strip()
        if content not in (f"<@{self.bot.user.id}>", f"<@!{self.bot.user.id}>"):
            return

        guild_id = message.guild.id if message.guild else None
        prefix = self.bot.db.get_prefixes(guild_id)[0]
        await message.reply(
            view=HelpView(
                self.bot,
                guild_id=guild_id,
                prefix=prefix,
                author_id=message.author.id,
                section="overview",
                page=0,
            ),
            mention_author=False,
        )

    @bridge.bridge_command(
        name="help",
        aliases=["h", "cmds", "commands"],
        description="Browse commands by category or inspect a command.",
    )
    @bridge.bridge_option(
        "query",
        str,
        description="Category, command, or subcommand",
        required=False,
        default=None,
        autocomplete=_autocomplete_help,
    )
    async def help_cmd(self, ctx: bridge.BridgeContext, *, query: str | None = None):
        guild_id = ctx.guild.id if ctx.guild else None
        prefix = _active_prefix(ctx)

        if not query:
            return await ctx.respond(
                view=HelpView(
                    self.bot,
                    guild_id=guild_id,
                    prefix=prefix,
                    author_id=ctx.author.id,
                    section="overview",
                    page=0,
                )
            )

        found = _resolve_query(self.bot, query)
        if not found:
            return await ctx.respond(
                view=ui.err(f"No category or command found for `{query}`."),
                ephemeral=True,
            )

        kind, obj = found
        if kind == "category":
            assert isinstance(obj, CategoryMeta)
            view = HelpView(
                self.bot,
                guild_id=guild_id,
                prefix=prefix,
                author_id=ctx.author.id,
                section=obj.key,
                page=0,
            )
        else:
            assert isinstance(obj, commands.Command)
            cat_key = _folder_for_command(obj)[0]
            view = HelpView(
                self.bot,
                guild_id=guild_id,
                prefix=prefix,
                author_id=ctx.author.id,
                section=cat_key,
                target=obj.qualified_name,
            )
        await ctx.respond(view=view)


def setup(bot):
    bot.add_cog(Help(bot))
