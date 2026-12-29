import discord
from discord.ext import bridge, commands

from core import emoji, ui
from modules.tickets._store import VALID_PRIORITIES
from modules.tickets._views import (
    TicketClosedView,
    TicketListView,
    TicketOpenView,
    TicketPanelView,
    TicketSetupView,
    _staff_role_for_ticket,
    create_ticket_channel,
    get_store,
    is_staff,
    lock_ticket_channel,
)


async def _autocomplete_topics(ctx: discord.AutocompleteContext) -> list[str]:
    if not ctx.interaction.guild_id:
        return []
    q = (ctx.value or "").lower()
    topics = get_store(ctx.bot).get_topics(ctx.interaction.guild_id)
    return [t.name for t in topics if q in t.name.lower()][:25]


async def _autocomplete_priorities(ctx: discord.AutocompleteContext) -> list[str]:
    q = (ctx.value or "").lower()
    return [p for p in VALID_PRIORITIES if q in p]


class Tickets(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        get_store(bot)

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel):
        get_store(self.bot).delete_ticket(channel.id)

    def _check_staff(self, ctx: bridge.BridgeContext, topic_name: str | None = None) -> bool:
        store = get_store(self.bot)
        rid = _staff_role_for_ticket(store, ctx.guild.id, topic_name)
        return is_staff(ctx.author, rid)

    async def _ticket_main(self, ctx: bridge.BridgeContext):
        if not ctx.author.guild_permissions.manage_guild:
            return await ctx.respond(
                view=ui.err("Missing permissions: `manage_guild`."),
                ephemeral=True,
            )
        await ctx.respond(view=TicketSetupView(self.bot, guild_id=ctx.guild.id), ephemeral=True)

    @bridge.bridge_group(
        name="ticket",
        aliases=["tk", "tickets"],
        description="Server ticket system.",
        invoke_without_command=True,
    )
    @bridge.guild_only()
    async def ticket(self, ctx: bridge.BridgeContext):
        await self._ticket_main(ctx)

    ticket.callback.__help_perm__ = "Manage Server"

    @ticket.command(name="setup", description="Interactive ticket setup panel.")
    @bridge.guild_only()
    async def ticket_setup(self, ctx: bridge.BridgeContext):
        await self._ticket_main(ctx)

    @ticket.command(name="panel", aliases=["send"], description="Post an Open Ticket panel in this channel.")
    @bridge.bridge_option("title", str, description="Panel title", required=False, default=None)
    @bridge.bridge_option("description", str, description="Panel description", required=False, default=None)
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
    @bridge.bridge_option(
        "topic",
        str,
        description="Ticket topic",
        required=False,
        default=None,
        autocomplete=_autocomplete_topics,
    )
    @bridge.bridge_option("reason", str, description="What do you need help with?", required=False, default="")
    @bridge.guild_only()
    async def open_ticket(
        self,
        ctx: bridge.BridgeContext,
        topic: str | None = None,
        *,
        reason: str = "",
    ):
        # If invoked as prefix `,ticket open my issue` where first token isn't a topic, treat all as reason
        if topic and get_store(self.bot).get_topic(ctx.guild.id, topic) is None:
            reason = f"{topic} {reason}".strip()
            topic = None
        await ctx.defer(ephemeral=True)
        try:
            channel, _ = await create_ticket_channel(
                self.bot,
                ctx.guild,
                ctx.author,
                reason.strip(),
                topic=topic,
            )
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

        if ctx.author.id != ticket.owner_id and not self._check_staff(ctx, ticket.topic):
            return await ctx.respond(
                view=ui.err("Only staff or the ticket owner can add members."),
                ephemeral=True,
            )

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
        if not self._check_staff(ctx, ticket.topic):
            return await ctx.respond(view=ui.err("Only staff can remove members."), ephemeral=True)

        await ctx.channel.set_permissions(member, overwrite=None)
        await ctx.respond(view=ui.ok(f"Removed {member.mention} from this ticket."))

    @ticket.command(name="rename", description="Rename this ticket channel.")
    @bridge.bridge_option("name", str, description="New channel name")
    @bridge.guild_only()
    async def rename(self, ctx: bridge.BridgeContext, *, name: str):
        store = get_store(self.bot)
        ticket = store.get_ticket(ctx.channel.id)
        if not ticket:
            return await ctx.respond(view=ui.err("Run this inside a ticket channel."), ephemeral=True)
        if not self._check_staff(ctx, ticket.topic):
            return await ctx.respond(view=ui.err("Only staff can rename tickets."), ephemeral=True)

        clean = name.strip().lower().replace(" ", "-")[:80]
        await ctx.channel.edit(name=clean)
        await ctx.respond(view=ui.ok(f"Renamed ticket to `#{clean}`."))

    @ticket.command(name="claim", description="Claim or unclaim this ticket.")
    @bridge.guild_only()
    async def claim(self, ctx: bridge.BridgeContext):
        store = get_store(self.bot)
        ticket = store.get_ticket(ctx.channel.id)
        if not ticket:
            return await ctx.respond(view=ui.err("Run this inside a ticket channel."), ephemeral=True)
        if not self._check_staff(ctx, ticket.topic):
            return await ctx.respond(view=ui.err("Only staff can claim tickets."), ephemeral=True)

        new_claimer = None if ticket.claimed_by == ctx.author.id else ctx.author.id
        store.set_claimed(ctx.channel.id, new_claimer)
        if new_claimer:
            await ctx.respond(view=ui.ok(f"Claimed by {ctx.author.mention}."))
        else:
            await ctx.respond(view=ui.warn("Ticket unclaimed."))

    @ticket.command(name="transfer", aliases=["assign"], description="Transfer this ticket to another staff member.")
    @bridge.bridge_option("staff", discord.Member, description="Staff member to assign")
    @bridge.guild_only()
    async def transfer(self, ctx: bridge.BridgeContext, staff: discord.Member):
        store = get_store(self.bot)
        ticket = store.get_ticket(ctx.channel.id)
        if not ticket:
            return await ctx.respond(view=ui.err("Run this inside a ticket channel."), ephemeral=True)
        if not self._check_staff(ctx, ticket.topic):
            return await ctx.respond(view=ui.err("Only staff can transfer tickets."), ephemeral=True)

        store.set_claimed(ctx.channel.id, staff.id)
        await ctx.channel.set_permissions(
            staff,
            view_channel=True,
            send_messages=True,
            manage_messages=True,
            read_message_history=True,
            attach_files=True,
        )
        await ctx.respond(view=ui.ok(f"Transferred ticket to {staff.mention}."))

    @ticket.command(name="priority", aliases=["prio"], description="Set this ticket's priority (low/normal/high/urgent).")
    @bridge.bridge_option("level", str, description="Priority level", autocomplete=_autocomplete_priorities)
    @bridge.guild_only()
    async def priority(self, ctx: bridge.BridgeContext, level: str):
        store = get_store(self.bot)
        ticket = store.get_ticket(ctx.channel.id)
        if not ticket:
            return await ctx.respond(view=ui.err("Run this inside a ticket channel."), ephemeral=True)
        if not self._check_staff(ctx, ticket.topic):
            return await ctx.respond(view=ui.err("Only staff can change ticket priority."), ephemeral=True)

        try:
            updated = store.set_priority(ctx.channel.id, level)
        except ValueError as err:
            return await ctx.respond(view=ui.err(str(err)), ephemeral=True)

        view = TicketOpenView(self.bot, channel_id=ctx.channel.id, guild_id=ctx.guild.id)
        msg = await ctx.respond(view=view)
        if hasattr(msg, "original_response"):
            view.track(await msg.original_response())
        elif isinstance(msg, discord.Message):
            view.track(msg)
        _ = updated

    @ticket.command(name="close", aliases=["lock"], description="Close this ticket with an optional reason.")
    @bridge.bridge_option("reason", str, description="Close reason (optional)", required=False, default="")
    @bridge.guild_only()
    async def close(self, ctx: bridge.BridgeContext, *, reason: str = ""):
        store = get_store(self.bot)
        ticket = store.get_ticket(ctx.channel.id)
        if not ticket:
            return await ctx.respond(view=ui.err("Run this inside a ticket channel."), ephemeral=True)

        if ctx.author.id != ticket.owner_id and not self._check_staff(ctx, ticket.topic):
            return await ctx.respond(
                view=ui.err("Only the ticket owner or staff can close this ticket."),
                ephemeral=True,
            )

        await ctx.defer()
        await lock_ticket_channel(self.bot, ctx.channel, ctx.author, close_reason=reason)
        view = TicketClosedView(self.bot, channel_id=ctx.channel.id, guild_id=ctx.guild.id)
        res = await ctx.respond(view=view)
        if hasattr(res, "original_response"):
            view.track(await res.original_response())
        elif isinstance(res, discord.Message):
            view.track(res)

    @ticket.command(name="list", aliases=["ls", "active"], description="Browse open and closed tickets.")
    @bridge.bridge_option(
        "status",
        str,
        description="Filter: open, closed, or all",
        required=False,
        default="open",
    )
    @bridge.guild_only()
    async def list_tickets(self, ctx: bridge.BridgeContext, status: str = "open"):
        if not self._check_staff(ctx):
            return await ctx.respond(view=ui.err("Staff only."), ephemeral=True)
        flt = status.strip().lower()
        if flt not in ("open", "closed", "all"):
            flt = "open"
        await ctx.respond(
            view=TicketListView(self.bot, guild_id=ctx.guild.id, page_index=0, status_filter=flt),
            ephemeral=True,
        )

    @ticket.command(name="stats", description="Show server ticket statistics and top staff.")
    @bridge.guild_only()
    async def stats(self, ctx: bridge.BridgeContext):
        if not self._check_staff(ctx):
            return await ctx.respond(view=ui.err("Staff only."), ephemeral=True)
        st = get_store(self.bot).get_stats(ctx.guild.id)
        staff_lines = "\n".join(
            f"`{i}.` <@{uid}> — `{cnt}` claimed" for i, (uid, cnt) in enumerate(st.top_staff, 1)
        )
        body = (
            f"**Total** `{st.total}` · **Open** `{st.open_count}` · **Closed** `{st.closed_count}`"
        )
        if staff_lines:
            body += f"\n\n**Top Staff**\n{staff_lines}"
        await ctx.respond(
            view=ui.card(f"{emoji.get('tickets')} Ticket Stats", body),
            ephemeral=True,
        )

    @ticket.command(name="topic", aliases=["topics", "category"], description="Manage custom ticket topics (list/add/remove/reset).")
    @bridge.bridge_option("action", str, description="list, add, remove, or reset", required=False, default="list")
    @bridge.bridge_option("name", str, description="Topic name", required=False, default=None)
    @bridge.bridge_option("description", str, description="Topic description", required=False, default="")
    @bridge.bridge_option("role", discord.Role, description="Optional staff role override", required=False, default=None)
    @bridge.bridge_option("category", discord.CategoryChannel, description="Optional category override", required=False, default=None)
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def topic(
        self,
        ctx: bridge.BridgeContext,
        action: str = "list",
        name: str | None = None,
        description: str = "",
        role: discord.Role | None = None,
        category: discord.CategoryChannel | None = None,
    ):
        store = get_store(self.bot)
        act = action.strip().lower()

        if act in ("list", "ls"):
            topics = store.get_topics(ctx.guild.id)
            mode = "custom" if store.has_custom_topics(ctx.guild.id) else "default"
            lines = []
            for t in topics:
                extras = []
                if t.staff_role_id:
                    extras.append(f"<@&{t.staff_role_id}>")
                if t.category_id:
                    extras.append(f"<#{t.category_id}>")
                extra = f" · {' '.join(extras)}" if extras else ""
                desc = f" — {t.description}" if t.description else ""
                lines.append(f"• **`{t.name}`**{desc}{extra}")
            return await ctx.respond(
                view=ui.card(
                    f"{emoji.get('tickets')} Ticket Topics ({mode})",
                    "\n".join(lines),
                    footer="Use /ticket topic add <name> [description] [role] [category]",
                ),
                ephemeral=True,
            )

        if act in ("add", "set", "new"):
            if not name:
                return await ctx.respond(view=ui.err("Provide a topic name."), ephemeral=True)
            try:
                saved = store.upsert_topic(
                    ctx.guild.id,
                    name,
                    description,
                    staff_role_id=role.id if role else None,
                    category_id=category.id if category else None,
                )
            except ValueError as err:
                return await ctx.respond(view=ui.err(str(err)), ephemeral=True)
            return await ctx.respond(view=ui.ok(f"Saved ticket topic `{saved.name}`."), ephemeral=True)

        if act in ("remove", "rm", "del", "delete"):
            if not name:
                return await ctx.respond(view=ui.err("Provide a topic name to remove."), ephemeral=True)
            if not store.delete_topic(ctx.guild.id, name):
                return await ctx.respond(view=ui.err(f"Custom topic `{name}` not found."), ephemeral=True)
            return await ctx.respond(view=ui.ok(f"Removed topic `{name}`."), ephemeral=True)

        if act in ("reset", "clear"):
            store.reset_topics(ctx.guild.id)
            return await ctx.respond(view=ui.ok("Reset ticket topics to defaults."), ephemeral=True)

        await ctx.respond(view=ui.err("Action must be `list`, `add`, `remove`, or `reset`."), ephemeral=True)

    @ticket.command(name="blacklist", aliases=["bl"], description="Block or unblock users from opening tickets (list/add/remove).")
    @bridge.bridge_option("action", str, description="list, add, or remove", required=False, default="list")
    @bridge.bridge_option("user", discord.User, description="Target user", required=False, default=None)
    @bridge.bridge_option("reason", str, description="Reason (optional)", required=False, default="")
    @bridge.guild_only()
    async def blacklist(
        self,
        ctx: bridge.BridgeContext,
        action: str = "list",
        user: discord.User | None = None,
        *,
        reason: str = "",
    ):
        if not self._check_staff(ctx):
            return await ctx.respond(view=ui.err("Staff only."), ephemeral=True)

        store = get_store(self.bot)
        act = action.strip().lower()

        if act in ("list", "ls"):
            entries = store.list_blacklist(ctx.guild.id)
            if not entries:
                return await ctx.respond(view=ui.notice("Ticket blacklist is empty."), ephemeral=True)
            lines = [
                f"• <@{e.user_id}> (`{e.user_id}`)" + (f" — {e.reason}" if e.reason else "")
                for e in entries[:20]
            ]
            return await ctx.respond(
                view=ui.card(f"{emoji.get('ban')} Ticket Blacklist ({len(entries)})", "\n".join(lines)),
                ephemeral=True,
            )

        if act in ("add", "block"):
            if not user:
                return await ctx.respond(view=ui.err("Specify a user to blacklist."), ephemeral=True)
            if isinstance(user, discord.Member) and is_staff(user, store.get_config(ctx.guild.id).staff_role_id):
                return await ctx.respond(view=ui.err("You can't blacklist staff."), ephemeral=True)
            store.add_blacklist(ctx.guild.id, user.id, reason=reason, added_by=ctx.author.id)
            return await ctx.respond(view=ui.ok(f"Blacklisted {user.mention} from opening tickets."), ephemeral=True)

        if act in ("remove", "rm", "unblock", "del"):
            if not user:
                return await ctx.respond(view=ui.err("Specify a user to remove."), ephemeral=True)
            if not store.remove_blacklist(ctx.guild.id, user.id):
                return await ctx.respond(view=ui.warn(f"{user.mention} is not blacklisted."), ephemeral=True)
            return await ctx.respond(view=ui.ok(f"Removed {user.mention} from the ticket blacklist."), ephemeral=True)

        await ctx.respond(view=ui.err("Action must be `list`, `add`, or `remove`."), ephemeral=True)


def setup(bot):
    bot.add_cog(Tickets(bot))
