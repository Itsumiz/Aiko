import discord
from discord.ext import bridge, commands

from core import ui
from modules.starboard._store import get_starboard_store
from modules.starboard._views import StarboardSetupView, build_starboard_card


def _emoji_matches(partial: discord.PartialEmoji, configured: str) -> bool:
    if str(partial) == configured:
        return True
    if partial.id and str(partial.id) in configured:
        return True
    return partial.name == configured


class Starboard(commands.Cog):
    category = "Starboard"

    def __init__(self, bot):
        self.bot = bot
        get_starboard_store(bot)

    async def _sync_message(self, guild_id: int, channel_id: int, message_id: int) -> None:
        store = get_starboard_store(self.bot)
        cfg = store.get_config(guild_id)
        if not cfg.channel_id or channel_id == cfg.channel_id:
            return

        guild = self.bot.get_guild(guild_id)
        if not guild:
            return
        star_ch = guild.get_channel(cfg.channel_id)
        src_ch = guild.get_channel(channel_id)
        if not isinstance(star_ch, discord.TextChannel) or not isinstance(src_ch, discord.TextChannel):
            return
        if src_ch.is_nsfw() and not star_ch.is_nsfw():
            return

        try:
            msg = await src_ch.fetch_message(message_id)
        except discord.HTTPException:
            return
        if msg.author.bot:
            return

        count = 0
        for react in msg.reactions:
            pe = (
                react.emoji
                if isinstance(react.emoji, discord.PartialEmoji)
                else discord.PartialEmoji(
                    name=getattr(react.emoji, "name", str(react.emoji)),
                    id=getattr(react.emoji, "id", None),
                    animated=getattr(react.emoji, "animated", False),
                )
            )
            if _emoji_matches(pe, cfg.emoji):
                if cfg.self_star:
                    count = react.count
                else:
                    users = [u async for u in react.users(limit=100) if not u.bot and u.id != msg.author.id]
                    count = len(users)
                break

        existing = store.get_post(message_id)
        if count < cfg.threshold:
            if existing:
                try:
                    old = await star_ch.fetch_message(existing[0])
                    await old.delete()
                except discord.HTTPException:
                    pass
                store.delete_post(message_id)
            return

        view = build_starboard_card(msg, star_emoji=cfg.emoji, count=count)
        if existing:
            try:
                star_msg = await star_ch.fetch_message(existing[0])
                await star_msg.edit(view=view)
                store.upsert_post(message_id, guild_id, star_msg.id, count)
                return
            except discord.NotFound:
                pass
            except discord.HTTPException:
                return

        try:
            sent = await star_ch.send(view=view)
            store.upsert_post(message_id, guild_id, sent.id, count)
        except discord.HTTPException:
            pass

    @commands.Cog.listener()
    async def on_raw_reaction_add(self, payload: discord.RawReactionActionEvent):
        if not payload.guild_id or (payload.member and payload.member.bot):
            return
        cfg = get_starboard_store(self.bot).get_config(payload.guild_id)
        if cfg.channel_id and _emoji_matches(payload.emoji, cfg.emoji):
            await self._sync_message(payload.guild_id, payload.channel_id, payload.message_id)

    @commands.Cog.listener()
    async def on_raw_reaction_remove(self, payload: discord.RawReactionActionEvent):
        if not payload.guild_id:
            return
        cfg = get_starboard_store(self.bot).get_config(payload.guild_id)
        if cfg.channel_id and _emoji_matches(payload.emoji, cfg.emoji):
            await self._sync_message(payload.guild_id, payload.channel_id, payload.message_id)

    @commands.Cog.listener()
    async def on_raw_reaction_clear(self, payload: discord.RawReactionClearEvent):
        if payload.guild_id:
            await self._sync_message(payload.guild_id, payload.channel_id, payload.message_id)

    @commands.Cog.listener()
    async def on_raw_message_delete(self, payload: discord.RawMessageDeleteEvent):
        get_starboard_store(self.bot).delete_post(payload.message_id)

    async def _starboard_main(self, ctx: bridge.BridgeContext, channel: discord.TextChannel | None = None):
        if channel is not None:
            get_starboard_store(self.bot).update_config(ctx.guild.id, channel_id=channel.id)
            return await ctx.respond(view=ui.ok(f"Starboard channel set to {channel.mention}."))
        await ctx.respond(view=StarboardSetupView(self.bot, guild_id=ctx.guild.id), ephemeral=True)

    @bridge.bridge_group(
        name="starboard",
        aliases=["sb"],
        description="Configure server starboard highlights.",
        invoke_without_command=True,
        default_member_permissions=discord.Permissions(manage_guild=True),
    )
    @bridge.bridge_option("channel", discord.TextChannel, description="Quickly set starboard channel", required=False, default=None)
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def starboard(self, ctx: bridge.BridgeContext, channel: discord.TextChannel | None = None):
        await self._starboard_main(ctx, channel)

    @starboard.command(name="setup", description="Interactive starboard setup panel.")
    @bridge.bridge_option("channel", discord.TextChannel, description="Quickly set starboard channel", required=False, default=None)
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def starboard_setup(self, ctx: bridge.BridgeContext, channel: discord.TextChannel | None = None):
        await self._starboard_main(ctx, channel)

    @starboard.command(name="threshold", description="Set how many reactions are needed.")
    @bridge.bridge_option("count", int, description="Reaction threshold (1–25)")
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def threshold(self, ctx: bridge.BridgeContext, count: int):
        if not 1 <= count <= 25:
            return await ctx.respond(view=ui.err("Threshold must be between `1` and `25`."), ephemeral=True)
        get_starboard_store(self.bot).update_config(ctx.guild.id, threshold=count)
        await ctx.respond(view=ui.ok(f"Starboard threshold set to `{count}`."))

    @starboard.command(name="disable", description="Disable starboard.")
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def disable(self, ctx: bridge.BridgeContext):
        get_starboard_store(self.bot).update_config(ctx.guild.id, channel_id=None)
        await ctx.respond(view=ui.warn("Starboard disabled."))


def setup(bot):
    bot.add_cog(Starboard(bot))
