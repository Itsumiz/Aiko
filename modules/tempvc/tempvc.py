import discord
from discord.ext import bridge, commands

from core import ui
from modules.tempvc._store import get_tempvc_store
from modules.tempvc._views import TempVCControlView, TempVCSetupView


class TempVC(commands.Cog):
    category = "TempVC"

    def __init__(self, bot):
        self.bot = bot
        get_tempvc_store(bot)

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel):
        get_tempvc_store(self.bot).delete_channel(channel.id)

    @commands.Cog.listener()
    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ):
        store = get_tempvc_store(self.bot)

        # 1. Auto-delete empty temp VC when someone leaves
        if before.channel and before.channel != after.channel:
            rec = store.get_channel(before.channel.id)
            if rec and len(before.channel.members) == 0:
                store.delete_channel(before.channel.id)
                self.bot.db.untrack_channel(before.channel.id)
                try:
                    await before.channel.delete(reason="Temp VC empty")
                except discord.HTTPException:
                    pass

        # 2. Spawn temp VC when joining configured lobby
        if after.channel and after.channel != before.channel and not member.bot:
            cfg = store.get_config(member.guild.id)
            if cfg.lobby_channel_id and after.channel.id == cfg.lobby_channel_id:
                category = (
                    member.guild.get_channel(cfg.category_id)
                    if cfg.category_id
                    else after.channel.category
                )
                if not isinstance(category, discord.CategoryChannel):
                    category = after.channel.category

                name = cfg.name_template.replace("{user}", member.display_name)[:64] or f"{member.display_name}'s VC"
                overwrites = {
                    member: discord.PermissionOverwrite(
                        view_channel=True, connect=True, manage_channels=True
                    ),
                    member.guild.me: discord.PermissionOverwrite(
                        view_channel=True,
                        connect=True,
                        manage_channels=True,
                        move_members=True,
                        send_messages=True,
                    ),
                }
                try:
                    vc = await member.guild.create_voice_channel(
                        name=name,
                        category=category,
                        user_limit=cfg.default_limit,
                        overwrites=overwrites,
                        reason=f"Temp VC for {member}",
                    )
                except discord.HTTPException:
                    return

                store.register_channel(vc.id, member.guild.id, member.id)
                try:
                    await member.move_to(vc, reason="Moved to new Temp VC")
                except discord.HTTPException:
                    store.delete_channel(vc.id)
                    try:
                        await vc.delete(reason="Member left before move")
                    except discord.HTTPException:
                        pass
                    return

                try:
                    view = TempVCControlView(self.bot, channel_id=vc.id, guild_id=member.guild.id)
                    msg = await vc.send(view=view)
                    view.track(msg)
                except discord.HTTPException:
                    pass

    @bridge.bridge_group(
        name="tempvc",
        aliases=["jtc", "vc"],
        description="Join-to-Create temporary voice channels.",
        invoke_without_command=True,
    )
    @bridge.map_to("setup", description="Interactive Temp VC setup panel.")
    @bridge.guild_only()
    async def tempvc(self, ctx: bridge.BridgeContext):
        if not ctx.author.guild_permissions.manage_guild:
            return await ctx.respond(
                view=ui.err("Missing permissions: `manage_guild`."),
                ephemeral=True,
            )
        await ctx.respond(view=TempVCSetupView(self.bot, guild_id=ctx.guild.id), ephemeral=True)

    tempvc.callback.__help_perm__ = "Manage Server"

    @tempvc.command(name="panel", description="Re-post the control panel in your current Temp VC.")
    @bridge.guild_only()
    async def panel(self, ctx: bridge.BridgeContext):
        vc = ctx.channel if isinstance(ctx.channel, discord.VoiceChannel) else None
        if vc is None and ctx.author.voice and isinstance(ctx.author.voice.channel, discord.VoiceChannel):
            vc = ctx.author.voice.channel
        if not vc or not get_tempvc_store(self.bot).get_channel(vc.id):
            return await ctx.respond(
                view=ui.err("Join or run this inside an active Temp VC."),
                ephemeral=True,
            )
        view = TempVCControlView(self.bot, channel_id=vc.id, guild_id=ctx.guild.id)
        msg = await vc.send(view=view)
        view.track(msg)
        await ctx.respond(view=ui.ok(f"Posted controls in {vc.mention}."), ephemeral=True)


def setup(bot):
    bot.add_cog(TempVC(bot))
