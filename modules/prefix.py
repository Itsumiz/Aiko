import discord
from discord.ext import bridge, commands

from core import ui
from core.db import MAX_PREFIX_LEN


async def _guild_prefixes(ctx: discord.AutocompleteContext) -> list[str]:
    if not ctx.interaction.guild_id:
        return []
    q = (ctx.value or "").lower()
    return [p for p in ctx.bot.db.get_prefixes(ctx.interaction.guild_id) if q in p.lower()][:25]


class PrefixAddModal(discord.ui.DesignerModal):
    def __init__(self, bot, guild_id: int, message: discord.Message | None = None):
        super().__init__(title="Add Server Prefix")
        self.bot = bot
        self.guild_id = guild_id
        self.source_message = message
        self.prefix_input = discord.ui.InputText(
            placeholder="e.g. ? or a!",
            max_length=MAX_PREFIX_LEN,
        )
        self.add_item(
            discord.ui.Label(
                "Prefix",
                self.prefix_input,
                description=f"1–{MAX_PREFIX_LEN} characters",
            )
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        value = (self.prefix_input.value or "").strip()
        try:
            self.bot.db.add_prefix(self.guild_id, value)
        except ValueError as err:
            return await interaction.response.send_message(view=ui.err(str(err)), ephemeral=True)

        fresh = PrefixView(self.bot, guild_id=self.guild_id)
        if self.source_message:
            await interaction.response.edit_message(view=fresh)
        else:
            await interaction.response.send_message(view=fresh, ephemeral=True)


class PrefixView(ui.PersistentView):
    def build(self) -> None:
        guild_id = self.state.get("guild_id")
        prefixes = self.bot.db.get_prefixes(guild_id)
        formatted = "  ".join(f"`{p}`" for p in prefixes)

        add_btn = discord.ui.Button(
            label="Add",
            style=discord.ButtonStyle.primary,
            custom_id="aiko:prefix:add",
        )
        reset_btn = discord.ui.Button(
            label="Reset",
            style=discord.ButtonStyle.danger,
            custom_id="aiko:prefix:reset",
        )
        refresh_btn = discord.ui.Button(
            label="Refresh",
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:prefix:refresh",
        )
        add_btn.callback = self._on_add
        reset_btn.callback = self._on_reset
        refresh_btn.callback = self._on_refresh

        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(
                    f"### ✦ Prefixes\n"
                    f"{formatted}\n"
                    f"-# Mentioning the bot always works"
                ),
                discord.ui.ActionRow(add_btn, reset_btn, refresh_btn),
                color=ui.ACCENT,
            )
        )

    def _can_manage(self, interaction: discord.Interaction) -> bool:
        return bool(
            interaction.guild_id
            and isinstance(interaction.user, discord.Member)
            and interaction.user.guild_permissions.manage_guild
        )

    async def _on_add(self, interaction: discord.Interaction) -> None:
        if not self._can_manage(interaction):
            return await interaction.response.send_message(
                view=ui.err("Missing permissions: `manage_guild`."),
                ephemeral=True,
            )
        modal = PrefixAddModal(self.bot, interaction.guild_id, interaction.message)
        await interaction.response.send_modal(modal)

    async def _on_reset(self, interaction: discord.Interaction) -> None:
        if not self._can_manage(interaction):
            return await interaction.response.send_message(
                view=ui.err("Missing permissions: `manage_guild`."),
                ephemeral=True,
            )
        self.bot.db.reset_prefixes(interaction.guild_id)
        await self.renew(interaction, guild_id=interaction.guild_id)

    async def _on_refresh(self, interaction: discord.Interaction) -> None:
        await self.renew(interaction, guild_id=interaction.guild_id)


class Prefix(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @bridge.bridge_group(
        name="prefix",
        aliases=["px", "prefixes"],
        description="Manage server prefixes.",
        invoke_without_command=True,
    )
    @bridge.map_to("list", description="Show server prefixes.")
    @bridge.guild_only()
    async def prefix(self, ctx: bridge.BridgeContext):
        await ctx.respond(view=PrefixView(self.bot, guild_id=ctx.guild.id))

    @prefix.command(name="add", aliases=["+"], description="Add a prefix for this server.")
    @bridge.bridge_option("value", str, description="Prefix to add")
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def add(self, ctx: bridge.BridgeContext, value: str):
        try:
            self.bot.db.add_prefix(ctx.guild.id, value)
        except ValueError as err:
            return await ctx.respond(view=ui.err(str(err)), ephemeral=True)
        await ctx.respond(view=PrefixView(self.bot, guild_id=ctx.guild.id))

    @prefix.command(name="remove", aliases=["-", "rm", "del"], description="Remove a prefix from this server.")
    @bridge.bridge_option(
        "value",
        str,
        description="Prefix to remove",
        autocomplete=_guild_prefixes,
    )
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def remove(self, ctx: bridge.BridgeContext, value: str):
        try:
            self.bot.db.remove_prefix(ctx.guild.id, value)
        except ValueError as err:
            return await ctx.respond(view=ui.err(str(err)), ephemeral=True)
        await ctx.respond(view=PrefixView(self.bot, guild_id=ctx.guild.id))

    @prefix.command(name="reset", aliases=["clear"], description="Reset this server's prefixes to default.")
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def reset(self, ctx: bridge.BridgeContext):
        self.bot.db.reset_prefixes(ctx.guild.id)
        await ctx.respond(view=PrefixView(self.bot, guild_id=ctx.guild.id))


def setup(bot):
    bot.add_cog(Prefix(bot))
