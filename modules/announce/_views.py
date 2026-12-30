import discord

from core import emoji, ui
from modules.announce._store import CardDraft, get_announce_store
from modules.utility._cards import parse_color

_COLOR_PRESETS = [
    ("Clean Dark (No Stripe)", "none"),
    ("Blurple", "5865F2"),
    ("Mint Green", "57F287"),
    ("Soft Pink", "F47FFF"),
    ("Sky Cyan", "38BDF8"),
    ("Amber Gold", "FEE75C"),
]


def build_card_containers(draft: CardDraft) -> list[discord.ui.Container]:
    """Build 1 or 2 clean Niko-style CV2 Containers from a CardDraft."""
    valid_imgs = [u for u in draft.image_urls if u.startswith(("http://", "https://"))][:4]
    valid_links = [(lbl[:80], url) for lbl, url in draft.links if url.startswith(("http://", "https://"))][:5]

    hero_title = f"# {draft.title.strip()}" if draft.title.strip() else ""
    hero_sub = draft.subtitle.strip()
    body_md = draft.body.strip()[:2400]
    sec_head = draft.section_heading.strip()

    # If user provided both a Hero intro AND a Section body -> split into 2 stacked Niko-style containers!
    split_two = bool(hero_title and (hero_sub or sec_head) and body_md)

    if split_two:
        hero_md = f"{hero_title}\n{hero_sub}".strip()
        hero_items: list[discord.ui.ViewItem] = []
        used_first_link = False
        if draft.thumbnail_url.startswith(("http://", "https://")):
            hero_items.append(
                discord.ui.Section(
                    discord.ui.TextDisplay(hero_md),
                    accessory=discord.ui.Thumbnail(draft.thumbnail_url),
                )
            )
        elif valid_links:
            lbl, url = valid_links[0]
            used_first_link = True
            hero_items.append(
                discord.ui.Section(
                    discord.ui.TextDisplay(hero_md),
                    accessory=discord.ui.Button(label=lbl, style=discord.ButtonStyle.link, url=url),
                )
            )
        else:
            hero_items.append(discord.ui.TextDisplay(hero_md))

        hero_c = discord.ui.Container(*hero_items, color=draft.color, spoiler=draft.spoiler)

        body_items: list[discord.ui.ViewItem] = []
        if sec_head:
            head_txt = f"## {sec_head}" + (f"\n-# {draft.footer.strip()[:160]}" if draft.footer.strip() else "")
            body_items.append(discord.ui.TextDisplay(head_txt))
            body_items.append(discord.ui.Separator(divider=True, spacing=discord.SeparatorSpacingSize.large))
        body_items.append(discord.ui.TextDisplay(body_md))
        if valid_imgs:
            body_items.append(discord.ui.MediaGallery(*(discord.MediaGalleryItem(u) for u in valid_imgs)))
        rem_links = valid_links[1:] if used_first_link else valid_links
        if rem_links:
            body_items.append(
                discord.ui.ActionRow(
                    *(discord.ui.Button(label=lbl, style=discord.ButtonStyle.link, url=url) for lbl, url in rem_links)
                )
            )
        if not sec_head and draft.footer.strip():
            body_items.append(discord.ui.TextDisplay(f"-# {draft.footer.strip()[:180]}"))

        body_c = discord.ui.Container(*body_items, color=draft.color, spoiler=draft.spoiler)
        return [hero_c, body_c]

    # Single clean container fallback
    items: list[discord.ui.ViewItem] = []
    top_md = "\n".join(p for p in (hero_title, hero_sub) if p)
    if draft.thumbnail_url.startswith(("http://", "https://")):
        items.append(
            discord.ui.Section(
                discord.ui.TextDisplay(top_md or body_md or "*empty card*"),
                accessory=discord.ui.Thumbnail(draft.thumbnail_url),
            )
        )
        if top_md and body_md:
            items.append(discord.ui.Separator(divider=True, spacing=discord.SeparatorSpacingSize.large))
            items.append(discord.ui.TextDisplay(body_md))
    else:
        if top_md:
            items.append(discord.ui.TextDisplay(top_md))
        if top_md and body_md:
            items.append(discord.ui.Separator(divider=True, spacing=discord.SeparatorSpacingSize.large))
        if body_md:
            items.append(discord.ui.TextDisplay(body_md))
        if not items:
            items.append(discord.ui.TextDisplay("*empty card*"))

    if valid_imgs:
        items.append(discord.ui.MediaGallery(*(discord.MediaGalleryItem(u) for u in valid_imgs)))
    if valid_links:
        items.append(
            discord.ui.ActionRow(
                *(discord.ui.Button(label=lbl, style=discord.ButtonStyle.link, url=url) for lbl, url in valid_links)
            )
        )
    if draft.footer.strip():
        items.append(discord.ui.TextDisplay(f"-# {draft.footer.strip()[:180]}"))

    return [discord.ui.Container(*items, color=draft.color, spoiler=draft.spoiler)]


