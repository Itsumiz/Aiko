import math

import discord
from discord.ext import bridge, commands

from core import emoji, ui

MODS_PER_PAGE = 6


async def _all_modules(ctx: discord.AutocompleteContext) -> list[str]:
    q = (ctx.value or "").lower()
    items = ["all", *ctx.bot.loader.discover()]
    return [m for m in items if q in m.lower()][:25]


async def _loaded_modules(ctx: discord.AutocompleteContext) -> list[str]:
    q = (ctx.value or "").lower()
    return [m for m in ctx.bot.loader.loaded if q in m.lower()][:25]


async def _unloaded_modules(ctx: discord.AutocompleteContext) -> list[str]:
    q = (ctx.value or "").lower()
    return [m for m in ctx.bot.loader.unloaded if q in m.lower()][:25]


class ModulesView(ui.PersistentView):
    """Paginated Components V2 module dashboard with per-module inline Reload buttons."""

    def build(self) -> None:
        active = set(self.bot.loader.loaded)
        discovered = sorted(self.bot.loader.discover())
        total_pages = max(1, math.ceil(len(discovered) / MODS_PER_PAGE))
        idx = max(0, min(int(self.state.get("page_index") or 0), total_pages - 1))
        chunk = discovered[idx * MODS_PER_PAGE : (idx + 1) * MODS_PER_PAGE]
        status = self.state.get("status")

        header = f"### {emoji.get('dev')} Modules ({len(active)}/{len(discovered)})"
        if status:
            header += f"\n-# {status}"

        items: list[discord.ui.ViewItem] = [
            discord.ui.TextDisplay(header),
            discord.ui.Separator(),
        ]

        for slot, name in enumerate(chunk):
            is_on = name in active
            badge = emoji.get("on") if is_on else emoji.get("off")
            btn = discord.ui.Button(
                label="Reload" if is_on else "Load",
                emoji=emoji.obj("refresh"),
                style=discord.ButtonStyle.secondary,
                custom_id=f"aiko:dev:row:{slot}",
            )
            btn.callback = self._make_row_reload(slot)
            items.append(
                discord.ui.Section(
                    discord.ui.TextDisplay(f"{badge} `{name.replace('.', '/')}.py`"),
                    accessory=btn,
                )
            )

        reload_btn = discord.ui.Button(
            label="Reload All",
            emoji=emoji.obj("refresh"),
            style=discord.ButtonStyle.success,
            custom_id="aiko:dev:reload_all",
        )
        sync_btn = discord.ui.Button(
            label="Sync",
            emoji=emoji.obj("sync"),
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:dev:sync",
        )
        prev_btn = discord.ui.Button(
            label="◀",
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:dev:prev",
            disabled=(idx <= 0),
        )
        page_btn = discord.ui.Button(
            label=f"{idx + 1} / {total_pages}",
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:dev:indicator",
            disabled=True,
        )
        next_btn = discord.ui.Button(
            label="▶",
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:dev:next",
            disabled=(idx >= total_pages - 1),
        )
        reload_btn.callback = self._on_reload_all
        sync_btn.callback = self._on_sync
        prev_btn.callback = self._on_prev
        next_btn.callback = self._on_next

        items.append(discord.ui.Separator())
        items.append(discord.ui.ActionRow(prev_btn, page_btn, next_btn, reload_btn, sync_btn))
        self.add_item(discord.ui.Container(*items, color=ui.ACCENT))

    async def _check_owner(self, interaction: discord.Interaction) -> bool:
        if await self.bot.is_owner(interaction.user):
            return True
        await interaction.response.send_message(view=ui.err("Owner only."), ephemeral=True)
        return False

    def _current_page(self, interaction: discord.Interaction | None = None) -> int:
        if "page_index" in self.state:
            return int(self.state["page_index"] or 0)
        if interaction and interaction.message:
            stack = list(interaction.message.components or [])
            while stack:
                comp = stack.pop()
                if getattr(comp, "custom_id", None) == "aiko:dev:indicator":
                    label = getattr(comp, "label", "") or ""
                    if "/" in label:
                        left = label.split("/", 1)[0].strip()
                        if left.isdigit():
                            return max(0, int(left) - 1)
                for child in getattr(comp, "children", None) or getattr(comp, "items", None) or ():
                    stack.append(child)
        return 0

    def _make_row_reload(self, slot: int):
        async def _cb(interaction: discord.Interaction) -> None:
            if not await self._check_owner(interaction):
                return
            discovered = sorted(self.bot.loader.discover())
            idx = self._current_page(interaction)
            chunk = discovered[idx * MODS_PER_PAGE : (idx + 1) * MODS_PER_PAGE]
            if slot >= len(chunk):
                return await self.renew(interaction, page_index=0, status="refreshed")
            name = chunk[slot]
            try:
                self.bot.loader.reload(name)
                note = f"reloaded {name}"
            except Exception as err:
                note = f"failed {name}: {err}"
            await self.renew(interaction, page_index=idx, status=note)

        return _cb

    async def _on_prev(self, interaction: discord.Interaction) -> None:
        if not await self._check_owner(interaction):
            return
        await self.renew(interaction, page_index=max(0, self._current_page(interaction) - 1), status=None)

    async def _on_next(self, interaction: discord.Interaction) -> None:
        if not await self._check_owner(interaction):
            return
        await self.renew(interaction, page_index=self._current_page(interaction) + 1, status=None)

    async def _on_reload_all(self, interaction: discord.Interaction) -> None:
        if not await self._check_owner(interaction):
            return
        ok, bad = self.bot.loader.reload_all()
        note = f"reloaded {len(ok)}" + (f" · {len(bad)} failed" if bad else "")
        await self.renew(interaction, page_index=self._current_page(interaction), status=note)

    async def _on_sync(self, interaction: discord.Interaction) -> None:
        if not await self._check_owner(interaction):
            return
        await interaction.response.defer()
        check_guilds = (
            [interaction.guild_id]
            if (interaction.guild_id and not self.bot.debug_guilds)
            else []
        )
        await self.bot.sync_commands(check_guilds=check_guilds)
        await self.renew(interaction, page_index=self._current_page(interaction), status="commands synced")


