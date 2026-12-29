import discord
from discord.ext import bridge, commands

from core import ui
from modules.tempvc._store import TempVCRecord, get_tempvc_store
from modules.tempvc._views import (
    TempVCControlView,
    TempVCSetupView,
    block_member,
    permit_member,
    transfer_owner,
)


class TempVC(commands.Cog):
    category = "TempVC"

    def __init__(self, bot):
        self.bot = bot
        get_tempvc_store(bot)

    def _active_vc(self, ctx: bridge.BridgeContext) -> tuple[discord.VoiceChannel, TempVCRecord] | None:
        vc = ctx.channel if isinstance(ctx.channel, discord.VoiceChannel) else None
        if vc is None and ctx.author.voice and isinstance(ctx.author.voice.channel, discord.VoiceChannel):
            vc = ctx.author.voice.channel
        if vc is None:
            return None
        rec = get_tempvc_store(self.bot).get_channel(vc.id)
        return (vc, rec) if rec else None

    async def _require_owner_vc(
        self, ctx: bridge.BridgeContext
    ) -> tuple[discord.VoiceChannel, TempVCRecord] | None:
        res = self._active_vc(ctx)
        if not res:
            await ctx.respond(
                view=ui.err("Join or run this inside an active Temp VC."),
                ephemeral=True,
            )
            return None
        vc, rec = res
        if ctx.author.id != rec.owner_id and not ctx.author.guild_permissions.manage_channels:
            await ctx.respond(
                view=ui.err("Only the VC owner (or staff) can manage this channel."),
                ephemeral=True,
            )
            return None
        return vc, rec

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

                name = (
                    cfg.name_template.replace("{user}", member.display_name)[:64]
                    or f"{member.display_name}'s VC"
                )
                overwrites = {
                    member: discord.PermissionOverwrite(
                        view_channel=True, connect=True, speak=True, manage_channels=True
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

    async def _tempvc_main(self, ctx: bridge.BridgeContext):
        if not ctx.author.guild_permissions.manage_guild:
            return await ctx.respond(
                view=ui.err("Missing permissions: `manage_guild`."),
                ephemeral=True,
            )
        await ctx.respond(view=TempVCSetupView(self.bot, guild_id=ctx.guild.id), ephemeral=True)

    @bridge.bridge_group(
        name="tempvc",
        aliases=["jtc", "vc"],
        description="Join-to-Create temporary voice channels and live VC controls.",
        invoke_without_command=True,
    )
    @bridge.guild_only()
    async def tempvc(self, ctx: bridge.BridgeContext):
        await self._tempvc_main(ctx)

    tempvc.callback.__help_perm__ = "Manage Server"

    @tempvc.command(name="setup", description="Interactive Temp VC setup panel.")
    @bridge.guild_only()
    async def tempvc_setup(self, ctx: bridge.BridgeContext):
        await self._tempvc_main(ctx)

    @tempvc.command(name="panel", description="Re-post the control panel in your current Temp VC.")
    @bridge.guild_only()
    async def panel(self, ctx: bridge.BridgeContext):
        res = self._active_vc(ctx)
        if not res:
            return await ctx.respond(
                view=ui.err("Join or run this inside an active Temp VC."),
                ephemeral=True,
            )
        vc, _ = res
        await ctx.defer(ephemeral=True)
        view = TempVCControlView(self.bot, channel_id=vc.id, guild_id=ctx.guild.id)
        msg = await vc.send(view=view)
        view.track(msg)
        await ctx.respond(view=ui.ok(f"Posted controls in {vc.mention}."), ephemeral=True)

    @tempvc.command(name="rename", aliases=["name"], description="Rename your Temp VC.")
    @bridge.bridge_option("name", str, description="New voice channel name")
    @bridge.guild_only()
    async def rename(self, ctx: bridge.BridgeContext, *, name: str):
        res = await self._require_owner_vc(ctx)
        if not res:
            return
        vc, _ = res
        clean = name.strip()[:64]
        if not clean:
            return await ctx.respond(view=ui.err("Name cannot be empty."), ephemeral=True)
        await vc.edit(name=clean)
        await ctx.respond(view=ui.ok(f"Renamed VC to **{clean}**."), ephemeral=True)

    @tempvc.command(name="limit", description="Set user limit for your Temp VC (0 = unlimited).")
    @bridge.bridge_option("count", int, description="User limit (0–99)")
    @bridge.guild_only()
    async def limit(self, ctx: bridge.BridgeContext, count: int):
        res = await self._require_owner_vc(ctx)
        if not res:
            return
        if not 0 <= count <= 99:
            return await ctx.respond(view=ui.err("Limit must be between `0` and `99`."), ephemeral=True)
        vc, _ = res
        await vc.edit(user_limit=count)
        label = f"`{count}`" if count else "`unlimited`"
        await ctx.respond(view=ui.ok(f"Set user limit to {label}."), ephemeral=True)

    @tempvc.command(name="lock", description="Lock your Temp VC so only trusted users can join.")
    @bridge.guild_only()
    async def lock(self, ctx: bridge.BridgeContext):
        res = await self._require_owner_vc(ctx)
        if not res:
            return
        vc, _ = res
        ow = vc.overwrites_for(vc.guild.default_role)
        ow.connect = False
        await vc.set_permissions(vc.guild.default_role, overwrite=ow)
        await ctx.respond(view=ui.ok(f"Locked **{vc.name}**."), ephemeral=True)

    @tempvc.command(name="unlock", description="Unlock your Temp VC.")
    @bridge.guild_only()
    async def unlock(self, ctx: bridge.BridgeContext):
        res = await self._require_owner_vc(ctx)
        if not res:
            return
        vc, _ = res
        ow = vc.overwrites_for(vc.guild.default_role)
        ow.connect = None
        await vc.set_permissions(vc.guild.default_role, overwrite=ow)
        await ctx.respond(view=ui.ok(f"Unlocked **{vc.name}**."), ephemeral=True)

    @tempvc.command(name="hide", description="Hide your Temp VC from @everyone.")
    @bridge.guild_only()
    async def hide(self, ctx: bridge.BridgeContext):
        res = await self._require_owner_vc(ctx)
        if not res:
            return
        vc, _ = res
        ow = vc.overwrites_for(vc.guild.default_role)
        ow.view_channel = False
        await vc.set_permissions(vc.guild.default_role, overwrite=ow)
        await ctx.respond(view=ui.ok(f"Hidden **{vc.name}**."), ephemeral=True)

    @tempvc.command(name="show", aliases=["unhide"], description="Make your Temp VC visible again.")
    @bridge.guild_only()
    async def show(self, ctx: bridge.BridgeContext):
        res = await self._require_owner_vc(ctx)
        if not res:
            return
        vc, _ = res
        ow = vc.overwrites_for(vc.guild.default_role)
        ow.view_channel = None
        await vc.set_permissions(vc.guild.default_role, overwrite=ow)
        await ctx.respond(view=ui.ok(f"**{vc.name}** is now visible."), ephemeral=True)

    @tempvc.command(
        name="permit",
        aliases=["add", "trust", "invite"],
        description="Add or remove a trusted member who can join/see your locked or hidden VC.",
    )
    @bridge.bridge_option("member", discord.Member, description="Member to permit or unpermit")
    @bridge.guild_only()
    async def permit(self, ctx: bridge.BridgeContext, member: discord.Member):
        res = await self._require_owner_vc(ctx)
        if not res:
            return
        vc, rec = res
        if member.id == rec.owner_id:
            return await ctx.respond(view=ui.warn("You already own this VC."), ephemeral=True)
        added = await permit_member(self.bot, vc, rec, member)
        msg = f"Permitted {member.mention} in **{vc.name}**." if added else f"Removed trust for {member.mention}."
        await ctx.respond(view=ui.ok(msg) if added else ui.warn(msg), ephemeral=True)

    @tempvc.command(
        name="block",
        aliases=["kick", "reject", "ban"],
        description="Kick and block (or unblock) a member from your Temp VC.",
    )
    @bridge.bridge_option("member", discord.Member, description="Member to kick & block / unblock")
    @bridge.guild_only()
    async def block(self, ctx: bridge.BridgeContext, member: discord.Member):
        res = await self._require_owner_vc(ctx)
        if not res:
            return
        vc, rec = res
        if member.id in (rec.owner_id, self.bot.user.id):
            return await ctx.respond(view=ui.warn("You can't block that member."), ephemeral=True)
        now_blocked = await block_member(self.bot, vc, rec, member)
        msg = (
            f"Blocked & disconnected {member.mention}."
            if now_blocked
            else f"Unblocked {member.mention}."
        )
        await ctx.respond(view=ui.warn(msg) if now_blocked else ui.ok(msg), ephemeral=True)

    @tempvc.command(
        name="transfer",
        aliases=["owner"],
        description="Transfer Temp VC ownership to another member.",
    )
    @bridge.bridge_option("member", discord.Member, description="New VC owner")
    @bridge.guild_only()
    async def transfer(self, ctx: bridge.BridgeContext, member: discord.Member):
        res = await self._require_owner_vc(ctx)
        if not res:
            return
        vc, rec = res
        if member.bot:
            return await ctx.respond(view=ui.err("You can't transfer ownership to a bot."), ephemeral=True)
        await transfer_owner(self.bot, vc, rec.owner_id, member)
        await ctx.respond(view=ui.ok(f"Transferred **{vc.name}** to {member.mention}."), ephemeral=True)

    @tempvc.command(name="claim", description="Claim ownership if the current owner left the VC.")
    @bridge.guild_only()
    async def claim(self, ctx: bridge.BridgeContext):
        res = self._active_vc(ctx)
        if not res:
            return await ctx.respond(view=ui.err("Join an active Temp VC first."), ephemeral=True)
        vc, rec = res
        if ctx.author not in vc.members:
            return await ctx.respond(view=ui.err("Join this voice channel first to claim it."), ephemeral=True)
        if any(m.id == rec.owner_id for m in vc.members) and rec.owner_id != ctx.author.id:
            return await ctx.respond(view=ui.warn(f"<@{rec.owner_id}> is still in this voice channel."), ephemeral=True)
        await transfer_owner(self.bot, vc, rec.owner_id, ctx.author)
        await ctx.respond(view=ui.ok(f"You now own **{vc.name}**."), ephemeral=True)


def setup(bot):
    bot.add_cog(TempVC(bot))