def build_card_container(draft: CardDraft) -> discord.ui.Container:
    """Backwards-compatible single-container accessor (returns first container)."""
    return build_card_containers(draft)[0]


class ContentModal(discord.ui.DesignerModal):
    def __init__(self, studio: "AnnounceStudioView"):
        self.studio = studio
        d = studio.draft
        cur_hex = f"{d.color:06X}" if d.color is not None else "none"

        self.title_in = discord.ui.InputText(value=d.title, max_length=120, required=False)
        self.sub_in = discord.ui.InputText(
            placeholder="Hero intro paragraph (enables 2-container split when set)",
            value=d.subtitle,
            max_length=400,
            required=False,
        )
        self.sec_in = discord.ui.InputText(
            placeholder="Second container heading e.g. Rules, Info, Links",
            value=d.section_heading,
            max_length=100,
            required=False,
        )
        self.body_in = discord.ui.InputText(
            style=discord.InputTextStyle.paragraph,
            value=d.body,
            max_length=2400,
        )
        self.color_preset = discord.ui.RadioGroup(
            options=[
                discord.RadioGroupOption(label=name, value=hx, default=(cur_hex == hx))
                for name, hx in _COLOR_PRESETS
            ],
            required=False,
        )

        super().__init__(
            discord.ui.Label("Hero Title (# Heading)", self.title_in),
            discord.ui.Label("Hero Intro Paragraph", self.sub_in),
            discord.ui.Label("Body Card Heading (## Heading)", self.sec_in),
            discord.ui.Label("Body Content (Markdown & > quotes)", self.body_in),
            discord.ui.Label("Card Accent Style", self.color_preset),
            title="Edit CV2 Card Content",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        d = self.studio.draft
        d.title = (self.title_in.value or "").strip()
        d.subtitle = (self.sub_in.value or "").strip()
        d.section_heading = (self.sec_in.value or "").strip()
        d.body = (self.body_in.value or "").strip()
        if self.color_preset.value:
            d.color = None if self.color_preset.value == "none" else int(self.color_preset.value, 16)
        await self.studio.refresh(interaction)


class MediaLinksModal(discord.ui.DesignerModal):
    def __init__(self, studio: "AnnounceStudioView"):
        self.studio = studio
        d = studio.draft

        self.thumb_in = discord.ui.InputText(
            placeholder="https://... (top-right Section Thumbnail)",
            value=d.thumbnail_url,
            max_length=300,
            required=False,
        )
        self.upload_in = discord.ui.FileUpload(min_values=0, max_values=4, required=False)
        self.links_in = discord.ui.InputText(
            style=discord.InputTextStyle.paragraph,
            placeholder="Label | https://example.com (1st link sits in Hero header!)",
            value="\n".join(f"{lbl} | {url}" for lbl, url in d.links),
            max_length=600,
            required=False,
        )
        self.footer_in = discord.ui.InputText(
            placeholder="Subtle muted subtitle/footer e.g. Last updated Dec 2026",
            value=d.footer,
            max_length=160,
            required=False,
        )
        self.hex_in = discord.ui.InputText(
            placeholder="Optional custom #HEX stripe (leave blank to keep preset)",
            max_length=16,
            required=False,
        )

        super().__init__(
            discord.ui.Label("Thumbnail URL", self.thumb_in),
            discord.ui.Label("Upload Gallery Images", self.upload_in, description="Added to MediaGallery"),
            discord.ui.Label("Link Buttons (Label | URL)", self.links_in),
            discord.ui.Label("Subtle Subtitle / Footer", self.footer_in),
            discord.ui.Label("Custom Hex Override", self.hex_in),
            title="Media, Links & Footer",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        d = self.studio.draft
        d.thumbnail_url = (self.thumb_in.value or "").strip()
        d.footer = (self.footer_in.value or "").strip()
        if self.upload_in.values:
            d.image_urls = [att.url for att in self.upload_in.values[:4]]

        links: list[tuple[str, str]] = []
        for line in (self.links_in.value or "").splitlines():
            if "|" in line:
                lbl, url = line.split("|", 1)
                lbl, url = lbl.strip(), url.strip()
                if lbl and url.startswith(("http://", "https://")):
                    links.append((lbl[:80], url))
        d.links = links[:5]

        raw_hex = (self.hex_in.value or "").strip()
        if raw_hex:
            try:
                d.color = parse_color(raw_hex)
            except ValueError as err:
                return await interaction.response.send_message(view=ui.err(str(err)), ephemeral=True)

        await self.studio.refresh(interaction)


class SaveTemplateModal(discord.ui.DesignerModal):
    def __init__(self, studio: "AnnounceStudioView"):
        self.studio = studio
        self.name_in = discord.ui.InputText(placeholder="e.g. rules, welcome-info, changelog", max_length=40)
        super().__init__(discord.ui.Label("Template Name", self.name_in), title="Save Card Template")

    async def callback(self, interaction: discord.Interaction) -> None:
        if not interaction.guild_id:
            return
        try:
            saved = get_announce_store(self.studio.bot).save_template(
                interaction.guild_id, self.name_in.value or "", self.studio.draft
            )
        except ValueError as err:
            return await interaction.response.send_message(view=ui.err(str(err)), ephemeral=True)
        await self.studio.refresh(interaction, status_note=f"Saved template `{saved}`.")


class EditExistingModal(discord.ui.DesignerModal):
    def __init__(self, studio: "AnnounceStudioView"):
        self.studio = studio
        self.msg_id_in = discord.ui.InputText(placeholder="Message ID of an Aiko card in the destination channel", max_length=25)
        super().__init__(discord.ui.Label("Message ID to Overwrite", self.msg_id_in), title="Edit Existing CV2 Card")

    async def callback(self, interaction: discord.Interaction) -> None:
        raw = (self.msg_id_in.value or "").strip()
        if not raw.isdigit():
            return await interaction.response.send_message(view=ui.err("Provide a numeric message ID."), ephemeral=True)
        ch = interaction.guild.get_channel(self.studio.target_channel_id) if interaction.guild else None
        if not isinstance(ch, (discord.TextChannel, discord.Thread)):
            return await interaction.response.send_message(view=ui.err("Pick a valid destination channel first."), ephemeral=True)
        try:
            msg = await ch.fetch_message(int(raw))
            await msg.edit(view=discord.ui.DesignerView(*build_card_containers(self.studio.draft)))
        except discord.HTTPException as err:
            return await interaction.response.send_message(
                view=ui.err(f"Couldn't edit message (`{err.status}` — must be sent by Aiko in {ch.mention})."),
                ephemeral=True,
            )
        await interaction.response.send_message(view=ui.ok(f"Updated message `{raw}` in {ch.mention}."), ephemeral=True)


class AnnounceStudioView(discord.ui.DesignerView):
    """Live-preview multi-container Niko-style Components V2 Card Studio."""

    def __init__(
        self,
        bot,
        *,
        owner_id: int,
        guild_id: int,
        target_channel_id: int,
        draft: CardDraft | None = None,
        status_note: str = "",
    ):
        super().__init__(timeout=900)
        self.bot = bot
        self.owner_id = owner_id
        self.guild_id = guild_id
        self.target_channel_id = target_channel_id
        self.draft = draft or CardDraft()
        self.status_note = status_note
        self._build()

    def _build(self) -> None:
        self.clear_items()
        # Live Preview (1 or 2 clean dark containers)
        for c in build_card_containers(self.draft):
            self.add_item(c)

        # Control Deck Container
        ch_sel = discord.ui.ChannelSelect(
            placeholder="Pick Destination Channel...",
            channel_types=[discord.ChannelType.text, discord.ChannelType.news],
        )
        ch_sel.callback = self._on_channel

        edit_btn = discord.ui.Button(label="Edit Content", emoji=emoji.obj("edit"), style=discord.ButtonStyle.secondary)
        edit_btn.callback = self._on_edit

        media_btn = discord.ui.Button(label="Media & Links", emoji=emoji.obj("media"), style=discord.ButtonStyle.secondary)
        media_btn.callback = self._on_media

        save_btn = discord.ui.Button(label="Save Preset", emoji=emoji.obj("bookmark"), style=discord.ButtonStyle.secondary)
        save_btn.callback = self._on_save

        overwrite_btn = discord.ui.Button(label="Edit Msg ID", emoji=emoji.obj("code"), style=discord.ButtonStyle.secondary)
        overwrite_btn.callback = self._on_overwrite

        send_btn = discord.ui.Button(label="Publish Card", emoji=emoji.obj("send"), style=discord.ButtonStyle.success)
        send_btn.callback = self._on_send

        deck: list[discord.ui.ViewItem] = [
            discord.ui.Section(
                discord.ui.TextDisplay(
                    f"## CV2 Card Studio\n"
                    f"-# Destination <#{self.target_channel_id}>"
                    + (f" · *{self.status_note}*" if self.status_note else "")
                ),
                accessory=send_btn,
            ),
            discord.ui.ActionRow(ch_sel),
        ]

        templates = get_announce_store(self.bot).list_templates(self.guild_id)
        if templates:
            tpl_sel = discord.ui.Select(
                placeholder="Load saved template...",
                options=[discord.SelectOption(label=t, value=t) for t in templates[:25]],
            )
            tpl_sel.callback = self._on_load_template
            deck.append(discord.ui.ActionRow(tpl_sel))

        deck.append(discord.ui.ActionRow(edit_btn, media_btn, save_btn, overwrite_btn))
        self.add_item(discord.ui.Container(*deck, color=None))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(view=ui.err("Only the person who opened this studio can edit it."), ephemeral=True)
            return False
        return True

    async def refresh(self, interaction: discord.Interaction, *, status_note: str = "") -> None:
        self.status_note = status_note
        self._build()
        await interaction.response.edit_message(view=self)

    async def _on_channel(self, interaction: discord.Interaction) -> None:
        vals = interaction.data.get("values") or []
        if vals:
            self.target_channel_id = int(vals[0])
            await self.refresh(interaction, status_note=f"Destination set to <#{self.target_channel_id}>.")

    async def _on_edit(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(ContentModal(self))

    async def _on_media(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(MediaLinksModal(self))

    async def _on_save(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(SaveTemplateModal(self))

    async def _on_overwrite(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(EditExistingModal(self))

    async def _on_load_template(self, interaction: discord.Interaction) -> None:
        vals = interaction.data.get("values") or []
        if not vals:
            return
        loaded = get_announce_store(self.bot).load_template(self.guild_id, vals[0])
        if loaded:
            self.draft = loaded
            await self.refresh(interaction, status_note=f"Loaded `{vals[0]}`.")

    async def _on_send(self, interaction: discord.Interaction) -> None:
        ch = interaction.guild.get_channel(self.target_channel_id) if interaction.guild else None
        if not isinstance(ch, (discord.TextChannel, discord.Thread)):
            return await interaction.response.send_message(view=ui.err("Destination channel is unavailable."), ephemeral=True)
        try:
            msg = await ch.send(view=discord.ui.DesignerView(*build_card_containers(self.draft)))
        except discord.HTTPException as err:
            return await interaction.response.send_message(view=ui.err(f"Publish failed (`{err.status}`)."), ephemeral=True)
        jump = discord.ui.Button(label="Jump to Post", style=discord.ButtonStyle.link, url=msg.jump_url)
        await interaction.response.send_message(
            view=ui.card(f"{emoji.get('ok')} Published", f"Sent card to {ch.mention} (`{msg.id}`).", color=ui.GREEN, actions=[jump]),
            ephemeral=True,
        )
