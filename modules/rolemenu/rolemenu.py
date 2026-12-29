import discord
from discord.ext import bridge, commands

from core import emoji, ui
from modules.rolemenu._store import get_rolemenu_store
from modules.rolemenu._views import LAYOUT_META, MODE_META, RoleStudioView


class RoleStudio(commands.Cog):
    category = "Role Studio"

    def __init__(self, bot):
        self.bot = bot
        get_rolemenu_store(bot)

    async def _roles_main(
        self,
        ctx: bridge.BridgeContext,
        channel: discord.TextChannel | None = None,
    ):
        target = channel or ctx.channel
        await ctx.respond(
            view=RoleStudioView(
                self.bot,
                owner_id=ctx.author.id,
                guild_id=ctx.guild.id,
                channel_id=target.id,
                tab="build",
            ),
            ephemeral=True,
        )

    @bridge.bridge_group(
        name="roles",
        aliases=["rolemenu", "rolepanel", "pickroles", "rp"],
        description="Build, style, and live-edit self-role panels (CV2 Sections, Buttons, Dropdowns).",
        invoke_without_command=True,
        default_member_permissions=discord.Permissions(manage_roles=True),
    )
    @bridge.bridge_option(
        "channel",
        discord.TextChannel,
        description="Channel to publish into (defaults to current channel)",
        required=False,
        default=None,
    )
    @bridge.guild_only()
    @bridge.has_permissions(manage_roles=True)
    async def roles(
        self,
        ctx: bridge.BridgeContext,
        channel: discord.TextChannel | None = None,
    ):
        await self._roles_main(ctx, channel)

    @roles.command(name="studio", description="Open the interactive Live-Preview Role Studio.")
    @bridge.bridge_option(
        "channel",
        discord.TextChannel,
        description="Channel to publish into (defaults to current channel)",
        required=False,
        default=None,
    )
    @bridge.guild_only()
    @bridge.has_permissions(manage_roles=True)
    async def roles_studio(
        self,
        ctx: bridge.BridgeContext,
        channel: discord.TextChannel | None = None,
    ):
        await self._roles_main(ctx, channel)

    @roles.command(name="edit", aliases=["manage"], description="Pick any existing live role panel to edit in-place.")
    @bridge.guild_only()
    @bridge.has_permissions(manage_roles=True)
    async def edit_panel(self, ctx: bridge.BridgeContext):
        panels = get_rolemenu_store(self.bot).list_guild(ctx.guild.id, limit=25)
        if not panels:
            return await ctx.respond(
                view=ui.warn("No published role panels yet — run `/roles` to create one!"),
                ephemeral=True,
            )
        await ctx.respond(
            view=RoleStudioView(
                self.bot,
                owner_id=ctx.author.id,
                guild_id=ctx.guild.id,
                channel_id=panels[0].channel_id or ctx.channel.id,
                panel=panels[0],
                tab="manage",
            ),
            ephemeral=True,
        )

    @roles.command(name="packs", aliases=["presets", "starter"], description="Open one-click Starter Packs (Colors, Pronouns, Pings, Interests).")
    @bridge.guild_only()
    @bridge.has_permissions(manage_roles=True)
    async def packs(self, ctx: bridge.BridgeContext):
        await ctx.respond(
            view=RoleStudioView(
                self.bot,
                owner_id=ctx.author.id,
                guild_id=ctx.guild.id,
                channel_id=ctx.channel.id,
                tab="packs",
            ),
            ephemeral=True,
        )

    @roles.command(name="list", description="List all live role panels in this server.")
    @bridge.guild_only()
    @bridge.has_permissions(manage_roles=True)
    async def list_panels(self, ctx: bridge.BridgeContext):
        panels = get_rolemenu_store(self.bot).list_guild(ctx.guild.id, limit=25)
        if not panels:
            return await ctx.respond(
                view=ui.notice(f"{emoji.get('roles')} No role panels yet. Run `/roles` to open the studio."),
                ephemeral=True,
            )
        items: list[discord.ui.ViewItem] = [
            discord.ui.TextDisplay(f"### {emoji.get('roles')} Server Role Panels ({len(panels)})"),
            discord.ui.Separator(),
        ]
        for p in panels[:8]:
            lay = LAYOUT_META[p.layout][0]
            mode = MODE_META[p.mode][0]
            meta = f"`{lay}` · `{mode}` · `{len(p.entries)}` roles"
            if p.channel_id and p.message_id:
                url = f"https://discord.com/channels/{p.guild_id}/{p.channel_id}/{p.message_id}"
                items.append(
                    discord.ui.Section(
                        discord.ui.TextDisplay(f"**#{p.panel_id} {p.title}**\n{meta} · <#{p.channel_id}>"),
                        accessory=discord.ui.Button(label="Jump", style=discord.ButtonStyle.link, url=url),
                    )
                )
            else:
                items.append(discord.ui.TextDisplay(f"• **#{p.panel_id} {p.title}** — {meta}"))
        await ctx.respond(
            view=discord.ui.DesignerView(discord.ui.Container(*items, color=ui.ACCENT)),
            ephemeral=True,
        )


def setup(bot):
    bot.add_cog(RoleStudio(bot))
