import discord
from discord.ext import bridge, commands

from core import ui
from modules.applications._store import get_app_store
from modules.applications._views import AppApplyPanelView, AppStudioView, ApplySubmitModal


class Applications(commands.Cog):
    category = "Applications"

    def __init__(self, bot):
        self.bot = bot
        get_app_store(bot)

    @bridge.bridge_command(aliases=["app"], description="Fill out an open server application.")
    @bridge.bridge_option("form", str, description="Form name (leave blank to pick from panel)", required=False, default=None)
    @bridge.guild_only()
    async def apply(self, ctx: bridge.BridgeContext, *, form: str | None = None):
        store = get_app_store(self.bot)
        open_forms = store.list_forms(ctx.guild.id, only_enabled=True)
        if not open_forms:
            return await ctx.respond(
                view=ui.warn("No applications are currently open in this server."),
                ephemeral=True,
            )

        if form and not ctx.is_prefix:
            target = store.get_form_by_name(ctx.guild.id, form)
            if not target or not target.enabled:
                return await ctx.respond(view=ui.err(f"Open form `{form}` not found."), ephemeral=True)
            return await ctx.interaction.response.send_modal(ApplySubmitModal(self.bot, form=target))

        if len(open_forms) == 1 and not ctx.is_prefix:
            return await ctx.interaction.response.send_modal(ApplySubmitModal(self.bot, form=open_forms[0]))

        await ctx.respond(view=AppApplyPanelView(self.bot, guild_id=ctx.guild.id), ephemeral=True)

    async def _open_studio(
        self,
        ctx: bridge.BridgeContext,
        channel: discord.TextChannel | None = None,
    ):
        store = get_app_store(self.bot)
        if channel is not None:
            store.update_panel_config(ctx.guild.id, panel_channel_id=channel.id)
        cfg = store.get_panel_config(ctx.guild.id)
        await ctx.respond(
            view=AppStudioView(
                self.bot,
                owner_id=ctx.author.id,
                guild_id=ctx.guild.id,
                channel_id=cfg.panel_channel_id or ctx.channel.id,
            ),
            ephemeral=True,
        )

    @bridge.bridge_group(
        name="applications",
        aliases=["apps", "forms"],
        description="Manage custom application forms, roles, channels, and live panels.",
        invoke_without_command=True,
        default_member_permissions=discord.Permissions(manage_guild=True),
    )
    @bridge.bridge_option(
        "channel",
        discord.TextChannel,
        description="Optional destination channel for the public panel",
        required=False,
        default=None,
    )
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def applications(
        self,
        ctx: bridge.BridgeContext,
        channel: discord.TextChannel | None = None,
    ):
        await self._open_studio(ctx, channel)

    @applications.command(name="setup", description="Interactive Applications Studio (live preview + destination channel + role editing).")
    @bridge.bridge_option(
        "channel",
        discord.TextChannel,
        description="Optional destination channel for the public panel",
        required=False,
        default=None,
    )
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def setup_studio(
        self,
        ctx: bridge.BridgeContext,
        channel: discord.TextChannel | None = None,
    ):
        await self._open_studio(ctx, channel)

    @applications.command(name="panel", description="Post or update the persistent application panel in a destination channel.")
    @bridge.bridge_option("channel", discord.TextChannel, description="Destination channel to post in", required=False, default=None)
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def panel(self, ctx: bridge.BridgeContext, channel: discord.TextChannel | None = None):
        store = get_app_store(self.bot)
        cfg = store.get_panel_config(ctx.guild.id)
        target = channel or (ctx.guild.get_channel(cfg.panel_channel_id) if cfg.panel_channel_id else None) or ctx.channel
        view = AppApplyPanelView(self.bot, guild_id=ctx.guild.id)
        msg = await target.send(view=view)
        store.update_panel_config(ctx.guild.id, panel_channel_id=target.id, panel_message_id=msg.id)
        view.track(msg)
        jump = discord.ui.Button(label="Jump to Panel", style=discord.ButtonStyle.link, url=msg.jump_url)
        await ctx.respond(
            view=ui.card("Application Panel Posted", f"Published in {target.mention}.", color=ui.GREEN, actions=[jump]),
            ephemeral=True,
        )

    @applications.command(name="list", description="View recent application submissions.")
    @bridge.bridge_option("status", str, description="Filter: pending, interview, accepted, denied", required=False, default=None)
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def list_subs(self, ctx: bridge.BridgeContext, status: str | None = None):
        subs = get_app_store(self.bot).list_submissions(ctx.guild.id, status=status)
        if not subs:
            return await ctx.respond(view=ui.notice("No application submissions found."), ephemeral=True)

        items: list[discord.ui.ViewItem] = [
            discord.ui.TextDisplay(f"## Recent Applications ({len(subs)})"),
            discord.ui.Separator(divider=True, spacing=discord.SeparatorSpacingSize.large),
        ]
        for s in subs[:6]:
            if s.channel_id and s.message_id:
                url = f"https://discord.com/channels/{s.guild_id}/{s.channel_id}/{s.message_id}"
                items.append(
                    discord.ui.Section(
                        discord.ui.TextDisplay(
                            f"> **#{s.sub_id} {s.form_name}** · `{s.status}`\n"
                            f"> - <@{s.user_id}> · <t:{s.created_at}:R>"
                        ),
                        accessory=discord.ui.Button(label="Review", style=discord.ButtonStyle.link, url=url),
                    )
                )
            else:
                items.append(
                    discord.ui.TextDisplay(
                        f"> **#{s.sub_id} {s.form_name}** (`{s.status}`)\n> - <@{s.user_id}> · <t:{s.created_at}:R>"
                    )
                )
        await ctx.respond(view=discord.ui.DesignerView(discord.ui.Container(*items, color=None)), ephemeral=True)


def setup(bot):
    bot.add_cog(Applications(bot))
