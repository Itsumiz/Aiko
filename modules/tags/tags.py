import discord
from discord.ext import bridge, commands

from core import emoji, ui
from core.parsers import smart_match
from modules.tags._store import TagRecord, get_tag_store
from modules.tags._views import (
    SAFE_MENTIONS,
    TagBrowserView,
    TagCreateModal,
    TagDetailView,
    TagEditModal,
    can_edit_tag,
)


async def _autocomplete_tags(ctx: discord.AutocompleteContext) -> list[str]:
    if not ctx.interaction.guild_id:
        return []
    q = (ctx.value or "").lower()
    tags = get_tag_store(ctx.bot).list_tags(ctx.interaction.guild_id)
    return [t.name for t in tags if q in t.name][:25]


def _resolve_tag(bot, guild_id: int, query: str) -> TagRecord | None:
    store = get_tag_store(bot)
    exact = store.get(guild_id, query)
    if exact:
        return exact
    return smart_match(
        query,
        store.list_tags(guild_id),
        keys=lambda t: [t.name],
        display=lambda t: f"`{t.name}`",
        kind="tag",
    )


def _reply_target(message: discord.Message | None) -> discord.MessageReference | None:
    """If the invoking command/tag message is a reply, forward the tag to that replied message."""
    if not message or not message.reference or not message.reference.message_id:
        return None
    ref = message.reference
    return discord.MessageReference(
        message_id=ref.message_id,
        channel_id=ref.channel_id,
        guild_id=ref.guild_id,
        fail_if_not_exists=False,
    )


