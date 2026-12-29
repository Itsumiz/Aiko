import asyncio

import discord
from discord.ext import bridge, commands, tasks

from core import emoji, time as timeutil, ui
from modules.rolemenu._store import MAX_IMPORT_BYTES, get_rolemenu_store, import_panel_config
from modules.rolemenu._views import (
    LAYOUT_META,
    MODE_META,
    ImportPanelModal,
    RoleStudioView,
    _schedule_summary_md,
    build_panel_export_payload,
    build_panel_stats_view,
    refresh_flipped_scheduled_panels,
    sweep_expired_temp_roles,
)


class RoleStudio(commands.Cog):
    category = "Role Studio"

    def __init__(self, bot):
        self.bot = bot
        get_rolemenu_store(bot)
        self._schedule_states: dict[int, str] = {}
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            pass
        else:
            self._sweep_loop.start()

    def cog_unload(self):
        self._sweep_loop.cancel()

    @commands.Cog.listener()
    async def on_ready(self):
        if not self._sweep_loop.is_running():
            self._sweep_loop.start()

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member):
        before_ids = {r.id for r in before.roles}
        after_ids = {r.id for r in after.roles}
        removed_ids = before_ids - after_ids
        if not removed_ids or not after.guild:
            return
        try:
            store = get_rolemenu_store(self.bot)
            for rid in removed_ids:
                store.clear_temp_role(after.guild.id, after.id, rid)
        except Exception:
            pass

    @tasks.loop(seconds=60)
    async def _sweep_loop(self):
        if not self.bot.is_ready():
            return
        await self.sweep_once()

    async def sweep_once(self, *, now: int | None = None) -> tuple[int, int]:
        removed = await sweep_expired_temp_roles(self.bot, now=now)
        refreshed = await refresh_flipped_scheduled_panels(self.bot, self._schedule_states, now=now)
        return removed, refreshed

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

    @roles.command(name="list", description="List all live role panels in this server with stats.")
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
            meta_bits = [f"`{lay}`", f"`{mode}`", f"`{len(p.entries)}` roles"]
            if p.cooldown_seconds > 0:
                meta_bits.append(f"CD `{timeutil.format_duration(p.cooldown_seconds)}`")
            if p.exclusive_group:
                meta_bits.append(f"Group `{p.exclusive_group}`")
            if p.log_channel_id:
                meta_bits.append(f"Log <#{p.log_channel_id}>")
            if p.opens_at is not None or p.closes_at is not None:
                meta_bits.append(_schedule_summary_md(p))
            meta = " · ".join(meta_bits)
            stats_line = (
                f"-# `{p.clicks:,}` clicks · `+{p.grants:,}` grants · "
                f"`-{p.removals:,}` removals · `{p.denied:,}` denied"
            )
            if p.channel_id and p.message_id:
                url = f"https://discord.com/channels/{p.guild_id}/{p.channel_id}/{p.message_id}"
                items.append(
                    discord.ui.Section(
                        discord.ui.TextDisplay(f"**#{p.panel_id} {p.title}**\n{meta} · <#{p.channel_id}>\n{stats_line}"),
                        accessory=discord.ui.Button(label="Jump", style=discord.ButtonStyle.link, url=url),
                    )
                )
            else:
                items.append(discord.ui.TextDisplay(f"• **#{p.panel_id} {p.title}** — {meta}\n{stats_line}"))
        await ctx.respond(
            view=discord.ui.DesignerView(discord.ui.Container(*items, color=ui.ACCENT)),
            ephemeral=True,
        )

    @roles.command(name="stats", aliases=["analytics"], description="View click analytics and top granted roles for a panel.")
    @bridge.bridge_option(
        "panel_id",
        int,
        description="Panel ID to inspect (defaults to latest panel)",
        required=False,
        default=None,
    )
    @bridge.guild_only()
    @bridge.has_permissions(manage_roles=True)
    async def panel_stats(self, ctx: bridge.BridgeContext, panel_id: int | None = None):
        store = get_rolemenu_store(self.bot)
        if panel_id is not None:
            panel = store.get(panel_id)
            if not panel or panel.guild_id != ctx.guild.id:
                return await ctx.respond(view=ui.err(f"Panel `#{panel_id}` not found in this server."), ephemeral=True)
        else:
            panels = store.list_guild(ctx.guild.id, limit=1)
            if not panels:
                return await ctx.respond(view=ui.warn("No role panels in this server yet."), ephemeral=True)
            panel = panels[0]

        await ctx.respond(
            view=build_panel_stats_view(self.bot, panel, ctx.guild),
            ephemeral=True,
        )

    @roles.command(name="export", description="Export a role panel configuration as a versioned JSON file.")
    @bridge.bridge_option(
        "panel_id",
        int,
        description="Panel ID to export",
        required=True,
    )
    @bridge.guild_only()
    @bridge.has_permissions(manage_roles=True)
    async def export_panel(self, ctx: bridge.BridgeContext, panel_id: int):
        panel = get_rolemenu_store(self.bot).get(panel_id)
        if not panel or panel.guild_id != ctx.guild.id:
            return await ctx.respond(view=ui.err(f"Panel `#{panel_id}` not found in this server."), ephemeral=True)
        view, file = build_panel_export_payload(panel)
        await ctx.respond(view=view, file=file, ephemeral=True)

    @roles.command(name="import", description="Import a role panel from an exported JSON file or pasted JSON.")
    @bridge.bridge_option(
        "file",
        discord.Attachment,
        description="Exported role panel JSON file (leave empty on slash to paste/upload in a modal)",
        required=False,
        default=None,
    )
    @bridge.guild_only()
    @bridge.has_permissions(manage_roles=True)
    async def import_panel(
        self,
        ctx: bridge.BridgeContext,
        file: discord.Attachment | None = None,
    ):
        att = file
        if att is None and getattr(ctx, "message", None) and ctx.message.attachments:
            att = ctx.message.attachments[0]

        if att is None:
            interaction = getattr(ctx, "interaction", None)
            if interaction is not None:
                return await interaction.response.send_modal(
                    ImportPanelModal(self.bot, channel_id=ctx.channel.id)
                )
            return await ctx.respond(
                view=ui.warn("Attach a `.json` file or run `/roles import` / Studio → Live Panels → **Import**."),
                ephemeral=True,
            )

        if att.size > MAX_IMPORT_BYTES:
            return await ctx.respond(
                view=ui.err(f"Import file too large (max {MAX_IMPORT_BYTES // 1024} KB)."),
                ephemeral=True,
            )

        await ctx.defer(ephemeral=True)
        try:
            raw = await att.read()
            created = import_panel_config(
                get_rolemenu_store(self.bot),
                ctx.guild,
                raw,
                channel_id=ctx.channel.id,
            )
        except (ValueError, discord.HTTPException) as err:
            return await ctx.respond(view=ui.err(f"Import failed: {err}"), ephemeral=True)

        await ctx.respond(
            view=ui.card(
                f"{emoji.get('ok')} Role Panel Imported",
                f"Created new Panel **#{created.panel_id} {created.title}** "
                f"(`{LAYOUT_META[created.layout][0]}` · `{MODE_META[created.mode][0]}` · `{len(created.entries)}` roles).\n"
                "Open `/roles edit` to preview and publish it!",
                color=ui.GREEN,
            ),
            ephemeral=True,
        )


def setup(bot):
    bot.add_cog(RoleStudio(bot))
