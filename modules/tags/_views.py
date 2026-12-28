import math

import discord

from core import emoji, ui
from modules.tags._store import (
    MAX_TAG_CONTENT,
    MAX_TAG_NAME,
    TagRecord,
    get_tag_store,
)

TAGS_PER_PAGE = 5
SAFE_MENTIONS = discord.AllowedMentions(
    everyone=False,
    roles=False,
    users=True,
    replied_user=True,
)


def can_edit_tag(member: discord.Member, tag: TagRecord) -> bool:
    return (
        member.id == tag.author_id
        or member.guild_permissions.manage_guild
        or member.guild_permissions.manage_messages
    )


def _walk_raw_components(components):
    for comp in components or ():
        yield comp
        for attr in ("children", "components", "items"):
            sub = getattr(comp, attr, None)
            if sub:
                yield from _walk_raw_components(sub)
        acc = getattr(comp, "accessory", None)
        if acc:
            yield acc


def _clip(text: str, limit: int = 45) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else f"{flat[: limit - 1]}…"


class TagCreateModal(discord.ui.DesignerModal):
    def __init__(
        self,
        bot,
        guild_id: int,
        *,
        initial_name: str = "",
        refresh_browser: bool = False,
        page_index: int = 0,
    ):
        super().__init__(title="Create Tag")
        self.bot = bot
        self.guild_id = guild_id
        self.refresh_browser = refresh_browser
        self.page_index = page_index

        self.name_input = discord.ui.InputText(
            value=initial_name or None,
            placeholder="e.g. rules, verify, faq",
            max_length=MAX_TAG_NAME,
        )
        self.content_input = discord.ui.InputText(
            style=discord.InputTextStyle.paragraph,
            placeholder="Write the message this tag will send...",
            max_length=MAX_TAG_CONTENT,
        )
        self.add_item(
            discord.ui.Label("Tag Name", self.name_input, description="No spaces (use - or _)")
        )
        self.add_item(discord.ui.Label("Content", self.content_input))

    async def callback(self, interaction: discord.Interaction) -> None:
        store = get_tag_store(self.bot)
        try:
            tag = store.create(
                self.guild_id,
                self.name_input.value or "",
                self.content_input.value or "",
                interaction.user.id,
            )
        except ValueError as err:
            return await interaction.response.send_message(view=ui.err(str(err)), ephemeral=True)

        if self.refresh_browser:
            view = TagDetailView(
                self.bot,
                guild_id=self.guild_id,
                tag_name=tag.name,
                page_index=self.page_index,
                author_id=interaction.user.id,
            )
            return await interaction.response.edit_message(view=view)

        px = store.get_prefix(self.guild_id)
        hint = f" · trigger with `{px}{tag.name}`" if px else ""
        await interaction.response.send_message(
            view=ui.ok(f"Created tag `{tag.name}`{hint}"),
            ephemeral=True,
        )


