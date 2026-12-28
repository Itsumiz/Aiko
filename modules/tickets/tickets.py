import discord
from discord.ext import bridge, commands

from core import ui
from modules.tickets._views import (
    TicketClosedView,
    TicketPanelView,
    TicketSetupView,
    create_ticket_channel,
    get_store,
    is_staff,
    lock_ticket_channel,
)


class Tickets(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        get_store(bot)

    @bridge.bridge_group(
        name="ticket",
        aliases=["tk", "tickets"],
        description="Server ticket system.",
        invoke_without_command=True,
    )
    @bridge.map_to("setup", description="Interactive ticket setup panel.")
    @bridge.guild_only()
    async def ticket(self, ctx: bridge.BridgeContext):
        if not ctx.author.guild_permissions.manage_guild:
            return await ctx.respond(
                view=ui.err("Missing permissions: `manage_guild`."),
                ephemeral=True,
            )
        await ctx.respond(view=TicketSetupView(self.bot, guild_id=ctx.guild.id), ephemeral=True)

    ticket.callback.__help_perm__ = "Manage Server"

    @ticket.command(name="panel", aliases=["send"], description="Post an Open Ticket panel in this channel.")
    @bridge.bridge_option("title", str, description="Panel title", required=False, default=None)
    @bridge.bridge_option(
        "description",
        str,
        description="Panel description",
        required=False,
        default=None,
    )
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def panel(
        self,
        ctx: bridge.BridgeContext,
        title: str | None = None,
        description: str | None = None,
    ):
        view = TicketPanelView(self.bot, title=title, description=description)
        msg = await ctx.channel.send(view=view)
        view.track(msg)
        await ctx.respond(view=ui.ok("Ticket panel posted."), ephemeral=True)

    @ticket.command(name="open", aliases=["new", "create"], description="Open a new support ticket.")
    @bridge.bridge_option("reason", str, description="What do you need help with?", required=False, default="")
    @bridge.guild_only()
    async def open_ticket(self, ctx: bridge.BridgeContext, *, reason: str = ""):
        try:
            channel, _ = await create_ticket_channel(self.bot, ctx.guild, ctx.author, reason.strip())
        except ValueError as err:
            return await ctx.respond(view=ui.warn(str(err)), ephemeral=True)
        except discord.Forbidden:
            return await ctx.respond(
                view=ui.err("I need `Manage Channels` permission to create tickets."),
                ephemeral=True,
            )
        await ctx.respond(view=ui.ok(f"Ticket created: {channel.mention}"), ephemeral=True)

    @ticket.command(name="add", description="Add a member to this ticket.")
    @bridge.bridge_option("member", discord.Member, description="Member to add")
    @bridge.guild_only()
    async def add_member(self, ctx: bridge.BridgeContext, member: discord.Member):
        store = get_store(self.bot)
        ticket = store.get_ticket(ctx.channel.id)
        if not ticket:
            return await ctx.respond(view=ui.err("Run this inside a ticket channel."), ephemeral=True)

        cfg = store.get_config(ctx.guild.id)
        if ctx.author.id != ticket.owner_id and not is_staff(ctx.author, cfg.staff_role_id):
            return await ctx.respond(view=ui.err("Only staff or the ticket owner can add members."), ephemeral=True)

        await ctx.channel.set_permissions(
            member,
            view_channel=True,
            send_messages=True,
            read_message_history=True,
            attach_files=True,
            embed_links=True,
        )
        await ctx.respond(view=ui.ok(f"Added {member.mention} to this ticket."))

    @ticket.command(name="remove", description="Remove a member from this ticket.")
    @bridge.bridge_option("member", discord.Member, description="Member to remove")
    @bridge.guild_only()
    async def remove_member(self, ctx: bridge.BridgeContext, member: discord.Member):
        store = get_store(self.bot)
        ticket = store.get_ticket(ctx.channel.id)
        if not ticket:
            return await ctx.respond(view=ui.err("Run this inside a ticket channel."), ephemeral=True)
        if member.id == ticket.owner_id:
            return await ctx.respond(view=ui.warn("You can't remove the ticket owner."), ephemeral=True)

        cfg = store.get_config(ctx.guild.id)
        if not is_staff(ctx.author, cfg.staff_role_id):
            return await ctx.respond(view=ui.err("Only staff can remove members."), ephemeral=True)

        await ctx.channel.set_permissions(member, overwrite=None)
        await ctx.respond(view=ui.ok(f"Removed {member.mention} from this ticket."))

    @ticket.command(name="rename", description="Rename this ticket channel.")
    @bridge.bridge_option("name", str, description="New channel name")
    @bridge.guild_only()
    async def rename(self, ctx: bridge.BridgeContext, *, name: str):
        store = get_store(self.bot)
        if not store.get_ticket(ctx.channel.id):
            return await ctx.respond(view=ui.err("Run this inside a ticket channel."), ephemeral=True)

        cfg = store.get_config(ctx.guild.id)
        if not is_staff(ctx.author, cfg.staff_role_id):
            return await ctx.respond(view=ui.err("Only staff can rename tickets."), ephemeral=True)

        clean = name.strip().lower().replace(" ", "-")[:80]
        await ctx.channel.edit(name=clean)
        await ctx.respond(view=ui.ok(f"Renamed ticket to `#{clean}`."))

    @ticket.command(name="close", aliases=["lock"], description="Close this ticket.")
    @bridge.guild_only()
    async def close(self, ctx: bridge.BridgeContext):
        store = get_store(self.bot)
        ticket = store.get_ticket(ctx.channel.id)
        if not ticket:
            return await ctx.respond(view=ui.err("Run this inside a ticket channel."), ephemeral=True)

        cfg = store.get_config(ctx.guild.id)
        if ctx.author.id != ticket.owner_id and not is_staff(ctx.author, cfg.staff_role_id):
            return await ctx.respond(
                view=ui.err("Only the ticket owner or staff can close this ticket."),
                ephemeral=True,
            )

        await lock_ticket_channel(self.bot, ctx.channel, ctx.author)
        view = TicketClosedView(self.bot, channel_id=ctx.channel.id)
        res = await ctx.respond(view=view)
        if hasattr(res, "original_response"):
            view.track(await res.original_response())
        elif isinstance(res, discord.Message):
            view.track(res)


def setup(bot):
    bot.add_cog(Tickets(bot))
