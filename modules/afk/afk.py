import time

import discord
from discord.ext import bridge, commands

from core import ui
from modules.afk._store import get_afk_store
from modules.afk._views import build_afk_notice_view, build_afk_set_view, build_welcome_back_view


class Afk(commands.Cog):
    category = "AFK"

    def __init__(self, bot):
        self.bot = bot
        get_afk_store(bot)
        self._just_set: dict[tuple[int, int], float] = {}

    @bridge.bridge_command(aliases=["brb"], description="Set your AFK status and track missed pings.")
    @bridge.bridge_option("reason", str, description="Optional AFK message", required=False, default="AFK")
    @bridge.guild_only()
    async def afk(self, ctx: bridge.BridgeContext, *, reason: str = "AFK"):
        member = ctx.author
        prev_nick = member.nick
        if (
            isinstance(member, discord.Member)
            and ctx.guild.me
            and ctx.guild.me.guild_permissions.manage_nicknames
            and member.id != ctx.guild.owner_id
            and member.top_role < ctx.guild.me.top_role
        ):
            base = member.display_name
            if not base.startswith("[AFK] "):
                try:
                    await member.edit(nick=f"[AFK] {base}"[:32], reason="AFK enabled")
                except discord.HTTPException:
                    pass

        rec = get_afk_store(self.bot).set_afk(ctx.guild.id, member.id, reason, prev_nick)
        self._just_set[(ctx.guild.id, member.id)] = time.monotonic()
        await ctx.respond(view=build_afk_set_view(member, rec))

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or not message.guild or not isinstance(message.author, discord.Member):
            return

        store = get_afk_store(self.bot)
        gid = message.guild.id

        # 1. Clear author's AFK if they speak (ignore immediate prefix command trigger)
        key = (gid, message.author.id)
        if store.get_afk(gid, message.author.id) is not None:
            if time.monotonic() - self._just_set.get(key, 0.0) > 3.0:
                rec, pings = store.clear_afk(gid, message.author.id)
                self._just_set.pop(key, None)
                if rec is not None:
                    if (
                        message.guild.me
                        and message.guild.me.guild_permissions.manage_nicknames
                        and message.author.id != message.guild.owner_id
                        and message.author.top_role < message.guild.me.top_role
                        and (message.author.nick or "").startswith("[AFK] ")
                    ):
                        try:
                            await message.author.edit(nick=rec.prev_nick, reason="AFK cleared")
                        except discord.HTTPException:
                            pass
                    try:
                        await message.reply(
                            view=build_welcome_back_view(message.author, rec, pings),
                            delete_after=25 if not pings else None,
                            mention_author=False,
                        )
                    except discord.HTTPException:
                        pass

        # 2. Check mentioned AFK users
        if not message.mentions:
            return
        noticed: list[tuple[discord.Member, object]] = []
        seen: set[int] = set()
        for target in message.mentions:
            if target.bot or target.id == message.author.id or target.id in seen:
                continue
            seen.add(target.id)
            rec = store.get_afk(gid, target.id)
            if rec is not None and isinstance(target, discord.Member):
                store.record_ping(gid, target.id, message.author.id, message.channel.id, message.id, message.content or "")
                noticed.append((target, rec))

        if noticed:
            try:
                await message.reply(
                    view=build_afk_notice_view(noticed),  # type: ignore[arg-type]
                    delete_after=15,
                    mention_author=False,
                )
            except discord.HTTPException:
                pass


def setup(bot):
    bot.add_cog(Afk(bot))