class Tags(commands.Cog):
    emoji = "📌"
    category = "Tags"

    def __init__(self, bot):
        self.bot = bot
        get_tag_store(bot)

    async def _send_tag(
        self,
        tag: TagRecord,
        *,
        channel: discord.abc.Messageable,
        trigger_message: discord.Message | None = None,
        slash_ctx: bridge.BridgeApplicationContext | None = None,
    ) -> None:
        get_tag_store(self.bot).increment_uses(tag.guild_id, tag.name)

        if slash_ctx is not None:
            await slash_ctx.respond(tag.content, allowed_mentions=SAFE_MENTIONS)
            return

        ref = _reply_target(trigger_message)
        if ref is not None:
            await channel.send(tag.content, reference=ref, allowed_mentions=SAFE_MENTIONS)
        else:
            await channel.send(tag.content, allowed_mentions=SAFE_MENTIONS)

    # --- Custom tag prefix listener (e.g. `.rules`) ---

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or not message.guild or not message.content:
            return

        store = get_tag_store(self.bot)
        tag_prefix = store.get_prefix(message.guild.id)
        if not tag_prefix or not message.content.startswith(tag_prefix):
            return

        rest = message.content[len(tag_prefix) :]
        if not rest or rest[0].isspace():
            return

        token = rest.split(None, 1)[0].lower()
        if not store.has_tag(message.guild.id, token):
            return

        # Avoid double-triggering if tag_prefix equals a bot prefix and token is a real command
        bot_prefixes = self.bot.db.get_prefixes(message.guild.id)
        if tag_prefix in bot_prefixes and self.bot.get_command(token) is not None:
            return

        tag = store.get(message.guild.id, token)
        if tag:
            await self._send_tag(tag, channel=message.channel, trigger_message=message)

    # --- Hybrid /tag command group ---

    async def _tag_main(self, ctx: bridge.BridgeContext, name: str | None = None):
        if not name:
            return await ctx.respond(
                view=TagBrowserView(
                    self.bot,
                    guild_id=ctx.guild.id,
                    page_index=0,
                    author_id=ctx.author.id,
                )
            )

        found = _resolve_tag(self.bot, ctx.guild.id, name)
        if not found:
            return await ctx.respond(view=ui.err(f"Tag `{name}` not found."), ephemeral=True)

        if isinstance(ctx, bridge.BridgeApplicationContext):
            await self._send_tag(found, channel=ctx.channel, slash_ctx=ctx)
        else:
            await self._send_tag(found, channel=ctx.channel, trigger_message=ctx.message)

    @bridge.bridge_group(
        name="tag",
        aliases=["t", "tags"],
        description="Browse, send, create, and edit server tags.",
        invoke_without_command=True,
    )
    @bridge.bridge_option(
        "name",
        str,
        description="Tag name to send (leave empty to browse)",
        required=False,
        default=None,
        autocomplete=_autocomplete_tags,
    )
    @bridge.guild_only()
    async def tag(self, ctx: bridge.BridgeContext, name: str | None = None):
        await self._tag_main(ctx, name)

    @tag.command(name="get", description="Send a tag or browse all tags.")
    @bridge.bridge_option(
        "name",
        str,
        description="Tag name to send (leave empty to browse)",
        required=False,
        default=None,
        autocomplete=_autocomplete_tags,
    )
    @bridge.guild_only()
    async def tag_get(self, ctx: bridge.BridgeContext, name: str | None = None):
        await self._tag_main(ctx, name)

    @tag.command(name="list", aliases=["ls", "browse"], description="Browse all tags in this server.")
    @bridge.guild_only()
    async def tag_list(self, ctx: bridge.BridgeContext):
        await ctx.respond(
            view=TagBrowserView(
                self.bot,
                guild_id=ctx.guild.id,
                page_index=0,
                author_id=ctx.author.id,
            )
        )

    @tag.command(name="create", aliases=["add", "new", "+"], description="Create a new tag (modal or inline).")
    @bridge.bridge_option("name", str, description="Tag name", required=False, default=None)
    @bridge.bridge_option("content", str, description="Tag content (omit to use modal)", required=False, default=None)
    @bridge.guild_only()
    async def tag_create(
        self,
        ctx: bridge.BridgeContext,
        name: str | None = None,
        *,
        content: str | None = None,
    ):
        is_slash = isinstance(ctx, bridge.BridgeApplicationContext)
        if is_slash and not content:
            return await ctx.interaction.response.send_modal(
                TagCreateModal(self.bot, ctx.guild.id, initial_name=name or "")
            )

        if not name or not content:
            return await ctx.respond(
                view=TagBrowserView(
                    self.bot,
                    guild_id=ctx.guild.id,
                    page_index=0,
                    author_id=ctx.author.id,
                )
            )

        store = get_tag_store(self.bot)
        try:
            created = store.create(ctx.guild.id, name, content, ctx.author.id)
        except ValueError as err:
            return await ctx.respond(view=ui.err(str(err)), ephemeral=True)

        px = store.get_prefix(ctx.guild.id)
        hint = f" · trigger with `{px}{created.name}`" if px else ""
        await ctx.respond(view=ui.ok(f"Created tag `{created.name}`{hint}"))

    @tag.command(name="edit", aliases=["e"], description="Edit an existing tag using a modal or inline text.")
    @bridge.bridge_option(
        "name",
        str,
        description="Tag name to edit",
        autocomplete=_autocomplete_tags,
    )
    @bridge.bridge_option("content", str, description="New content (omit to open modal)", required=False, default=None)
    @bridge.guild_only()
    async def tag_edit(
        self,
        ctx: bridge.BridgeContext,
        name: str,
        *,
        content: str | None = None,
    ):
        found = _resolve_tag(self.bot, ctx.guild.id, name)
        if not found:
            return await ctx.respond(view=ui.err(f"Tag `{name}` not found."), ephemeral=True)
        if not can_edit_tag(ctx.author, found):
            return await ctx.respond(
                view=ui.err("Only the tag author or staff can edit this tag."),
                ephemeral=True,
            )

        is_slash = isinstance(ctx, bridge.BridgeApplicationContext)
        if not content:
            if is_slash:
                return await ctx.interaction.response.send_modal(TagEditModal(self.bot, found))
            # In prefix mode, open the tag detail view with the Edit modal button ready
            return await ctx.respond(
                view=TagDetailView(
                    self.bot,
                    guild_id=ctx.guild.id,
                    tag_name=found.name,
                    author_id=ctx.author.id,
                )
            )

        try:
            updated = get_tag_store(self.bot).update(ctx.guild.id, found.name, content)
        except ValueError as err:
            return await ctx.respond(view=ui.err(str(err)), ephemeral=True)
        await ctx.respond(view=ui.ok(f"Updated tag `{updated.name}`."))

    @tag.command(name="delete", aliases=["rm", "del", "-"], description="Delete a tag.")
    @bridge.bridge_option(
        "name",
        str,
        description="Tag name to delete",
        autocomplete=_autocomplete_tags,
    )
    @bridge.guild_only()
    async def tag_delete(self, ctx: bridge.BridgeContext, name: str):
        found = _resolve_tag(self.bot, ctx.guild.id, name)
        if not found:
            return await ctx.respond(view=ui.err(f"Tag `{name}` not found."), ephemeral=True)
        if not can_edit_tag(ctx.author, found):
            return await ctx.respond(
                view=ui.err("Only the tag author or staff can delete this tag."),
                ephemeral=True,
            )

        get_tag_store(self.bot).delete(ctx.guild.id, found.name)
        await ctx.respond(view=ui.ok(f"Deleted tag `{found.name}`."))

    @tag.command(name="info", aliases=["i"], description="Inspect a tag with Edit / Send / Delete controls.")
    @bridge.bridge_option(
        "name",
        str,
        description="Tag name",
        autocomplete=_autocomplete_tags,
    )
    @bridge.guild_only()
    async def tag_info(self, ctx: bridge.BridgeContext, name: str):
        found = _resolve_tag(self.bot, ctx.guild.id, name)
        if not found:
            return await ctx.respond(view=ui.err(f"Tag `{name}` not found."), ephemeral=True)
        await ctx.respond(
            view=TagDetailView(
                self.bot,
                guild_id=ctx.guild.id,
                tag_name=found.name,
                author_id=ctx.author.id,
            )
        )

    @tag.command(name="prefix", aliases=["px"], description="Set or disable this server's quick tag prefix (e.g. .).")
    @bridge.bridge_option(
        "value",
        str,
        description="Tag prefix (e.g. . or ?), or 'off' to disable",
        required=False,
        default=None,
    )
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def tag_prefix(self, ctx: bridge.BridgeContext, value: str | None = None):
        store = get_tag_store(self.bot)
        if value is None:
            current = store.get_prefix(ctx.guild.id)
            if current:
                return await ctx.respond(
                    view=ui.notice(f"{emoji.get('tags')} Tag prefix is `{current}` (e.g. `{current}rules`).")
                )
            return await ctx.respond(
                view=ui.notice(f"{emoji.get('tags')} No quick tag prefix set. Use `tag prefix .` to set one.")
            )

        if value.strip().lower() in ("off", "none", "disable", "clear"):
            store.set_prefix(ctx.guild.id, None)
            return await ctx.respond(view=ui.warn("Quick tag prefix disabled."))

        try:
            saved = store.set_prefix(ctx.guild.id, value)
        except ValueError as err:
            return await ctx.respond(view=ui.err(str(err)), ephemeral=True)

        await ctx.respond(
            view=ui.ok(f"Tag prefix set to `{saved}` — type `{saved}<tag>` to send tags!")
        )


def setup(bot):
    bot.add_cog(Tags(bot))
