from dataclasses import dataclass

import discord
from discord.ext import bridge, commands

from core import ui

COMMANDS_PER_PAGE = 5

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
    emoji: str
    module_path: str
    commands: list[commands.Command]


@dataclass(slots=True)
class HelpPage:
    kind: str  # "overview" | "category"
    key: str
    category: CategoryMeta | None = None
    chunk: list[commands.Command] | None = None
    sub_index: int = 1
    sub_total: int = 1


def _folder_for_command(cmd: commands.Command) -> tuple[str, str, str, str]:
    cog = cmd.cog
    mod = cog.__class__.__module__ if cog else "core"
    parts = mod.split(".")

    if len(parts) >= 2 and parts[0] == "modules":
        folder = parts[1]
        file_path = f"{'/'.join(parts)}.py"
    else:
        folder = (cmd.cog_name or "general").lower()
        file_path = f"{mod}.py"

    label = getattr(cog, "category", None) or folder.title()
    emoji = getattr(cog, "emoji", None) or FOLDER_EMOJIS.get(folder, "✨")
    return folder, label, emoji, file_path


def _collect_categories(bot) -> dict[str, CategoryMeta]:
    cats: dict[str, CategoryMeta] = {}
    for cmd in sorted(bot.commands, key=lambda c: c.name):
        if cmd.hidden:
            continue
        key, label, emoji, file_path = _folder_for_command(cmd)
        if key not in cats:
            cats[key] = CategoryMeta(
                key=key,
                label=label,
                emoji=emoji,
                module_path=file_path,
                commands=[],
            )
        cats[key].commands.append(cmd)
    return dict(sorted(cats.items()))


def _mapped_subcommand(group: commands.Group) -> tuple[str | None, str | None]:
    meta = getattr(group.callback, "__custom_map_to__", None)
    if isinstance(meta, dict):
        return meta.get("name"), meta.get("description")
    return None, None


def _build_pages(cats: dict[str, CategoryMeta]) -> tuple[list[HelpPage], dict[str, int]]:
    """Build flat paginated book: [Overview, Cat1 p1, Cat1 p2, Cat2 p1, ...]."""
    pages: list[HelpPage] = [HelpPage(kind="overview", key="overview")]
    cat_start: dict[str, int] = {"overview": 0}

    for cat in cats.values():
        cat_start[cat.key] = len(pages)
        # Split commands into compact chunks (groups count heavier so pages stay neat)
        chunks: list[list[commands.Command]] = []
        current: list[commands.Command] = []
        weight = 0
        for cmd in cat.commands:
            cmd_weight = 3 if isinstance(cmd, commands.Group) else 1
            if current and weight + cmd_weight > COMMANDS_PER_PAGE:
                chunks.append(current)
                current = []
                weight = 0
            current.append(cmd)
            weight += cmd_weight
        if current:
            chunks.append(current)

        total_sub = max(len(chunks), 1)
        for idx, chunk in enumerate(chunks, start=1):
            pages.append(
                HelpPage(
                    kind="category",
                    key=cat.key,
                    category=cat,
                    chunk=chunk,
                    sub_index=idx,
                    sub_total=total_sub,
                )
            )

    return pages, cat_start


def _extract_permissions(cmd: commands.Command) -> list[str]:
    tags: list[str] = []

    def add(tag: str) -> None:
        if tag not in tags:
            tags.append(tag)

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
    return " · ".join(tags)


def _is_hybrid(bot, cmd: commands.Command) -> bool:
    root_name = cmd.root_parent.name if cmd.root_parent else cmd.name
    slash_names = {
        c.name for c in (*bot.pending_application_commands, *bot.application_commands)
    }
    return root_name in slash_names


