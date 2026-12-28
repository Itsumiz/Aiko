from dataclasses import dataclass

import discord
from discord.ext import bridge, commands

from core import ui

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


def _folder_for_command(cmd: commands.Command) -> tuple[str, str, str, str]:
    """Return (key, label, emoji, module_file) for a command's owning cog/folder."""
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


def _extract_permissions(cmd: commands.Command) -> list[str]:
    """Inspect decorators/checks on a command into clean permission tags."""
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
            perms = freevars.get("perms", {})
            for p, enabled in perms.items():
                if enabled:
                    add(f"Bot: {PERM_LABELS.get(p, p.replace('_', ' ').title())}")
        elif "has_permissions" in qname:
            perms = freevars.get("perms", {})
            for p, enabled in perms.items():
                if enabled:
                    add(PERM_LABELS.get(p, p.replace("_", " ").title()))
        elif "has_role" in qname or "has_any_role" in qname:
            add("Role Required")

    return tags


def _perm_badges(cmd: commands.Command, *, include_scope: bool = False) -> str:
    tags = _extract_permissions(cmd)
    if not include_scope:
        tags = [t for t in tags if t != "Server Only"]
    return " ".join(f"`{t}`" for t in tags)


def _mapped_subcommand(group: commands.Group) -> tuple[str | None, str | None]:
    meta = getattr(group.callback, "__custom_map_to__", None)
    if isinstance(meta, dict):
        return meta.get("name"), meta.get("description")
    return None, None


def _is_hybrid(bot, cmd: commands.Command) -> bool:
    root_name = cmd.root_parent.name if cmd.root_parent else cmd.name
    slash_names = {
        c.name
        for c in (*bot.pending_application_commands, *bot.application_commands)
    }
    return root_name in slash_names


def _usage(cmd: commands.Command, prefix: str) -> str:
    sig = f" {cmd.signature}" if cmd.signature else ""
    if prefix == "/" and isinstance(cmd, commands.Group):
        mapped, _ = _mapped_subcommand(cmd)
        if mapped:
            return f"/{cmd.qualified_name} {mapped}{sig}"
    return f"{prefix}{cmd.qualified_name}{sig}"


def _active_prefix(ctx: bridge.BridgeContext) -> str:
    if isinstance(ctx, bridge.BridgeApplicationContext):
        return "/"
    return getattr(ctx, "clean_prefix", None) or getattr(ctx, "prefix", None) or "/"