class Dev(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def _module_main(self, ctx: bridge.BridgeContext):
        await ctx.respond(view=ModulesView(self.bot, page_index=0), ephemeral=True)

    @bridge.bridge_group(
        name="module",
        aliases=["mod", "cog"],
        description="Hot-reload and manage bot modules.",
        invoke_without_command=True,
        default_member_permissions=discord.Permissions(administrator=True),
    )
    @commands.is_owner()
    async def module(self, ctx: bridge.BridgeContext):
        await self._module_main(ctx)

    @module.command(name="list", description="List all modules.")
    @commands.is_owner()
    async def module_list(self, ctx: bridge.BridgeContext):
        await self._module_main(ctx)

    @module.command(aliases=["l"], description="Load a module.")
    @bridge.bridge_option("name", str, description="Module name", autocomplete=_unloaded_modules)
    @commands.is_owner()
    async def load(self, ctx: bridge.BridgeContext, name: str):
        try:
            self.bot.loader.load(name)
        except Exception as err:
            return await ctx.respond(view=ui.err(f"`{name}` — `{err}`"), ephemeral=True)
        await ctx.respond(view=ui.ok(f"Loaded `{name}`"), ephemeral=True)

    @module.command(aliases=["ul"], description="Unload a module.")
    @bridge.bridge_option("name", str, description="Module name", autocomplete=_loaded_modules)
    @commands.is_owner()
    async def unload(self, ctx: bridge.BridgeContext, name: str):
        if name == "dev":
            return await ctx.respond(
                view=ui.warn("Can't unload `dev` — use `/module reload dev`."),
                ephemeral=True,
            )
        try:
            self.bot.loader.unload(name)
        except Exception as err:
            return await ctx.respond(view=ui.err(f"`{name}` — `{err}`"), ephemeral=True)
        await ctx.respond(view=ui.ok(f"Unloaded `{name}`"), ephemeral=True)

    @module.command(aliases=["rl"], description="Reload a module (or 'all').")
    @bridge.bridge_option("name", str, description="Module name or 'all'", autocomplete=_all_modules)
    @commands.is_owner()
    async def reload(self, ctx: bridge.BridgeContext, name: str):
        if name.lower() == "all":
            ok, bad = self.bot.loader.reload_all()
            if bad:
                lines = "\n".join(f"✗ `{k}` — `{v}`" for k, v in bad.items())
                return await ctx.respond(
                    view=ui.card(f"Reloaded {len(ok)} · {len(bad)} failed", lines, color=ui.YELLOW),
                    ephemeral=True,
                )
            return await ctx.respond(view=ui.ok(f"Reloaded `{len(ok)}` module(s)"), ephemeral=True)

        try:
            self.bot.loader.reload(name)
        except Exception as err:
            return await ctx.respond(view=ui.err(f"`{name}` — `{err}`"), ephemeral=True)
        await ctx.respond(view=ui.ok(f"Reloaded `{name}`"), ephemeral=True)

    @module.command(description="Sync slash commands with Discord.")
    @commands.is_owner()
    async def sync(self, ctx: bridge.BridgeContext):
        await ctx.defer(ephemeral=True)
        check_guilds = [ctx.guild.id] if (ctx.guild and not self.bot.debug_guilds) else []
        await self.bot.sync_commands(check_guilds=check_guilds)
        scope = "global" if not self.bot.debug_guilds else f"{len(self.bot.debug_guilds)} guild(s)"
        await ctx.respond(view=ui.ok(f"Commands synced ({scope})"), ephemeral=True)

    @module.command(aliases=["em"], description="Refresh and list available bot custom emojis.")
    @commands.is_owner()
    async def emojis(self, ctx: bridge.BridgeContext):
        await emoji.sync(self.bot)
        apps, guilds = emoji.list_loaded()
        app_line = " ".join(f"{e} `{e.name}`" for e in apps[:20]) or "*none*"
        guild_line = f"`{len(guilds)}` guild emoji(s) cached"
        slots = " ".join(f"`{k}` {emoji.get(k)}" for k in ("ok", "warn", "err", "ban", "ticket", "tag"))
        await ctx.respond(
            view=ui.card(
                f"Bot Emojis ({len(apps)} app)",
                f"**Application Emojis**\n{app_line}\n\n**Active Slots**\n{slots}",
                footer=guild_line,
            ),
            ephemeral=True,
        )


def setup(bot):
    bot.add_cog(Dev(bot))
