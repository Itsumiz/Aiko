import discord
from discord.ext import bridge, commands

from core import ui
from modules.suggestions._store import get_suggestion_store
from modules.suggestions._views import SuggestionView


class Suggestions(commands.Cog):
    category = "Suggestions"

    def __init__(self, bot):
        self.bot = bot
        get_suggestion_store(bot)

    @bridge.bridge_command(
        name="suggest",
        aliases=["idea"],
        description="Submit a suggestion to the server's suggestion channel.",
    )
    @bridge.bridge_option("idea", str, description="Your suggestion")
    @bridge.guild_only()
    async def suggest(self, ctx: bridge.BridgeContext, *, idea: str):
        store = get_suggestion_store(self.bot)
        ch_id = store.get_channel_id(ctx.guild.id)
        ch = ctx.guild.get_channel(ch_id) if ch_id else None
        if not isinstance(ch, discord.TextChannel):
            return await ctx.respond(
                view=ui.warn("Suggestions aren't set up yet. Ask an admin to run `/suggestions #channel`."),
                ephemeral=True,
            )

        clean = idea.strip()
        if len(clean) < 3:
            return await ctx.respond(view=ui.err("Write a slightly longer suggestion."), ephemeral=True)

        num = store.next_number(ctx.guild.id)
        placeholder = await ch.send(view=ui.notice("Posting suggestion..."))
        store.create(
            message_id=placeholder.id,
            guild_id=ctx.guild.id,
            channel_id=ch.id,
            number=num,
            author_id=ctx.author.id,
            content=clean,
        )
        view = SuggestionView(self.bot, message_id=placeholder.id, guild_id=ctx.guild.id)
        await placeholder.edit(view=view)
        view.track(placeholder)
        await ctx.respond(view=ui.ok(f"Posted suggestion **#{num}** in {ch.mention}."), ephemeral=True)

    async def _suggestions_main(self, ctx: bridge.BridgeContext, channel: discord.TextChannel | None = None):
        store = get_suggestion_store(self.bot)
        if channel is None:
            cid = store.get_channel_id(ctx.guild.id)
            cur = f"<#{cid}>" if cid else "*not set*"
            return await ctx.respond(
                view=ui.notice(f"Suggestions channel: {cur}\n-# Run `/suggestions #channel` to set or `/suggestions disable`."),
                ephemeral=True,
            )
        store.set_channel_id(ctx.guild.id, channel.id)
        await ctx.respond(view=ui.ok(f"Suggestions channel set to {channel.mention}."))

    @bridge.bridge_group(
        name="suggestions",
        aliases=["sug"],
        description="Configure server suggestions.",
        invoke_without_command=True,
        default_member_permissions=discord.Permissions(manage_guild=True),
    )
    @bridge.bridge_option("channel", discord.TextChannel, description="Suggestions channel", required=False, default=None)
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def suggestions(self, ctx: bridge.BridgeContext, channel: discord.TextChannel | None = None):
        await self._suggestions_main(ctx, channel)

    @suggestions.command(name="setup", description="Set the suggestions channel.")
    @bridge.bridge_option("channel", discord.TextChannel, description="Suggestions channel", required=False, default=None)
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def suggestions_setup(self, ctx: bridge.BridgeContext, channel: discord.TextChannel | None = None):
        await self._suggestions_main(ctx, channel)

    @suggestions.command(name="disable", description="Disable server suggestions.")
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def disable(self, ctx: bridge.BridgeContext):
        get_suggestion_store(self.bot).set_channel_id(ctx.guild.id, None)
        await ctx.respond(view=ui.warn("Suggestions disabled."))

    @suggestions.command(name="decide", description="Approve, deny, or reopen a suggestion by number.")
    @bridge.bridge_option("number", int, description="Suggestion number (e.g. 4)")
    @bridge.bridge_option("status", str, description="approved, denied, or open")
    @bridge.bridge_option("note", str, description="Optional staff note", required=False, default="")
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def decide(
        self,
        ctx: bridge.BridgeContext,
        number: int,
        status: str,
        *,
        note: str = "",
    ):
        mapping = {
            "approve": "approved",
            "approved": "approved",
            "accept": "approved",
            "deny": "denied",
            "denied": "denied",
            "reject": "denied",
            "open": "open",
            "reset": "open",
        }
        norm = mapping.get(status.strip().lower())
        if not norm:
            return await ctx.respond(view=ui.err("Status must be `approved`, `denied`, or `open`."), ephemeral=True)

        store = get_suggestion_store(self.bot)
        rec = store.get_by_number(ctx.guild.id, number)
        if not rec:
            return await ctx.respond(view=ui.err(f"Suggestion `#{number}` not found."), ephemeral=True)

        store.set_decision(
            rec.message_id,
            norm,
            staff_id=None if norm == "open" else ctx.author.id,
            note="" if norm == "open" else note,
        )
        ch = ctx.guild.get_channel(rec.channel_id)
        if isinstance(ch, discord.TextChannel):
            try:
                msg = await ch.fetch_message(rec.message_id)
                await msg.edit(view=SuggestionView(self.bot, message_id=rec.message_id, guild_id=ctx.guild.id))
            except discord.HTTPException:
                pass

        await ctx.respond(view=ui.ok(f"Suggestion **#{number}** marked `{norm}`."), ephemeral=True)


def setup(bot):
    bot.add_cog(Suggestions(bot))