def _clean_signature(cmd: commands.Command) -> str:
    parts: list[str] = []
    for name, param in cmd.clean_params.items():
        if param.default is param.empty:
            parts.append(f"<{name}>")
        else:
            parts.append(f"[{name}]")
    return " ".join(parts)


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
    """Clean, paginated Components V2 help browser."""

    def build(self) -> None:
        guild_id = self.state.get("guild_id")
        prefix = self.state.get("prefix") or self.bot.db.get_prefixes(guild_id)[0]
        target = self.state.get("target")

        cats = _collect_categories(self.bot)
        pages, cat_start = _build_pages(cats)
        total_pages = len(pages)

        idx = int(self.state.get("page_index") or 0)
        idx = max(0, min(idx, total_pages - 1))
        current_page = pages[idx]

        prefixes = self.bot.db.get_prefixes(guild_id)
        prefix_list = " ".join(f"`{p}`" for p in [*prefixes, "/"])

        items: list[discord.ui.ViewItem] = []

        # --- Content section ---
        if target and (cmd := self.bot.get_command(target)):
            active_key = _folder_for_command(cmd)[0]
            items.append(discord.ui.TextDisplay(self._render_command(cmd, prefix)))
        elif current_page.kind == "overview":
            active_key = "overview"
            header_text = (
                f"### ✦ Aiko\n"
                f"Browse {len(cats)} modules with the menu or arrows below."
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
            items.append(discord.ui.TextDisplay(self._render_overview_list(cats, prefix, prefix_list)))
        else:
            active_key = current_page.key
            items.append(
                discord.ui.TextDisplay(self._render_category_page(current_page, prefix, prefix_list))
            )

        # --- Category dropdown ---
        options = [
            discord.SelectOption(
                label="Overview",
                value="overview",
                emoji="✨",
                description="All modules",
                default=(active_key == "overview" and not target),
            )
        ]
        for cat in cats.values():
            total = sum(
                (len(c.commands) + (1 if _mapped_subcommand(c)[0] else 0))
                if isinstance(c, commands.Group)
                else 1
                for c in cat.commands
            )
            options.append(
                discord.SelectOption(
                    label=cat.label,
                    value=cat.key,
                    emoji=cat.emoji,
                    description=f"{total} command{'s' if total != 1 else ''}",
                    default=(active_key == cat.key and not target),
                )
            )

        select = discord.ui.Select(
            placeholder="Jump to category...",
            options=options[:25],
            custom_id="aiko:help:category",
        )
        select.callback = self._on_select

        # --- Pagination & controls row ---
        prev_btn = discord.ui.Button(
            label="◀",
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:help:prev",
            disabled=(bool(target) or idx <= 0),
        )
        page_btn = discord.ui.Button(
            label="Detail" if target else f"{idx + 1} / {total_pages}",
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:help:indicator",
            disabled=True,
        )
        next_btn = discord.ui.Button(
            label="▶",
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:help:next",
            disabled=(bool(target) or idx >= total_pages - 1),
        )
        home_btn = discord.ui.Button(
            label="Home",
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:help:home",
            disabled=(idx == 0 and not target),
        )
        close_btn = discord.ui.Button(
            label="✕",
            style=discord.ButtonStyle.danger,
            custom_id="aiko:help:close",
        )

        prev_btn.callback = self._on_prev
        next_btn.callback = self._on_next
        home_btn.callback = self._on_home
        close_btn.callback = self._on_close

        items.append(discord.ui.Separator())
        items.append(discord.ui.ActionRow(select))
        items.append(discord.ui.ActionRow(prev_btn, page_btn, next_btn, home_btn, close_btn))

        self.add_item(discord.ui.Container(*items, color=ui.ACCENT))

    def _render_overview_list(
        self,
        cats: dict[str, CategoryMeta],
        prefix: str,
        prefix_list: str,
    ) -> str:
        lines: list[str] = []
        for cat in cats.values():
            groups = [c for c in cat.commands if isinstance(c, commands.Group)]
            singles = [c for c in cat.commands if not isinstance(c, commands.Group)]
            parts: list[str] = []
            if groups:
                sub_total = sum(
                    len(g.commands) + (1 if _mapped_subcommand(g)[0] else 0) for g in groups
                )
                parts.append(f"{len(groups)} group{'s' if len(groups) != 1 else ''} ({sub_total})")
            if singles:
                parts.append(f"{len(singles)} cmd{'s' if len(singles) != 1 else ''}")
            summary = " · ".join(parts)
            lines.append(f"{cat.emoji} {cat.label} — `{summary}`")

        lines.append(f"\n-# Prefix `{prefix}`  ·  All {prefix_list}  ·  `{prefix}help <cmd>`")
        return "\n".join(lines)

    def _render_category_page(
        self,
        page: HelpPage,
        prefix: str,
        prefix_list: str,
    ) -> str:
        assert page.category is not None
        cat = page.category
        sub_tag = f"  ({page.sub_index}/{page.sub_total})" if page.sub_total > 1 else ""
        lines = [
            f"### {cat.emoji} {cat.label}{sub_tag}",
            f"-# {cat.module_path}",
            "",
        ]

        for cmd in page.chunk or []:
            desc = cmd.description or cmd.help or "No description."
            perms = _perm_text(cmd)
            meta_parts: list[str] = []
            if isinstance(cmd, commands.Group):
                meta_parts.append("group")
            if cmd.aliases and prefix != "/":
                meta_parts.append(", ".join(cmd.aliases))
            if perms:
                meta_parts.append(perms)
            meta = f"  ·  *{ ' · '.join(meta_parts) }*" if meta_parts else ""

            if isinstance(cmd, commands.Group):
                lines.append(f"📁 `{prefix}{cmd.name}`{meta}")
                mapped, mapped_desc = _mapped_subcommand(cmd)
                subs = [s for s in sorted(cmd.commands, key=lambda s: s.name) if not s.hidden]

                entries: list[tuple[str, str]] = []
                if mapped:
                    base_usage = f"/{cmd.name} {mapped}" if prefix == "/" else f"{prefix}{cmd.name}"
                    entries.append((f"`{base_usage}`", mapped_desc or desc))

                for sub in subs:
                    sub_sig = _clean_signature(sub)
                    sub_sig_str = f" {sub_sig}" if sub_sig else ""
                    sub_aliases = (
                        f" ({', '.join(sub.aliases)})" if (sub.aliases and prefix != "/") else ""
                    )
                    sub_desc = sub.description or sub.help or ""
                    entries.append((f"`{prefix}{sub.qualified_name}{sub_sig_str}`{sub_aliases}", sub_desc))

                for i, (head, sub_desc) in enumerate(entries):
                    branch = "└─" if i == len(entries) - 1 else "├─"
                    tail = f" — {sub_desc}" if sub_desc else ""
                    lines.append(f"{branch} {head}{tail}")
                lines.append("")
            else:
                sig = _clean_signature(cmd)
                sig_str = f" {sig}" if sig else ""
                lines.append(f"`{prefix}{cmd.name}{sig_str}`{meta}\n-# {desc}")

        lines.append(f"\n-# Prefix `{prefix}`  ·  All {prefix_list}  ·  `{prefix}help <cmd>`")
        return "\n".join(lines).strip()

    def _render_command(self, cmd: commands.Command, prefix: str) -> str:
        _, label, emoji, file_path = _folder_for_command(cmd)
        desc = cmd.description or cmd.help or "No description."
        perms = _perm_text(cmd, include_scope=True) or "Everyone"
        mode = "Hybrid (Slash + Prefix)" if _is_hybrid(self.bot, cmd) else "Prefix Only"

        if isinstance(cmd, commands.Group):
            sub_count = len([s for s in cmd.commands if not s.hidden])
            kind = f"Group ({sub_count} subcommands)"
        elif cmd.parent:
            kind = f"Subcommand of {cmd.parent.qualified_name}"
        else:
            kind = "Command"

        usage_str = f"`{_usage(cmd, prefix)}`"
        if prefix != "/" and isinstance(cmd, commands.Group):
            mapped, _ = _mapped_subcommand(cmd)
            if mapped:
                usage_str += f"  (slash: `/{cmd.qualified_name} {mapped}`)"

        aliases = ", ".join(f"`{a}`" for a in cmd.aliases) if cmd.aliases else "none"

        lines = [
            f"### {emoji} `{prefix}{cmd.qualified_name}`",
            desc,
            "",
            f"Type: `{kind}`  ·  Mode: `{mode}`",
            f"Module: {emoji} {label} (`{file_path}`)",
            f"Usage: {usage_str}",
            f"Aliases: {aliases}",
            f"Permissions: `{perms}`",
        ]

        if isinstance(cmd, commands.Group):
            subs = [s for s in sorted(cmd.commands, key=lambda s: s.name) if not s.hidden]
            if subs:
                lines.append("")
                for i, sub in enumerate(subs):
                    branch = "└─" if i == len(subs) - 1 else "├─"
                    sub_sig = _clean_signature(sub)
                    sub_sig_str = f" {sub_sig}" if sub_sig else ""
                    sub_desc = sub.description or sub.help or ""
                    lines.append(f"{branch} `{prefix}{sub.qualified_name}{sub_sig_str}` — {sub_desc}")

        return "\n".join(lines)

    def _ctx_state(self, interaction: discord.Interaction) -> tuple[int | None, str, int]:
        guild_id = interaction.guild_id
        prefix = self.state.get("prefix")
        idx = self.state.get("page_index")

        # Recover current page & prefix from message components after a bot restart
        if (idx is None or prefix is None) and interaction.message:
            for comp in self._walk_raw_components(interaction.message.components):
                cid = getattr(comp, "custom_id", None)
                if idx is None and cid == "aiko:help:indicator":
                    label = getattr(comp, "label", "") or ""
                    if "/" in label:
                        left = label.split("/", 1)[0].strip()
                        if left.isdigit():
                            idx = max(0, int(left) - 1)
                if prefix is None:
                    content = getattr(comp, "content", None) or ""
                    if "-# Prefix `" in content:
                        after = content.split("-# Prefix `", 1)[1]
                        if "`" in after:
                            prefix = after.split("`", 1)[0]

        if not prefix:
            prefix = self.bot.db.get_prefixes(guild_id)[0]
        return guild_id, prefix, int(idx or 0)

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
        guild_id, prefix, _ = self._ctx_state(interaction)
        values = interaction.data.get("values", []) if interaction.data else []
        chosen = values[0] if values else "overview"
        _, cat_start = _build_pages(_collect_categories(self.bot))
        await self.renew(
            interaction,
            guild_id=guild_id,
            prefix=prefix,
            page_index=cat_start.get(chosen, 0),
            target=None,
        )

    async def _on_prev(self, interaction: discord.Interaction) -> None:
        guild_id, prefix, idx = self._ctx_state(interaction)
        await self.renew(
            interaction,
            guild_id=guild_id,
            prefix=prefix,
            page_index=max(0, idx - 1),
            target=None,
        )

    async def _on_next(self, interaction: discord.Interaction) -> None:
        guild_id, prefix, idx = self._ctx_state(interaction)
        pages, _ = _build_pages(_collect_categories(self.bot))
        await self.renew(
            interaction,
            guild_id=guild_id,
            prefix=prefix,
            page_index=min(len(pages) - 1, idx + 1),
            target=None,
        )

    async def _on_home(self, interaction: discord.Interaction) -> None:
        guild_id, prefix, _ = self._ctx_state(interaction)
        await self.renew(
            interaction,
            guild_id=guild_id,
            prefix=prefix,
            page_index=0,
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
                page_index=0,
            ),
            mention_author=False,
        )

    @bridge.bridge_command(
        name="help",
        aliases=["h", "cmds", "commands"],
        description="Browse all commands, groups, permissions, and aliases.",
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
        cats = _collect_categories(self.bot)
        _, cat_start = _build_pages(cats)

        if not query:
            return await ctx.respond(
                view=HelpView(
                    self.bot,
                    guild_id=guild_id,
                    prefix=prefix,
                    author_id=ctx.author.id,
                    page_index=0,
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
                page_index=cat_start.get(obj.key, 0),
            )
        else:
            assert isinstance(obj, commands.Command)
            cat_key = _folder_for_command(obj)[0]
            view = HelpView(
                self.bot,
                guild_id=guild_id,
                prefix=prefix,
                author_id=ctx.author.id,
                page_index=cat_start.get(cat_key, 0),
                target=obj.qualified_name,
            )
        await ctx.respond(view=view)


def setup(bot):
    bot.add_cog(Help(bot))
