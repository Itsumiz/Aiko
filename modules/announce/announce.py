import discord
from discord.ext import bridge, commands

from core import ui
from modules.announce._store import get_announce_store
from modules.announce._views import AnnounceStudioView


class Announce(commands.Cog):
    category = "Announce"

    def __init__(self, bot):
        self.bot = bot
        get_announce_store(bot)

    @bridge.bridge_command(
        name="announce",
        aliases=["card", "builder", "embed"],
        description="Open the live-preview Components V2 announcement card studio.",
        default_member_permissions=discord.Permissions(manage_messages=True),
    )
    @bridge.bridge_option(
        "channel",
        discord.TextChannel,
        description="Target channel to publish into (defaults to current channel)",
        required=False,
        default=None,
    )
    @bridge.bridge_option(
        "template",
        str,
        description="Optional saved template name to preload",
        required=False,
        default=None,
    )
    @bridge.guild_only()
    @bridge.has_permissions(manage_messages=True)
    async def announce(
        self,
        ctx: bridge.BridgeContext,
        channel: discord.TextChannel | None = None,
        template: str | None = None,
    ):
        target = channel or ctx.channel
        draft = None
        note = ""
        if template:
            draft = get_announce_store(self.bot).load_template(ctx.guild.id, template)
            if not draft:
                return await ctx.respond(view=ui.err(f"Template `{template}` not found."), ephemeral=True)
            note = f"Loaded `{template}`"

        view = AnnounceStudioView(
            self.bot,
            owner_id=ctx.author.id,
            guild_id=ctx.guild.id,
            target_channel_id=target.id,
            draft=draft,
            status_note=note,
        )
        await ctx.respond(view=view, ephemeral=True)


def setup(bot):
    bot.add_cog(Announce(bot))
