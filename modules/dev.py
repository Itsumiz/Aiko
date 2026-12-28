import discord
from discord.ext import bridge, commands

from core import emoji, ui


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
    def build(self) -> None:
        active = set(self.bot.loader.loaded)
        discovered = self.bot.loader.discover()
        lines = [
            f"{emoji.get('on') if name in active else emoji.get('off')} `{name.replace('.', '/')}.py`"
            for name in discovered
        ]
        status = self.state.get("status")

        reload_btn = discord.ui.Button(
            label="Reload All",
            emoji=emoji.obj("refresh"),
            style=discord.ButtonStyle.primary,
            custom_id="aiko:dev:reload_all",
        )
        sync_btn = discord.ui.Button(
            label="Sync",
            emoji=emoji.obj("sync"),
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:dev:sync",
        )
        refresh_btn = discord.ui.Button(
            label="Refresh",
            emoji=emoji.obj("refresh"),
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:dev:refresh",
        )
        reload_btn.callback = self._on_reload_all
        sync_btn.callback = self._on_sync
        refresh_btn.callback = self._on_refresh

        body = "\n".join(lines) or "*none found*"
        footer = f"\n-# {status}" if status else ""

        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(
                    f"### {emoji.get('dev')} Modules ({len(active)}/{len(discovered)})\n{body}{footer}"
                ),
                discord.ui.ActionRow(reload_btn, sync_btn, refresh_btn),
                color=ui.ACCENT,
            )
        )

    async def _check_owner(self, interaction: discord.Interaction) -> bool:
        if await self.bot.is_owner(interaction.user):
            return True
        await interaction.response.send_message(view=ui.err("Owner only."), ephemeral=True)
        return False

    async def _on_reload_all(self, interaction: discord.Interaction) -> None:
        if not await self._check_owner(interaction):
            return
        ok, bad = self.bot.loader.reload_all()
        note = f"reloaded {len(ok)}" + (f" · {len(bad)} failed" if bad else "")
        await self.renew(interaction, status=note)

    async def _on_sync(self, interaction: discord.Interaction) -> None:
        if not await self._check_owner(interaction):
            return
        await interaction.response.defer()
        await self.bot.sync_commands()
        await self.renew(interaction, status="commands synced")

    async def _on_refresh(self, interaction: discord.Interaction) -> None:
        if not await self._check_owner(interaction):
            return
        await self.renew(interaction, status=None)


class Dev(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @bridge.bridge_group(
        name="module",
        aliases=["mod", "cog"],
        description="Hot-reload and manage bot modules.",
        invoke_without_command=True,
        default_member_permissions=discord.Permissions(administrator=True),
    )
    @bridge.map_to("list", description="List all modules.")
    @commands.is_owner()
    async def module(self, ctx: bridge.BridgeContext):
        await ctx.respond(view=ModulesView(self.bot), ephemeral=True)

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
        await self.bot.sync_commands()
        await ctx.respond(view=ui.ok("Commands synced"), ephemeral=True)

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