def _resolve_query(bot, query: str) -> tuple[str, CategoryMeta | commands.Command] | None:
    """Resolve a category key, command/alias, subcommand/alias, or mapped slash subcommand."""
    cleaned = query.strip().lstrip("/").lower()
    if not cleaned:
        return None

    cats = _collect_categories(bot)
    if cleaned in cats:
        return ("category", cats[cleaned])
    for cat in cats.values():
        if cleaned == cat.label.lower():
            return ("category", cat)

    # Exact or alias lookup via commands.Bot.get_command (handles groups + aliases!)
    cmd = bot.get_command(cleaned)
    if cmd and not cmd.hidden:
        return ("command", cmd)

    # Support mapped slash subcommand lookup like "prefix list" or "ticket setup"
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
    choices: list[str] = []

    for key in _collect_categories(ctx.bot):
        choices.append(key)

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
    """Interactive Components V2 help browser (overview, categories, command details)."""

    def build(self) -> None:
        guild_id = self.state.get("guild_id")
        prefix = self.state.get("prefix") or self.bot.db.get_prefixes(guild_id)[0]
        page = self.state.get("page") or "overview"
        target = self.state.get("target")

        cats = _collect_categories(self.bot)
        prefixes = self.bot.db.get_prefixes(guild_id)
        prefix_list = " ".join(f"`{p}`" for p in [*prefixes, "/"])

        if page == "command" and target:
            cmd = self.bot.get_command(target)
            if cmd:
                body = self._render_command(cmd, prefix)
            else:
                page = "overview"
                body = self._render_overview(cats, prefix, prefix_list)
        elif page in cats:
            body = self._render_category(cats[page], prefix, prefix_list)
        else:
            page = "overview"
            body = self._render_overview(cats, prefix, prefix_list)

        options = [
            discord.SelectOption(
                label="Overview",
                value="overview",
                emoji="✨",
                description="All modules & commands",
                default=(page == "overview"),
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
                    default=(page == cat.key),
                )
            )

        select = discord.ui.Select(
            placeholder="Browse category...",
            options=options[:25],
            custom_id="aiko:help:category",
        )
        select.callback = self._on_select

        home_btn = discord.ui.Button(
            label="Overview",
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:help:home",
            disabled=(page == "overview"),
        )
        home_btn.callback = self._on_home

        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(body),
                discord.ui.ActionRow(select),
                discord.ui.ActionRow(home_btn),
                color=ui.ACCENT,
            )
        )

    def _render_overview(
        self,
        cats: dict[str, CategoryMeta],
        prefix: str,
        prefix_list: str,
    ) -> str:
        lines = ["### ✦ Aiko Help"]
        for cat in cats.values():
            names = []
            for cmd in cat.commands:
                tag = f"📁 `{cmd.name}`" if isinstance(cmd, commands.Group) else f"`{cmd.name}`"
                names.append(tag)
            lines.append(f"{cat.emoji} **{cat.label}** · {' '.join(names)}")

        lines.append(
            f"-# Active: `{prefix}`  ·  All: {prefix_list}  ·  `{prefix}help <command>` for details"
        )
        return "\n".join(lines)

    def _render_category(
        self,
        cat: CategoryMeta,
        prefix: str,
        prefix_list: str,
    ) -> str:
        lines = [f"### {cat.emoji} {cat.label}  `{cat.module_path}`"]

        for cmd in cat.commands:
            desc = cmd.description or cmd.help or "No description."
            perms = _perm_badges(cmd)
            perm_str = f" {perms}" if perms else ""
            alias_str = (
                f" *(aliases: {', '.join(f'`{a}`' for a in cmd.aliases)})*"
                if (cmd.aliases and prefix != "/")
                else ""
            )

            if isinstance(cmd, commands.Group):
                lines.append(
                    f"📁 **`{prefix}{cmd.name}`** *(group)*{alias_str}{perm_str}\n"
                    f"-# {desc}"
                )
                mapped, mapped_desc = _mapped_subcommand(cmd)
                subs = [s for s in sorted(cmd.commands, key=lambda s: s.name) if not s.hidden]

                entries: list[tuple[str, str]] = []
                if mapped:
                    base_usage = f"/{cmd.name} {mapped}" if prefix == "/" else f"{prefix}{cmd.name}"
                    entries.append((f"`{base_usage}`", mapped_desc or desc))

                for sub in subs:
                    sub_sig = f" {sub.signature}" if sub.signature else ""
                    sub_perms = _perm_badges(sub)
                    sub_aliases = (
                        f" ({', '.join(f'`{a}`' for a in sub.aliases)})"
                        if (sub.aliases and prefix != "/")
                        else ""
                    )
                    sub_desc = sub.description or sub.help or ""
                    extra = f" {sub_perms}" if sub_perms else ""
                    entries.append(
                        (f"`{prefix}{sub.qualified_name}{sub_sig}`{sub_aliases}{extra}", sub_desc)
                    )

                for idx, (head, sub_desc) in enumerate(entries):
                    branch = "└─" if idx == len(entries) - 1 else "├─"
                    tail = f" — {sub_desc}" if sub_desc else ""
                    lines.append(f"{branch} {head}{tail}")
            else:
                sig = f" {cmd.signature}" if cmd.signature else ""
                lines.append(
                    f"◆ **`{prefix}{cmd.name}{sig}`**{alias_str}{perm_str} — {desc}"
                )

        lines.append(f"-# Prefixes: {prefix_list}  ·  `{prefix}help <command>` for full info")
        return "\n".join(lines)

    def _render_command(self, cmd: commands.Command, prefix: str) -> str:
        _, label, emoji, file_path = _folder_for_command(cmd)
        desc = cmd.description or cmd.help or "No description."
        perms = _perm_badges(cmd, include_scope=True) or "*Everyone*"
        mode = "Hybrid (Slash + Prefix)" if _is_hybrid(self.bot, cmd) else "Prefix Only"

        if isinstance(cmd, commands.Group):
            sub_count = len([s for s in cmd.commands if not s.hidden])
            kind = f"📁 Group ({sub_count} subcommands)"
        elif cmd.parent:
            kind = f"↳ Subcommand of `{cmd.parent.qualified_name}`"
        else:
            kind = "◆ Standalone Command"

        usage_str = f"`{_usage(cmd, prefix)}`"
        if prefix != "/" and isinstance(cmd, commands.Group):
            mapped, _ = _mapped_subcommand(cmd)
            if mapped:
                usage_str += f"  *(slash: `/{cmd.qualified_name} {mapped}`)*"

        aliases = ", ".join(f"`{a}`" for a in cmd.aliases) if cmd.aliases else "*none*"

        lines = [
            f"### {emoji} {prefix}{cmd.qualified_name}",
            desc,
            f"**Type** {kind}  ·  **Mode** `{mode}`",
            f"**Module** {emoji} {label} (`{file_path}`)",
            f"**Usage** {usage_str}",
            f"**Aliases** {aliases}",
            f"**Permissions** {perms}",
        ]

        if isinstance(cmd, commands.Group):
            subs = [s for s in sorted(cmd.commands, key=lambda s: s.name) if not s.hidden]
            if subs:
                lines.append("**Subcommands**")
                for idx, sub in enumerate(subs):
                    branch = "└─" if idx == len(subs) - 1 else "├─"
                    sub_sig = f" {sub.signature}" if sub.signature else ""
                    sub_desc = sub.description or sub.help or ""
                    lines.append(f"{branch} `{prefix}{sub.qualified_name}{sub_sig}` — {sub_desc}")

        return "\n".join(lines)

    def _current_prefix(self, interaction: discord.Interaction) -> str:
        return self.state.get("prefix") or self.bot.db.get_prefixes(interaction.guild_id)[0]

    async def _on_select(self, interaction: discord.Interaction) -> None:
        values = interaction.data.get("values", []) if interaction.data else []
        chosen = values[0] if values else "overview"
        await self.renew(
            interaction,
            guild_id=interaction.guild_id,
            prefix=self._current_prefix(interaction),
            page=chosen,
            target=None,
        )

    async def _on_home(self, interaction: discord.Interaction) -> None:
        await self.renew(
            interaction,
            guild_id=interaction.guild_id,
            prefix=self._current_prefix(interaction),
            page="overview",
            target=None,
        )


class Help(commands.Cog):
    emoji = "📖"
    category = "Help"

    def __init__(self, bot):
        self.bot = bot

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

        if not query:
            return await ctx.respond(
                view=HelpView(self.bot, guild_id=guild_id, prefix=prefix, page="overview")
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
            view = HelpView(self.bot, guild_id=guild_id, prefix=prefix, page=obj.key)
        else:
            assert isinstance(obj, commands.Command)
            view = HelpView(
                self.bot,
                guild_id=guild_id,
                prefix=prefix,
                page="command",
                target=obj.qualified_name,
            )
        await ctx.respond(view=view)


def setup(bot):
    bot.add_cog(Help(bot))
