import asyncio

import discord
from discord.ext import bridge, commands

from core import emoji, ui
from modules.sticky._store import get_sticky_store
from modules.sticky._views import StickyEditModal, build_sticky_view

STICKY_COOLDOWN_SEC = 3.5


class Sticky(commands.Cog):
    category = "Sticky"

    def __init__(self, bot):
        self.bot = bot
        get_sticky_store(bot)
        self._pending: dict[int, asyncio.Task] = {}
        self._locks: dict[int, asyncio.Lock] = {}

    def cog_unload(self):
        for task in self._pending.values():
            task.cancel()
        self._pending.clear()

    def _lock_for(self, channel_id: int) -> asyncio.Lock:
        lock = self._locks.get(channel_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[channel_id] = lock
        return lock

    async def _repost(self, channel: discord.TextChannel) -> None:
        await asyncio.sleep(STICKY_COOLDOWN_SEC)
        self._pending.pop(channel.id, None)
        async with self._lock_for(channel.id):
            store = get_sticky_store(self.bot)
            rec = store.get(channel.id)
            if not rec or not rec.enabled:
                return

            if rec.last_message_id:
                try:
                    old = await channel.fetch_message(rec.last_message_id)
                    await old.delete()
                except discord.HTTPException:
                    pass

            try:
                sent = await channel.send(view=build_sticky_view(rec))
                store.set_last_message(channel.id, sent.id)
            except discord.HTTPException:
                pass

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel):
        task = self._pending.pop(channel.id, None)
        if task:
            task.cancel()
        self._locks.pop(channel.id, None)
        get_sticky_store(self.bot).delete(channel.id)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if not message.guild or not isinstance(message.channel, discord.TextChannel):
            return
        if self.bot.user and message.author.id == self.bot.user.id:
            return

        rec = get_sticky_store(self.bot).get(message.channel.id)
        if not rec or not rec.enabled:
            return

        # Debounce rapid messages so busy channels only re-stick once per burst
        existing = self._pending.get(message.channel.id)
        if existing and not existing.done():
            return
        self._pending[message.channel.id] = asyncio.create_task(self._repost(message.channel))

    async def _sticky_main(self, ctx: bridge.BridgeContext):
        items = get_sticky_store(self.bot).list_guild(ctx.guild.id)
        if not items:
            return await ctx.respond(
                view=ui.notice(f"{emoji.get('sticky')} No sticky messages configured. Use `/sticky set`."),
                ephemeral=True,
            )
        lines = [
            f"{emoji.get('on') if s.enabled else emoji.get('off')} <#{s.channel_id}> — **{s.title}**"
            for s in items[:15]
        ]
        await ctx.respond(
            view=ui.card(f"{emoji.get('sticky')} Sticky Messages ({len(items)})", "\n".join(lines)),
            ephemeral=True,
        )

    @bridge.bridge_group(
        name="sticky",
        aliases=["stick"],
        description="Keep a Components V2 notice pinned at the bottom of a channel.",
        invoke_without_command=True,
        default_member_permissions=discord.Permissions(manage_messages=True),
    )
    @bridge.guild_only()
    @bridge.has_permissions(manage_messages=True)
    async def sticky(self, ctx: bridge.BridgeContext):
        await self._sticky_main(ctx)

    @sticky.command(name="list", description="List sticky messages in this server.")
    @bridge.guild_only()
    @bridge.has_permissions(manage_messages=True)
    async def sticky_list(self, ctx: bridge.BridgeContext):
        await self._sticky_main(ctx)

    @sticky.command(name="set", aliases=["edit", "add"], description="Set or edit this channel's sticky message.")
    @bridge.bridge_option("content", str, description="Sticky content (omit in slash for modal)", required=False, default=None)
    @bridge.bridge_option("title", str, description="Sticky title (optional)", required=False, default="Notice")
    @bridge.guild_only()
    @bridge.has_permissions(manage_messages=True)
    async def set_cmd(
        self,
        ctx: bridge.BridgeContext,
        *,
        content: str | None = None,
        title: str = "Notice",
    ):
        if not isinstance(ctx.channel, discord.TextChannel):
            return await ctx.respond(view=ui.err("Run this in a text channel."), ephemeral=True)

        if not content and isinstance(ctx, bridge.BridgeApplicationContext):
            return await ctx.interaction.response.send_modal(
                StickyEditModal(self.bot, ctx.channel, initial_title=title)
            )
        if not content:
            return await ctx.respond(view=ui.err("Provide sticky message content."), ephemeral=True)

        store = get_sticky_store(self.bot)
        old = store.get(ctx.channel.id)
        try:
            rec = store.set_sticky(
                channel_id=ctx.channel.id,
                guild_id=ctx.guild.id,
                title=title,
                content=content,
            )
        except ValueError as err:
            return await ctx.respond(view=ui.err(str(err)), ephemeral=True)

        if old and old.last_message_id:
            try:
                old_msg = await ctx.channel.fetch_message(old.last_message_id)
                await old_msg.delete()
            except discord.HTTPException:
                pass

        sent = await ctx.channel.send(view=build_sticky_view(rec))
        store.set_last_message(ctx.channel.id, sent.id)
        await ctx.respond(view=ui.ok(f"Sticky message active in {ctx.channel.mention}."), ephemeral=True)

    @sticky.command(name="toggle", description="Pause or resume this channel's sticky message.")
    @bridge.guild_only()
    @bridge.has_permissions(manage_messages=True)
    async def toggle(self, ctx: bridge.BridgeContext):
        rec = get_sticky_store(self.bot).toggle(ctx.channel.id)
        if not rec:
            return await ctx.respond(view=ui.warn("No sticky message in this channel."), ephemeral=True)
        state = "resumed" if rec.enabled else "paused"
        await ctx.respond(view=ui.ok(f"Sticky message **{state}**."), ephemeral=True)

    @sticky.command(name="remove", aliases=["rm", "del", "clear"], description="Remove this channel's sticky message.")
    @bridge.guild_only()
    @bridge.has_permissions(manage_messages=True)
    async def remove(self, ctx: bridge.BridgeContext):
        store = get_sticky_store(self.bot)
        old = store.get(ctx.channel.id)
        if not old:
            return await ctx.respond(view=ui.warn("No sticky message in this channel."), ephemeral=True)
        task = self._pending.pop(ctx.channel.id, None)
        if task:
            task.cancel()
        if old.last_message_id and isinstance(ctx.channel, discord.TextChannel):
            try:
                old_msg = await ctx.channel.fetch_message(old.last_message_id)
                await old_msg.delete()
            except discord.HTTPException:
                pass
        store.delete(ctx.channel.id)
        await ctx.respond(view=ui.ok("Sticky message removed."), ephemeral=True)


def setup(bot):
    bot.add_cog(Sticky(bot))