class TagEditModal(discord.ui.DesignerModal):
    def __init__(
        self,
        bot,
        tag: TagRecord,
        *,
        refresh_detail: bool = False,
        page_index: int = 0,
    ):
        super().__init__(title=f"Edit Tag: {tag.name}"[:45])
        self.bot = bot
        self.tag = tag
        self.refresh_detail = refresh_detail
        self.page_index = page_index

        self.content_input = discord.ui.InputText(
            style=discord.InputTextStyle.paragraph,
            value=tag.content,
            max_length=MAX_TAG_CONTENT,
        )
        self.add_item(
            discord.ui.Label(f"Content for `{tag.name}`", self.content_input)
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        store = get_tag_store(self.bot)
        try:
            updated = store.update(
                self.tag.guild_id,
                self.tag.name,
                self.content_input.value or "",
            )
        except ValueError as err:
            return await interaction.response.send_message(view=ui.err(str(err)), ephemeral=True)

        if self.refresh_detail:
            view = TagDetailView(
                self.bot,
                guild_id=updated.guild_id,
                tag_name=updated.name,
                page_index=self.page_index,
                author_id=interaction.user.id,
            )
            return await interaction.response.edit_message(view=view)

        await interaction.response.send_message(
            view=ui.ok(f"Updated tag `{updated.name}`."),
            ephemeral=True,
        )


class TagBrowserView(ui.PersistentView):
    """Paginated Components V2 browser for server tags."""

    def build(self) -> None:
        guild_id = self.state.get("guild_id")
        store = get_tag_store(self.bot)
        tags = store.list_tags(guild_id)
        tag_prefix = store.get_prefix(guild_id)

        total_pages = max(1, math.ceil(len(tags) / TAGS_PER_PAGE))
        idx = max(0, min(int(self.state.get("page_index") or 0), total_pages - 1))
        chunk = tags[idx * TAGS_PER_PAGE : (idx + 1) * TAGS_PER_PAGE]

        px_label = f"`{tag_prefix}`" if tag_prefix else "*not set*"
        items: list[discord.ui.ViewItem] = [
            discord.ui.TextDisplay(
                f"### {emoji.get('tags')} Tags ({len(tags)})\n"
                f"-# Prefix {px_label} · Click Send or pick a tag below to edit"
            ),
            discord.ui.Separator(),
        ]

        if chunk:
            for slot, t in enumerate(chunk):
                trigger = f"{tag_prefix}{t.name}" if tag_prefix else t.name
                uses = f"{t.uses} use{'s' if t.uses != 1 else ''}"
                row_btn = discord.ui.Button(
                    label="Send",
                    emoji=emoji.obj("send"),
                    style=discord.ButtonStyle.success,
                    custom_id=f"aiko:tag:row:{slot}",
                )
                row_btn.callback = self._make_row_send(slot)
                items.append(
                    discord.ui.Section(
                        discord.ui.TextDisplay(
                            f"`{trigger}` · *{uses}*\n-# {_clip(t.content, 55)}"
                        ),
                        accessory=row_btn,
                    )
                )
        else:
            items.append(
                discord.ui.TextDisplay("*No tags yet — click **New** to create one.*")
            )
            # Register persistent slot handlers on fallback instance (guild_id=None)
            if guild_id is None:
                fallback_btns = []
                for slot in range(TAGS_PER_PAGE):
                    b = discord.ui.Button(
                        label="Send",
                        style=discord.ButtonStyle.success,
                        custom_id=f"aiko:tag:row:{slot}",
                    )
                    b.callback = self._make_row_send(slot)
                    fallback_btns.append(b)
                items.append(discord.ui.ActionRow(*fallback_btns))

        options = [
            discord.SelectOption(
                label=t.name[:100],
                value=t.name,
                description=_clip(t.content, 70),
            )
            for t in chunk
        ]
        if not options:
            options = [discord.SelectOption(label="No tags", value="__none__")]

        select = discord.ui.Select(
            placeholder="Inspect, edit, or delete a tag...",
            options=options,
            disabled=not chunk,
            custom_id="aiko:tag:pick",
        )
        prev_btn = discord.ui.Button(
            label="◀",
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:tag:prev",
            disabled=(idx <= 0),
        )
        page_btn = discord.ui.Button(
            label=f"{idx + 1} / {total_pages}",
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:tag:indicator",
            disabled=True,
        )
        next_btn = discord.ui.Button(
            label="▶",
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:tag:next",
            disabled=(idx >= total_pages - 1),
        )
        new_btn = discord.ui.Button(
            label="New",
            emoji=emoji.obj("add"),
            style=discord.ButtonStyle.success,
            custom_id="aiko:tag:new",
        )
        close_btn = discord.ui.Button(
            label="Close",
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:tag:close",
        )

        select.callback = self._on_pick
        prev_btn.callback = self._on_prev
        next_btn.callback = self._on_next
        new_btn.callback = self._on_new
        close_btn.callback = self._on_close

        items.append(discord.ui.Separator())
        items.append(discord.ui.ActionRow(select))
        items.append(discord.ui.ActionRow(prev_btn, page_btn, next_btn, new_btn, close_btn))
        self.add_item(discord.ui.Container(*items, color=ui.ACCENT))

    def _make_row_send(self, slot: int):
        async def _cb(interaction: discord.Interaction) -> None:
            if not interaction.guild_id:
                return
            store = get_tag_store(self.bot)
            tags = store.list_tags(interaction.guild_id)
            idx = self._current_page(interaction)
            chunk = tags[idx * TAGS_PER_PAGE : (idx + 1) * TAGS_PER_PAGE]
            if slot >= len(chunk):
                return await interaction.response.send_message(
                    view=ui.err("Tag list changed — refresh and try again."),
                    ephemeral=True,
                )
            tag = chunk[slot]
            store.increment_uses(tag.guild_id, tag.name)
            await interaction.response.send_message(tag.content, allowed_mentions=SAFE_MENTIONS)

        return _cb

    def _current_page(self, interaction: discord.Interaction) -> int:
        if "page_index" in self.state:
            return int(self.state["page_index"] or 0)
        if interaction.message:
            for comp in _walk_raw_components(interaction.message.components):
                if getattr(comp, "custom_id", None) == "aiko:tag:indicator":
                    label = getattr(comp, "label", "") or ""
                    if "/" in label:
                        left = label.split("/", 1)[0].strip()
                        if left.isdigit():
                            return max(0, int(left) - 1)
        return 0

    async def _on_pick(self, interaction: discord.Interaction) -> None:
        values = interaction.data.get("values", []) if interaction.data else []
        name = values[0] if values else ""
        if not name or name == "__none__":
            return await interaction.response.defer()
        view = TagDetailView(
            self.bot,
            guild_id=interaction.guild_id,
            tag_name=name,
            page_index=self._current_page(interaction),
            author_id=self.state.get("author_id"),
        )
        await interaction.response.edit_message(view=view)

    async def _on_prev(self, interaction: discord.Interaction) -> None:
        idx = max(0, self._current_page(interaction) - 1)
        await self.renew(interaction, guild_id=interaction.guild_id, page_index=idx)

    async def _on_next(self, interaction: discord.Interaction) -> None:
        idx = self._current_page(interaction) + 1
        await self.renew(interaction, guild_id=interaction.guild_id, page_index=idx)

    async def _on_new(self, interaction: discord.Interaction) -> None:
        if not interaction.guild_id:
            return
        await interaction.response.send_modal(
            TagCreateModal(
                self.bot,
                interaction.guild_id,
                refresh_browser=True,
                page_index=self._current_page(interaction),
            )
        )

    async def _on_close(self, interaction: discord.Interaction) -> None:
        owner_id = self.state.get("author_id")
        if (
            owner_id
            and interaction.user
            and interaction.user.id != owner_id
            and not (
                isinstance(interaction.user, discord.Member)
                and interaction.user.guild_permissions.manage_messages
            )
        ):
            return await interaction.response.send_message(
                view=ui.err("Only the person who opened this browser can close it."),
                ephemeral=True,
            )
        try:
            await interaction.response.defer()
            if interaction.message:
                await interaction.message.delete()
        except discord.HTTPException:
            pass


class TagDetailView(ui.PersistentView):
    """Components V2 detail & live edit view for a single tag."""

    def build(self) -> None:
        guild_id = self.state.get("guild_id")
        tag_name = self.state.get("tag_name")
        store = get_tag_store(self.bot)
        tag = store.get(guild_id, tag_name) if (guild_id and tag_name) else None
        tag_prefix = store.get_prefix(guild_id)

        if tag:
            trigger = f"`{tag_prefix}{tag.name}` · " if tag_prefix else ""
            preview = tag.content if len(tag.content) <= 1200 else f"{tag.content[:1199]}…"
            body = (
                f"### {emoji.get('tags')} `{tag.name}`\n"
                f"{preview}\n\n"
                f"-# {trigger}Author <@{tag.author_id}> · `{tag.uses}` uses · Updated <t:{tag.updated_at}:R>"
            )
        else:
            body = f"### {emoji.get('tags')} Tag\n*Tag not found.*"

        send_btn = discord.ui.Button(
            label="Send",
            emoji=emoji.obj("send"),
            style=discord.ButtonStyle.success,
            custom_id="aiko:tag:send",
            disabled=(tag is None),
        )
        edit_btn = discord.ui.Button(
            label="Edit",
            emoji=emoji.obj("edit"),
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:tag:edit",
            disabled=(tag is None),
        )
        del_btn = discord.ui.Button(
            label="Delete",
            emoji=emoji.obj("delete"),
            style=discord.ButtonStyle.danger,
            custom_id="aiko:tag:delete",
            disabled=(tag is None),
        )
        back_btn = discord.ui.Button(
            label="◀ Back",
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:tag:back",
        )
        close_btn = discord.ui.Button(
            label="✕",
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:tag:detail_close",
        )

        send_btn.callback = self._on_send
        edit_btn.callback = self._on_edit
        del_btn.callback = self._on_delete
        back_btn.callback = self._on_back
        close_btn.callback = self._on_close

        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(body),
                discord.ui.Separator(),
                discord.ui.ActionRow(send_btn, edit_btn, del_btn, back_btn, close_btn),
                color=ui.ACCENT,
            )
        )

    def _resolve_tag(self, interaction: discord.Interaction) -> TagRecord | None:
        name = self.state.get("tag_name")
        if not name and interaction.message:
            for comp in _walk_raw_components(interaction.message.components):
                content = getattr(comp, "content", None) or ""
                if content.startswith("### ") and "`" in content.splitlines()[0]:
                    first = content.splitlines()[0]
                    parts = first.split("`")
                    if len(parts) >= 3 and parts[1]:
                        name = parts[1]
                        break
        if not name or not interaction.guild_id:
            return None
        return get_tag_store(self.bot).get(interaction.guild_id, name)

    async def _on_send(self, interaction: discord.Interaction) -> None:
        tag = self._resolve_tag(interaction)
        if not tag:
            return await interaction.response.send_message(
                view=ui.err("Tag no longer exists."),
                ephemeral=True,
            )
        get_tag_store(self.bot).increment_uses(tag.guild_id, tag.name)
        await interaction.response.send_message(tag.content, allowed_mentions=SAFE_MENTIONS)

    async def _on_edit(self, interaction: discord.Interaction) -> None:
        tag = self._resolve_tag(interaction)
        if not tag or not isinstance(interaction.user, discord.Member):
            return await interaction.response.send_message(
                view=ui.err("Tag no longer exists."),
                ephemeral=True,
            )
        if not can_edit_tag(interaction.user, tag):
            return await interaction.response.send_message(
                view=ui.err("Only the tag author or staff can edit this tag."),
                ephemeral=True,
            )
        await interaction.response.send_modal(
            TagEditModal(
                self.bot,
                tag,
                refresh_detail=True,
                page_index=int(self.state.get("page_index") or 0),
            )
        )

    async def _on_delete(self, interaction: discord.Interaction) -> None:
        tag = self._resolve_tag(interaction)
        if not tag or not isinstance(interaction.user, discord.Member):
            return await interaction.response.send_message(
                view=ui.err("Tag no longer exists."),
                ephemeral=True,
            )
        if not can_edit_tag(interaction.user, tag):
            return await interaction.response.send_message(
                view=ui.err("Only the tag author or staff can delete this tag."),
                ephemeral=True,
            )
        get_tag_store(self.bot).delete(tag.guild_id, tag.name)
        view = TagBrowserView(
            self.bot,
            guild_id=interaction.guild_id,
            page_index=int(self.state.get("page_index") or 0),
            author_id=self.state.get("author_id"),
        )
        await interaction.response.edit_message(view=view)

    async def _on_back(self, interaction: discord.Interaction) -> None:
        view = TagBrowserView(
            self.bot,
            guild_id=interaction.guild_id,
            page_index=int(self.state.get("page_index") or 0),
            author_id=self.state.get("author_id"),
        )
        await interaction.response.edit_message(view=view)

    async def _on_close(self, interaction: discord.Interaction) -> None:
        try:
            await interaction.response.defer()
            if interaction.message:
                await interaction.message.delete()
        except discord.HTTPException:
            pass
