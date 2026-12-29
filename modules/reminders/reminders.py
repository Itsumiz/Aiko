import asyncio
from datetime import UTC, datetime

import discord
from discord.ext import bridge, commands, tasks

from core import emoji, ui
from core.time import format_duration, parse_duration
from modules.reminders._store import get_reminder_store
from modules.reminders._views import ReminderListView, build_due_card

MAX_REMIND_SECONDS = 365 * 86400


class Reminders(commands.Cog):
    category = "Reminders"

    def __init__(self, bot):
        self.bot = bot
        get_reminder_store(bot)
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            pass
        else:
            self._dispatch_due.start()

    def cog_unload(self):
        self._dispatch_due.cancel()

    @commands.Cog.listener()
    async def on_ready(self):
        if not self._dispatch_due.is_running():
            self._dispatch_due.start()

    @tasks.loop(seconds=10)
    async def _dispatch_due(self):
        if not self.bot.is_ready():
            return
        store = get_reminder_store(self.bot)
        for rec in store.get_due():
            view = build_due_card(rec)
            delivered = False

            user = self.bot.get_user(rec.user_id)
            if user is None:
                try:
                    user = await self.bot.fetch_user(rec.user_id)
                except discord.HTTPException:
                    user = None

            if user is not None:
                try:
                    await user.send(view=view)
                    delivered = True
                except discord.HTTPException:
                    pass

            if not delivered and rec.channel_id:
                ch = self.bot.get_channel(rec.channel_id)
                if isinstance(ch, discord.TextChannel):
                    try:
                        await ch.send(
                            view=ui.card(
                                f"{emoji.get('reminders')} Reminder for <@{rec.user_id}>",
                                rec.note,
                                footer=f"Set <t:{rec.created_at}:R>",
                            )
                        )
                        delivered = True
                    except discord.HTTPException:
                        pass

            if delivered:
                store.delete(rec.id)

    @bridge.bridge_command(
        name="remind",
        aliases=["remindme", "rem"],
        description="Set a timed reminder (delivered via DM).",
        **ui.USER_INSTALL,
    )
    @bridge.bridge_option("when", str, description="Duration like 10m, 2h30m, 3d")
    @bridge.bridge_option("note", str, description="What to remind you about")
    async def remind(self, ctx: bridge.BridgeContext, when: str, *, note: str):
        try:
            delta = parse_duration(when, min_seconds=10, max_seconds=MAX_REMIND_SECONDS)
        except ValueError as err:
            return await ctx.respond(view=ui.err(str(err)), ephemeral=True)

        due_at = int((datetime.now(UTC) + delta).timestamp())
        ch_id = ctx.channel.id if ctx.channel else None
        g_id = ctx.guild.id if ctx.guild else None

        try:
            rec = get_reminder_store(self.bot).create(
                user_id=ctx.author.id,
                channel_id=ch_id,
                guild_id=g_id,
                note=note,
                due_at=due_at,
            )
        except ValueError as err:
            return await ctx.respond(view=ui.err(str(err)), ephemeral=True)

        await ctx.respond(
            view=ui.ok(
                f"Reminder **#{rec.id}** set for **{format_duration(delta)}** (<t:{due_at}:R>)\n"
                f"-# {rec.note[:120]}"
            ),
            ephemeral=True,
        )

    @bridge.bridge_command(
        name="reminders",
        aliases=["rems"],
        description="View and cancel your active reminders.",
        **ui.USER_INSTALL,
    )
    async def reminders(self, ctx: bridge.BridgeContext):
        await ctx.respond(
            view=ReminderListView(self.bot, user_id=ctx.author.id, page_index=0),
            ephemeral=True,
        )


def setup(bot):
    bot.add_cog(Reminders(bot))
