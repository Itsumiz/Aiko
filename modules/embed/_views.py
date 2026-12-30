import io
from datetime import UTC, datetime

import discord

from core import emoji, ui
from modules.embed._store import (
    MAX_AUTHOR,
    MAX_CONTENT,
    MAX_DESCRIPTION,
    MAX_FIELD_NAME,
    MAX_FIELD_VALUE,
    MAX_FIELDS,
    MAX_FOOTER,
    MAX_IMPORT_BYTES,
    MAX_NAME_LENGTH,
    MAX_TITLE,
    MAX_TOTAL_EMBED_CHARS,
    MAX_URL_LENGTH,
    STARTER_TEMPLATES,
    VARIABLE_DOCS,
    EmbedDraft,
    EmbedField,
    StudioSession,
    apply_variables_to_draft,
    export_embed_json,
    get_embed_sessions,
    get_embed_store,
    get_starter_template,
    import_embed_json,
    is_http_url,
    parse_color_value,
    parse_message_link,
    validate_embed_draft,
    validate_http_url,
)

COLOR_PRESETS: tuple[tuple[str, str], ...] = (
    ("Blurple (#5865F2)", "5865F2"),
    ("Mint Green (#57F287)", "57F287"),
    ("Gold (#FEE75C)", "FEE75C"),
    ("Coral Red (#ED4245)", "ED4245"),
    ("Sky Cyan (#38BDF8)", "38BDF8"),
    ("Rose Pink (#F47FFF)", "F47FFF"),
)

_MODE_LABELS: dict[str, str] = {
    "classic": "Classic Embed",
    "cv2": "CV2 Layout",
}


# ── Classic & CV2 Renderers ──────────────────────────────────────────────────


def build_classic_payload(
    draft: EmbedDraft,
    *,
    user=None,
    guild=None,
    channel=None,
    now: datetime | None = None,
) -> tuple[str | None, discord.Embed | None]:
    """Render an EmbedDraft into a real Discord (content, discord.Embed) pair."""
    rendered = apply_variables_to_draft(draft, user=user, guild=guild, channel=channel, now=now)
    content = rendered.content if rendered.content.strip() else None

    if not rendered.has_embed_body():
        return content, None

    ts = (now or datetime.now(UTC)) if rendered.timestamp else None
    if ts is not None and ts.tzinfo is None:
        ts = ts.replace(tzinfo=UTC)

    embed = discord.Embed(
        title=rendered.title or None,
        description=rendered.description or None,
        color=discord.Color(int(rendered.color) & 0xFFFFFF),
        timestamp=ts,
    )
    if rendered.author_name:
        embed.set_author(
            name=rendered.author_name,
            icon_url=rendered.author_icon_url if is_http_url(rendered.author_icon_url) else None,
        )
    if rendered.footer_text:
        embed.set_footer(
            text=rendered.footer_text,
            icon_url=rendered.footer_icon_url if is_http_url(rendered.footer_icon_url) else None,
        )
    if is_http_url(rendered.thumbnail_url):
        embed.set_thumbnail(url=rendered.thumbnail_url)
    if is_http_url(rendered.image_url):
        embed.set_image(url=rendered.image_url)
    for f in rendered.fields[:MAX_FIELDS]:
        embed.add_field(name=f.name, value=f.value, inline=f.inline)

    return content, embed


def _trim_to_budget(text: str, remaining: int) -> tuple[str, int, bool]:
    if not text:
        return "", remaining, False
    if remaining <= 0:
        return "", 0, True
    if len(text) <= remaining:
        return text, remaining - len(text), False
    if remaining <= 1:
        return "…", 0, True
    return text[: remaining - 1].rstrip() + "…", 0, True


def build_cv2_container(
    draft: EmbedDraft,
    *,
    user=None,
    guild=None,
    channel=None,
    now: datetime | None = None,
    char_budget: int = 3850,
) -> tuple[str | None, discord.ui.Container, bool]:
    """Render an EmbedDraft into a real Components V2 (plain_content, Container, was_trimmed) tuple.

    Uses TextDisplay, Section+Thumbnail, Separator, and MediaGallery while strictly staying
    well under Discord's 40-component and 4,000-character CV2 limits even with 25 fields.
    """
    rendered = apply_variables_to_draft(draft, user=user, guild=guild, channel=channel, now=now)
    remaining = max(200, int(char_budget))
    trimmed = False

    plain_content: str | None = None
    if rendered.content.strip():
        plain_content, remaining, did_trim = _trim_to_budget(rendered.content.strip(), min(remaining, 1200))
        trimmed = trimmed or did_trim

    items: list[discord.ui.ViewItem] = []

    # Build header block (author + title + description)
    head_parts: list[str] = []
    if rendered.author_name.strip():
        head_parts.append(f"-# **{rendered.author_name.strip()}**")
    if rendered.title.strip():
        head_parts.append(f"### {rendered.title.strip()}")
    if rendered.description.strip():
        head_parts.append(rendered.description.strip())

    has_thumb = is_http_url(rendered.thumbnail_url)
    has_header_block = bool(head_parts)

    if has_thumb:
        raw_top = "\n".join(head_parts) if head_parts else "*Empty panel*"
        top_md, remaining, did_trim = _trim_to_budget(raw_top, max(remaining - 200, 100))
        trimmed = trimmed or did_trim
        items.append(
            discord.ui.Section(
                discord.ui.TextDisplay(top_md or "*Empty panel*"),
                accessory=discord.ui.Thumbnail(rendered.thumbnail_url),
            )
        )
    elif has_header_block:
        # Keep author+title visually separated from long descriptions
        top_title_parts = [p for p in (head_parts[:2] if rendered.author_name.strip() and rendered.title.strip() else head_parts[:1])]
        rest_parts = head_parts[len(top_title_parts):]

        top_md, remaining, did_trim = _trim_to_budget("\n".join(top_title_parts), remaining)
        trimmed = trimmed or did_trim
        if top_md:
            items.append(discord.ui.TextDisplay(top_md))
        if rest_parts:
            body_md, remaining, did_trim = _trim_to_budget("\n".join(rest_parts), remaining)
            trimmed = trimmed or did_trim
            if body_md:
                items.append(discord.ui.TextDisplay(body_md))

    # Fields (grouped cleanly into <=2 TextDisplay blocks so 25 fields never blow the 40-node cap)
    if rendered.fields:
        if items:
            items.append(discord.ui.Separator())
        field_blocks: list[str] = []
        for f in rendered.fields[:MAX_FIELDS]:
            inline_tag = " · *inline*" if f.inline else ""
            field_blocks.append(f"**{f.name}**{inline_tag}\n{f.value}")

        # Split into at most 2 chunks (~1400 chars each) so Discord's per-TextDisplay and total limits hold
        chunks: list[str] = []
        cur_chunk: list[str] = []
        cur_len = 0
        for blk in field_blocks:
            sep_len = 2 if cur_chunk else 0
            if cur_chunk and (cur_len + sep_len + len(blk) > 1400) and len(chunks) < 1:
                chunks.append("\n\n".join(cur_chunk))
                cur_chunk = [blk]
                cur_len = len(blk)
            else:
                cur_chunk.append(blk)
                cur_len += sep_len + len(blk)
        if cur_chunk:
            chunks.append("\n\n".join(cur_chunk))

        for ch_txt in chunks:
            fitted, remaining, did_trim = _trim_to_budget(ch_txt, remaining)
            trimmed = trimmed or did_trim
            if fitted:
                items.append(discord.ui.TextDisplay(fitted))

    # Main Image via MediaGallery
    if is_http_url(rendered.image_url):
        items.append(discord.ui.MediaGallery(discord.MediaGalleryItem(rendered.image_url)))

    # Footer + Timestamp
    footer_bits: list[str] = []
    if rendered.footer_text.strip():
        footer_bits.append(rendered.footer_text.strip())
    if rendered.timestamp:
        ts = now or datetime.now(UTC)
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=UTC)
        footer_bits.append(f"<t:{int(ts.timestamp())}:f>")

    if footer_bits:
        raw_footer = "-# " + " · ".join(footer_bits)
        # Always reserve room for footer if possible
        foot_budget = max(remaining, 120) if remaining < 120 else remaining
        foot_md, remaining, did_trim = _trim_to_budget(raw_footer, foot_budget)
        trimmed = trimmed or did_trim
        if foot_md:
            items.append(discord.ui.TextDisplay(foot_md))

    if not items:
        items.append(discord.ui.TextDisplay("*Empty panel — click **Text & Color** to begin.*"))

    container = discord.ui.Container(*items, color=int(rendered.color) & 0xFFFFFF)
    return plain_content, container, trimmed


def build_cv2_view(
    draft: EmbedDraft,
    *,
    user=None,
    guild=None,
    channel=None,
    now: datetime | None = None,
) -> discord.ui.DesignerView:
    """Build a standalone Components V2 DesignerView ready to send or edit in a channel."""
    plain_content, container, _ = build_cv2_container(
        draft,
        user=user,
        guild=guild,
        channel=channel,
        now=now,
        char_budget=3850,
    )
    items: list[discord.ui.ViewItem] = []
    if plain_content:
        items.append(discord.ui.TextDisplay(plain_content))
    items.append(container)
    return discord.ui.DesignerView(*items)


async def send_embed_to_channel(
    channel,
    draft: EmbedDraft,
    *,
    user=None,
    guild=None,
    now: datetime | None = None,
) -> discord.Message:
    """Validate and publish an EmbedDraft (classic or CV2) to a channel."""
    errors = validate_embed_draft(draft)
    if errors:
        raise ValueError(" ".join(errors))
    if draft.render_mode == "cv2":
        view = build_cv2_view(draft, user=user, guild=guild, channel=channel, now=now)
        return await channel.send(view=view)
    content, embed = build_classic_payload(draft, user=user, guild=guild, channel=channel, now=now)
    kwargs: dict = {}
    if content:
        kwargs["content"] = content
    if embed is not None:
        kwargs["embed"] = embed
    return await channel.send(**kwargs)


async def edit_existing_message(
    message: discord.Message,
    draft: EmbedDraft,
    *,
    user=None,
    guild=None,
    channel=None,
    now: datetime | None = None,
) -> discord.Message:
    """Validate and update an existing bot-sent message in-place."""
    errors = validate_embed_draft(draft)
    if errors:
        raise ValueError(" ".join(errors))
    ch = channel or getattr(message, "channel", None)
    if draft.render_mode == "cv2":
        view = build_cv2_view(draft, user=user, guild=guild, channel=ch, now=now)
        return await message.edit(view=view)
    content, embed = build_classic_payload(draft, user=user, guild=guild, channel=ch, now=now)
    return await message.edit(
        content=content or "",
        embeds=[embed] if embed is not None else [],
    )


def draft_from_discord_message(msg: discord.Message) -> EmbedDraft:
    """Best-effort reconstruct an EmbedDraft from an existing Discord message (fallback for unindexed links)."""
    embeds = getattr(msg, "embeds", None) or []
    content = getattr(msg, "content", None) or ""
    if embeds:
        emb = embeds[0]
        fields = [
            EmbedField(name=str(f.name or ""), value=str(f.value or ""), inline=bool(f.inline))
            for f in (getattr(emb, "fields", None) or [])[:MAX_FIELDS]
        ]
        author = getattr(emb, "author", None)
        footer = getattr(emb, "footer", None)
        thumb = getattr(emb, "thumbnail", None)
        img = getattr(emb, "image", None)
        color_obj = getattr(emb, "color", None)
        color_val = getattr(color_obj, "value", 0x5865F2) if color_obj is not None else 0x5865F2
        return EmbedDraft(
            content=content,
            title=str(getattr(emb, "title", None) or ""),
            description=str(getattr(emb, "description", None) or ""),
            color=color_val if color_val else 0x5865F2,
            author_name=str(getattr(author, "name", None) or "") if author else "",
            author_icon_url=str(getattr(author, "icon_url", None) or "") if author else "",
            footer_text=str(getattr(footer, "text", None) or "") if footer else "",
            footer_icon_url=str(getattr(footer, "icon_url", None) or "") if footer else "",
            thumbnail_url=str(getattr(thumb, "url", None) or "") if thumb else "",
            image_url=str(getattr(img, "url", None) or "") if img else "",
            timestamp=bool(getattr(emb, "timestamp", None)),
            fields=fields,
            render_mode="classic",
        )

    # Check for CV2 components
    flags = getattr(msg, "flags", None)
    is_v2 = bool(getattr(flags, "is_components_v2", False))
    if is_v2:
        texts: list[str] = []

        def _walk(comps):
            for c in comps or ():
                txt = getattr(c, "content", None)
                if isinstance(txt, str) and txt.strip():
                    texts.append(txt.strip())
                for attr in ("children", "components", "items"):
                    sub = getattr(c, attr, None)
                    if sub:
                        _walk(sub)

        _walk(getattr(msg, "components", None))
        title = ""
        desc_parts: list[str] = []
        for t in texts:
            if not title and t.startswith("### "):
                first, *rest = t.splitlines()
                title = first.removeprefix("### ").strip()[:MAX_TITLE]
                if rest:
                    desc_parts.append("\n".join(rest))
            else:
                desc_parts.append(t)
        return EmbedDraft(
            title=title or "Imported CV2 Message",
            description="\n\n".join(desc_parts)[:MAX_DESCRIPTION],
            render_mode="cv2",
        )

    return EmbedDraft(
        content=content[:MAX_CONTENT],
        title="",
        description="" if content else "Edit this message using the controls below.",
        render_mode="classic",
    )


def build_export_payload(draft: EmbedDraft, *, name: str = "embed") -> tuple[discord.ui.DesignerView, discord.File]:
    """Build a CV2 card + downloadable .json file attachment for exporting an embed."""
    safe_slug = "".join(ch if ch.isalnum() or ch in ("-", "_") else "-" for ch in (name or "embed").lower()).strip("-") or "embed"
    filename = f"{safe_slug[:40]}.json"
    raw = export_embed_json(draft, name=name).encode("utf-8")
    file = discord.File(io.BytesIO(raw), filename=filename)
    mode_lbl = _MODE_LABELS.get(draft.render_mode, draft.render_mode)
    view = discord.ui.DesignerView(
        discord.ui.Container(
            discord.ui.TextDisplay(
                f"### {emoji.get('export')} Embed Export · {name or draft.title or 'Draft'}\n"
                f"**Mode** `{mode_lbl}` · **Fields** `{len(draft.fields)}` · Discohook & Aiko compatible JSON.\n"
                "-# Re-import anytime via `/embed import` or Studio → **More...** → **Import JSON**."
            ),
            discord.ui.File(f"attachment://{filename}"),
            color=ui.GREEN,
        )
    )
    return view, file


def build_variables_guide_view() -> discord.ui.DesignerView:
    """Build an ephemeral guide card documenting all supported variables."""
    lines = [f"• `{var}` — {desc}" for var, desc in VARIABLE_DOCS]
    lines.append(
        "\n-# Variables are substituted live when previewed and when sent. "
        "Any unknown `{variable}` stays literal untouched."
    )
    return discord.ui.DesignerView(
        discord.ui.Container(
            discord.ui.TextDisplay(
                f"### {emoji.get('help')} Dynamic Variables\n" + "\n".join(lines)
            ),
            color=ui.ACCENT,
        )
    )


# ── Modals (All <= 5 Items, Plain Human Labels) ──────────────────────────────


class TextColorModal(discord.ui.DesignerModal):
    def __init__(self, studio: "_StudioController"):
        self.studio = studio
        d = studio.session.draft
        cur_hex = f"{int(d.color) & 0xFFFFFF:06X}"
        preset_hexes = {hx for _, hx in COLOR_PRESETS}
        self._initial_hex = f"#{cur_hex}" if cur_hex not in preset_hexes else ""

        self.content_in = discord.ui.InputText(
            style=discord.InputTextStyle.paragraph,
            placeholder="Optional normal message text above the embed (e.g. Welcome {user}!)",
            value=d.content,
            max_length=MAX_CONTENT,
            required=False,
        )
        self.title_in = discord.ui.InputText(
            placeholder="Panel title (supports {server}, {date}, ...)",
            value=d.title,
            max_length=MAX_TITLE,
            required=False,
        )
        self.desc_in = discord.ui.InputText(
            style=discord.InputTextStyle.paragraph,
            placeholder="Main body text (Markdown & {variables} supported)",
            value=d.description[:4000],
            max_length=4000,
            required=False,
        )
        self.color_preset = discord.ui.RadioGroup(
            options=[
                discord.RadioGroupOption(label=label, value=hx, default=(cur_hex == hx))
                for label, hx in COLOR_PRESETS
            ],
            required=False,
        )
        self.hex_in = discord.ui.InputText(
            placeholder="Optional custom hex e.g. #FF77AA",
            value=self._initial_hex,
            max_length=32,
            required=False,
        )

        super().__init__(
            discord.ui.Label("Plain Text Above Embed", self.content_in),
            discord.ui.Label("Title", self.title_in),
            discord.ui.Label("Description", self.desc_in),
            discord.ui.Label("Accent Color Preset", self.color_preset),
            discord.ui.Label("Custom Hex Color", self.hex_in),
            title="Edit Text & Color",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        raw_hex = (self.hex_in.value or "").strip()
        preset = self.color_preset.value
        try:
            if raw_hex and (raw_hex != self._initial_hex or not preset):
                color = parse_color_value(raw_hex)
            elif preset:
                color = int(preset, 16)
            elif raw_hex:
                color = parse_color_value(raw_hex)
            else:
                color = self.studio.session.draft.color
        except ValueError as exc:
            return await interaction.response.send_message(view=ui.err(str(exc)), ephemeral=True)

        candidate = self.studio.session.draft.clone()
        candidate.content = (self.content_in.value or "").strip()
        candidate.title = (self.title_in.value or "").strip()
        candidate.description = (self.desc_in.value or "").strip()
        candidate.color = color

        errors = validate_embed_draft(candidate)
        if errors:
            return await interaction.response.send_message(view=ui.err(" ".join(errors)), ephemeral=True)

        self.studio.session.push_undo()
        self.studio.session.draft = candidate
        await self.studio.refresh(interaction, status_note="Updated text & color.")


class AuthorFooterModal(discord.ui.DesignerModal):
    def __init__(self, studio: "_StudioController"):
        self.studio = studio
        d = studio.session.draft

        self.author_name_in = discord.ui.InputText(
            placeholder="Small label above the title (leave blank to clear)",
            value=d.author_name,
            max_length=MAX_AUTHOR,
            required=False,
        )
        self.author_icon_in = discord.ui.InputText(
            placeholder="https://... (optional icon next to author name)",
            value=d.author_icon_url,
            max_length=MAX_URL_LENGTH,
            required=False,
        )
        self.footer_text_in = discord.ui.InputText(
            placeholder="Small note at the bottom (e.g. {server} · {date})",
            value=d.footer_text,
            max_length=MAX_FOOTER,
            required=False,
        )
        self.footer_icon_in = discord.ui.InputText(
            placeholder="https://... (optional icon next to footer)",
            value=d.footer_icon_url,
            max_length=MAX_URL_LENGTH,
            required=False,
        )
        self.timestamp_in = discord.ui.Checkbox(default=d.timestamp)

        super().__init__(
            discord.ui.Label("Author Name", self.author_name_in),
            discord.ui.Label("Author Icon URL", self.author_icon_in),
            discord.ui.Label("Footer Text", self.footer_text_in),
            discord.ui.Label("Footer Icon URL", self.footer_icon_in),
            discord.ui.Label("Show Timestamp", self.timestamp_in),
            title="Edit Author, Footer & Timestamp",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        try:
            author_icon = validate_http_url(self.author_icon_in.value, field_name="Author icon URL")
            footer_icon = validate_http_url(self.footer_icon_in.value, field_name="Footer icon URL")
        except ValueError as exc:
            return await interaction.response.send_message(view=ui.err(str(exc)), ephemeral=True)

        candidate = self.studio.session.draft.clone()
        candidate.author_name = (self.author_name_in.value or "").strip()
        candidate.author_icon_url = author_icon
        candidate.footer_text = (self.footer_text_in.value or "").strip()
        candidate.footer_icon_url = footer_icon
        candidate.timestamp = bool(self.timestamp_in.value)

        errors = validate_embed_draft(candidate)
        if errors:
            return await interaction.response.send_message(view=ui.err(" ".join(errors)), ephemeral=True)

        self.studio.session.push_undo()
        self.studio.session.draft = candidate
        await self.studio.refresh(interaction, status_note="Updated author, footer & timestamp.")


class MediaModal(discord.ui.DesignerModal):
    def __init__(self, studio: "_StudioController"):
        self.studio = studio
        d = studio.session.draft

        self.thumb_url_in = discord.ui.InputText(
            placeholder="https://... (leave blank to clear)",
            value=d.thumbnail_url,
            max_length=MAX_URL_LENGTH,
            required=False,
        )
        self.thumb_up = discord.ui.FileUpload(min_values=0, max_values=1, required=False)
        self.image_url_in = discord.ui.InputText(
            placeholder="https://... (leave blank to clear)",
            value=d.image_url,
            max_length=MAX_URL_LENGTH,
            required=False,
        )
        self.image_up = discord.ui.FileUpload(min_values=0, max_values=1, required=False)

        super().__init__(
            discord.ui.Label("Thumbnail URL (top-right)", self.thumb_url_in),
            discord.ui.Label("Or Upload Thumbnail", self.thumb_up),
            discord.ui.Label("Main Image URL (banner)", self.image_url_in),
            discord.ui.Label("Or Upload Main Image", self.image_up),
            title="Edit Thumbnail & Image",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        raw_thumb = (self.thumb_url_in.value or "").strip()
        raw_image = (self.image_url_in.value or "").strip()

        if self.thumb_up.values:
            att = self.thumb_up.values[0]
            ctype = getattr(att, "content_type", None) or ""
            if ctype and not ctype.lower().startswith("image/"):
                return await interaction.response.send_message(
                    view=ui.err("Uploaded thumbnail must be an image file."),
                    ephemeral=True,
                )
            raw_thumb = getattr(att, "url", "") or ""

        if self.image_up.values:
            att = self.image_up.values[0]
            ctype = getattr(att, "content_type", None) or ""
            if ctype and not ctype.lower().startswith("image/"):
                return await interaction.response.send_message(
                    view=ui.err("Uploaded main image must be an image file."),
                    ephemeral=True,
                )
            raw_image = getattr(att, "url", "") or ""

        try:
            thumb_url = validate_http_url(raw_thumb, field_name="Thumbnail URL")
            image_url = validate_http_url(raw_image, field_name="Image URL")
        except ValueError as exc:
            return await interaction.response.send_message(view=ui.err(str(exc)), ephemeral=True)

        candidate = self.studio.session.draft.clone()
        candidate.thumbnail_url = thumb_url
        candidate.image_url = image_url

        errors = validate_embed_draft(candidate)
        if errors:
            return await interaction.response.send_message(view=ui.err(" ".join(errors)), ephemeral=True)

        self.studio.session.push_undo()
        self.studio.session.draft = candidate
        await self.studio.refresh(interaction, status_note="Updated media.")


class FieldEditModal(discord.ui.DesignerModal):
    def __init__(self, studio: "_StudioController", *, field_idx: int | None = None):
        self.studio = studio
        self.field_idx = field_idx
        existing = (
            studio.session.draft.fields[field_idx]
            if field_idx is not None and 0 <= field_idx < len(studio.session.draft.fields)
            else None
        )

        self.name_in = discord.ui.InputText(
            placeholder="e.g. Step 1, Schedule, Rules",
            value=existing.name if existing else "",
            max_length=MAX_FIELD_NAME,
            required=True,
        )
        self.value_in = discord.ui.InputText(
            style=discord.InputTextStyle.paragraph,
            placeholder="Field details (Markdown & {variables} supported)",
            value=existing.value if existing else "",
            max_length=MAX_FIELD_VALUE,
            required=True,
        )
        self.inline_in = discord.ui.Checkbox(default=existing.inline if existing else True)

        super().__init__(
            discord.ui.Label("Field Name", self.name_in),
            discord.ui.Label("Field Value", self.value_in),
            discord.ui.Label("Display Inline (side-by-side)", self.inline_in),
            title="Edit Field" if existing else "Add Field",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        name = (self.name_in.value or "").strip()
        value = (self.value_in.value or "").strip()
        if not name or not value:
            return await interaction.response.send_message(
                view=ui.err("Both Field Name and Field Value are required."),
                ephemeral=True,
            )

        candidate = self.studio.session.draft.clone()
        new_field = EmbedField(name=name, value=value, inline=bool(self.inline_in.value))
        if self.field_idx is None:
            if len(candidate.fields) >= MAX_FIELDS:
                return await interaction.response.send_message(
                    view=ui.err(f"Discord allows at most {MAX_FIELDS} fields per embed."),
                    ephemeral=True,
                )
            candidate.fields.append(new_field)
            new_sel = len(candidate.fields) - 1
            note = f"Added field `{name[:30]}`."
        else:
            if not (0 <= self.field_idx < len(candidate.fields)):
                return await interaction.response.send_message(
                    view=ui.err("That field no longer exists."),
                    ephemeral=True,
                )
            candidate.fields[self.field_idx] = new_field
            new_sel = self.field_idx
            note = f"Updated field `{name[:30]}`."

        errors = validate_embed_draft(candidate)
        if errors:
            return await interaction.response.send_message(view=ui.err(" ".join(errors)), ephemeral=True)

        self.studio.session.push_undo()
        self.studio.session.draft = candidate
        self.studio.session.selected_field_idx = new_sel
        await self.studio.refresh(interaction, status_note=note)


class SaveNameModal(discord.ui.DesignerModal):
    def __init__(
        self,
        studio: "_StudioController",
        *,
        action: str = "save",  # "save" | "rename" | "duplicate"
        source_name: str = "",
    ):
        self.studio = studio
        self.action = action
        self.source_name = source_name

        default_val = ""
        if action == "save":
            default_val = studio.session.active_template_name or (studio.session.draft.title[:MAX_NAME_LENGTH] if studio.session.draft.title != "Untitled Panel" else "")
            modal_title = "Save Embed Template"
            lbl = "Name for this Saved Embed"
        elif action == "rename":
            default_val = source_name
            modal_title = "Rename Saved Embed"
            lbl = f"New Name (renaming '{source_name}')"
        else:
            default_val = f"{source_name} Copy"[:MAX_NAME_LENGTH] if source_name else ""
            modal_title = "Duplicate Saved Embed"
            lbl = "Name for the Copy"

        self.name_in = discord.ui.InputText(
            placeholder="e.g. Server Rules, Welcome Card, Ticket Desk",
            value=default_val[:MAX_NAME_LENGTH],
            max_length=MAX_NAME_LENGTH,
            required=True,
        )
        super().__init__(discord.ui.Label(lbl[:45], self.name_in), title=modal_title)

    async def callback(self, interaction: discord.Interaction) -> None:
        if not interaction.guild_id:
            return
        store = get_embed_store(self.studio.bot)
        raw_name = (self.name_in.value or "").strip()
        try:
            if self.action == "save":
                saved = store.save(
                    interaction.guild_id,
                    raw_name,
                    self.studio.session.draft,
                    user_id=interaction.user.id,
                )
                self.studio.session.active_template_name = saved.display_name
                self.studio.session.selected_saved_name = saved.name
                note = f"Saved as `{saved.display_name}`."
            elif self.action == "rename":
                renamed = store.rename(
                    interaction.guild_id,
                    self.source_name,
                    raw_name,
                    user_id=interaction.user.id,
                )
                if self.studio.session.selected_saved_name == self.source_name.casefold():
                    self.studio.session.selected_saved_name = renamed.name
                if self.studio.session.active_template_name.casefold() == self.source_name.casefold():
                    self.studio.session.active_template_name = renamed.display_name
                note = f"Renamed to `{renamed.display_name}`."
            else:
                if self.source_name:
                    dup = store.duplicate(
                        interaction.guild_id,
                        self.source_name,
                        raw_name,
                        user_id=interaction.user.id,
                    )
                else:
                    dup = store.save(
                        interaction.guild_id,
                        raw_name,
                        self.studio.session.draft,
                        user_id=interaction.user.id,
                    )
                self.studio.session.selected_saved_name = dup.name
                note = f"Duplicated as `{dup.display_name}`."
        except ValueError as exc:
            return await interaction.response.send_message(view=ui.err(str(exc)), ephemeral=True)

        await self.studio.refresh(interaction, status_note=note)


class ImportJsonModal(discord.ui.DesignerModal):
    def __init__(
        self,
        bot,
        *,
        studio: "_StudioController | None" = None,
        channel_id: int = 0,
    ):
        self.bot = bot
        self.studio = studio
        self.channel_id = channel_id

        self.file_up = discord.ui.FileUpload(min_values=0, max_values=1, required=False)
        self.json_in = discord.ui.InputText(
            style=discord.InputTextStyle.paragraph,
            placeholder='{"content": "...", "embeds": [{"title": "...", "description": "..."}]}',
            max_length=4000,
            required=False,
        )
        self.save_name_in = discord.ui.InputText(
            placeholder="Leave blank to just open in studio",
            max_length=MAX_NAME_LENGTH,
            required=False,
        )

        super().__init__(
            discord.ui.Label("Upload .json File", self.file_up),
            discord.ui.Label("Or Paste JSON (Aiko or Discohook)", self.json_in),
            discord.ui.Label("Optional: Also Save As", self.save_name_in),
            title="Import Embed JSON",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        raw_payload: bytes | str = ""
        if self.file_up.values:
            att = self.file_up.values[0]
            if getattr(att, "size", 0) > MAX_IMPORT_BYTES:
                return await interaction.response.send_message(
                    view=ui.err(f"Import file too large (max {MAX_IMPORT_BYTES // 1024} KB)."),
                    ephemeral=True,
                )
            try:
                raw_payload = await att.read()
            except discord.HTTPException as exc:
                return await interaction.response.send_message(
                    view=ui.err(f"Couldn't read uploaded file (`{exc.status}`)."),
                    ephemeral=True,
                )
        else:
            raw_payload = (self.json_in.value or "").strip()

        if not raw_payload:
            return await interaction.response.send_message(
                view=ui.err("Upload a `.json` file or paste JSON text to import."),
                ephemeral=True,
            )

        try:
            draft, embedded_name = import_embed_json(raw_payload)
        except ValueError as exc:
            return await interaction.response.send_message(
                view=ui.err(f"Import failed: {exc}"),
                ephemeral=True,
            )

        save_name = (self.save_name_in.value or "").strip()
        saved_label = ""
        if save_name and interaction.guild_id:
            try:
                saved = get_embed_store(self.bot).save(
                    interaction.guild_id,
                    save_name,
                    draft,
                    user_id=interaction.user.id,
                )
                saved_label = saved.display_name
            except ValueError as exc:
                return await interaction.response.send_message(
                    view=ui.err(f"Imported JSON was valid, but saving failed: {exc}"),
                    ephemeral=True,
                )

        note = f"Imported JSON{f' & saved as `{saved_label}`' if saved_label else ''}."

        if self.studio is not None:
            prev_mode = self.studio.session.draft.render_mode
            if self.studio.session.is_editing_existing:
                draft.render_mode = prev_mode
            self.studio.session.push_undo()
            self.studio.session.draft = draft
            if saved_label:
                self.studio.session.active_template_name = saved_label
                self.studio.session.selected_saved_name = saved_label.casefold()
            elif embedded_name:
                self.studio.session.active_template_name = embedded_name
            self.studio.session.tab = "main"
            if draft.render_mode != prev_mode:
                await self.studio.switch_mode_and_send(interaction, status_note=note)
            else:
                await self.studio.refresh(interaction, status_note=note)
            return

        # Invoked directly from /embed import -> open live studio immediately!
        sess = get_embed_sessions(self.bot).create(
            guild_id=interaction.guild_id or 0,
            owner_id=interaction.user.id,
            channel_id=self.channel_id or (interaction.channel_id or 0),
            draft=draft,
            active_template_name=saved_label or (embedded_name or ""),
            status_note=note,
        )
        payload = build_studio_response(
            self.bot,
            sess,
            user=interaction.user,
            guild=interaction.guild,
            channel=interaction.channel,
        )
        await interaction.response.send_message(**payload, ephemeral=True)


class MessageLinkModal(discord.ui.DesignerModal):
    def __init__(self, studio: "_StudioController"):
        self.studio = studio
        self.link_in = discord.ui.InputText(
            placeholder="https://discord.com/channels/... or message ID in current channel",
            max_length=200,
            required=True,
        )
        super().__init__(
            discord.ui.Label("Message Link or ID", self.link_in),
            title="Edit Existing Bot Message",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        raw = (self.link_in.value or "").strip()
        guild = interaction.guild
        if not guild:
            return

        parsed = parse_message_link(raw)
        if parsed is not None:
            g_id, ch_id, msg_id = parsed
            if g_id != guild.id:
                return await interaction.response.send_message(
                    view=ui.err("That message link belongs to a different server."),
                    ephemeral=True,
                )
        elif raw.isdigit():
            ch_id = self.studio.session.channel_id
            msg_id = int(raw)
        else:
            return await interaction.response.send_message(
                view=ui.err("Paste a full Discord message link (right-click message → Copy Message Link) or a numeric ID."),
                ephemeral=True,
            )

        await self.studio.load_existing_message(interaction, ch_id, msg_id)


# ── Shared Studio Controller (Drives Both Classic & CV2 Live Views) ──────────


def _format_studio_status(session: StudioSession, *, trimmed_for_cv2: bool = False) -> str:
    mode_lbl = _MODE_LABELS.get(session.draft.render_mode, session.draft.render_mode)
    bits: list[str] = [f"**Mode** `{mode_lbl}`"]
    if session.is_editing_existing:
        bits.append(f"**Editing** <#{session.editing_channel_id}> (`{session.editing_message_id}`)")
    else:
        bits.append(f"**Target** <#{session.channel_id}>")
    if session.active_template_name:
        bits.append(f"**Name** `{session.active_template_name}`")
    if session.draft.fields:
        bits.append(f"**Fields** `{len(session.draft.fields)}/{MAX_FIELDS}`")

    lines = [
        f"### {emoji.get('embed')} Embed Studio",
        " · ".join(bits),
    ]
    if session.status_note:
        lines.append(f"{emoji.get('ok')} *{session.status_note}*")
    if trimmed_for_cv2:
        lines.append(f"{emoji.get('warn')} *Preview trimmed slightly to fit Discord's 4,000-char CV2 limit.*")
    lines.append(
        "-# Variables: `{user}` `{username}` `{server}` `{membercount}` `{channel}` `{date}`"
    )
    return "\n".join(lines)


def build_classic_status_embed(session: StudioSession) -> discord.Embed:
    """Compact status deck embed shown directly beneath the real Classic Embed preview."""
    mode_lbl = _MODE_LABELS.get(session.draft.render_mode, session.draft.render_mode)
    target = (
        f"Editing msg `{session.editing_message_id}` in <#{session.editing_channel_id}>"
        if session.is_editing_existing
        else f"Sending to <#{session.channel_id}>"
    )
    bits = [f"**{mode_lbl}**", target, f"Fields `{len(session.draft.fields)}/{MAX_FIELDS}`"]
    if session.active_template_name:
        bits.append(f"Name `{session.active_template_name}`")
    desc = f"{emoji.get('embed')} **Embed Studio** · " + " · ".join(bits)
    if session.status_note:
        desc += f"\n{emoji.get('ok')} *{session.status_note}*"
    embed = discord.Embed(description=desc, color=discord.Color(ui.ACCENT))
    embed.set_footer(
        text="Variables: {user} {username} {server} {membercount} {channel} {date} · Unknown vars stay literal"
    )
    return embed


class _StudioController:
    """Shared interactive logic for ClassicEmbedStudioView and CV2EmbedStudioView."""

    bot: object
    session: StudioSession
    preview_user: object
    preview_guild: object
    preview_channel: object

    def _build_control_rows(self) -> list[list[discord.ui.Item]]:
        """Return 2–4 rows of interactive controls for the current tab (shared by Classic & CV2)."""
        sess = self.session
        d = sess.draft
        store = get_embed_store(self.bot)

        if sess.tab == "fields":
            rows: list[list[discord.ui.Item]] = []
            if d.fields:
                sess.selected_field_idx = max(0, min(sess.selected_field_idx, len(d.fields) - 1))
                field_opts = [
                    discord.SelectOption(
                        label=f"{idx + 1}. {f.name[:80]}"[:100],
                        value=str(idx),
                        description=f"{'Inline · ' if f.inline else ''}{f.value[:75]}"[:100],
                        default=(idx == sess.selected_field_idx),
                    )
                    for idx, f in enumerate(d.fields[:25])
                ]
                f_sel = discord.ui.Select(
                    placeholder="Pick a field to edit, reorder, or remove...",
                    options=field_opts,
                )
                f_sel.callback = self._on_select_field
                rows.append([f_sel])

            has_fields = bool(d.fields)
            add_btn = discord.ui.Button(
                label="Add Field",
                emoji=emoji.obj("add"),
                style=discord.ButtonStyle.success,
                disabled=(len(d.fields) >= MAX_FIELDS),
            )
            add_btn.callback = self._on_add_field

            edit_f_btn = discord.ui.Button(
                label="Edit Field",
                emoji=emoji.obj("edit"),
                style=discord.ButtonStyle.secondary,
                disabled=not has_fields,
            )
            edit_f_btn.callback = self._on_edit_field

            up_btn = discord.ui.Button(
                label="Move Up",
                emoji=emoji.obj("up"),
                style=discord.ButtonStyle.secondary,
                disabled=(not has_fields or sess.selected_field_idx <= 0),
            )
            up_btn.callback = self._on_move_field_up

            down_btn = discord.ui.Button(
                label="Move Down",
                emoji=emoji.obj("down"),
                style=discord.ButtonStyle.secondary,
                disabled=(not has_fields or sess.selected_field_idx >= len(d.fields) - 1),
            )
            down_btn.callback = self._on_move_field_down

            del_f_btn = discord.ui.Button(
                label="Remove",
                emoji=emoji.obj("delete"),
                style=discord.ButtonStyle.danger,
                disabled=not has_fields,
            )
            del_f_btn.callback = self._on_remove_field

            rows.append([add_btn, edit_f_btn, up_btn, down_btn, del_f_btn])

            back_btn = discord.ui.Button(
                label="Back to Editor",
                style=discord.ButtonStyle.primary,
            )
            back_btn.callback = self._on_tab_main

            undo_btn = discord.ui.Button(
                label="Undo",
                emoji=emoji.obj("undo"),
                style=discord.ButtonStyle.secondary,
                disabled=not sess.can_undo(),
            )
            undo_btn.callback = self._on_undo

            rows.append([back_btn, undo_btn])
            return rows

        if sess.tab == "manage":
            rows = []

            # Row 1: Edit Existing Sent Messages Picker (no message ID/URL pain, plus link fallback!)
            sent_list = store.list_sent(sess.guild_id, limit=20)
            sent_opts: list[discord.SelectOption] = []
            guild_obj = self.preview_guild
            for rec in sent_list[:20]:
                ch_obj = guild_obj.get_channel(rec.channel_id) if guild_obj and hasattr(guild_obj, "get_channel") else None
                ch_lbl = f"#{ch_obj.name}" if ch_obj and getattr(ch_obj, "name", None) else f"#{rec.channel_id}"
                mode_tag = "CV2" if rec.render_mode == "cv2" else "Classic"
                lbl = f"{ch_lbl} · {rec.title}"[:100]
                desc = f"{mode_tag} · {rec.template_name or 'Sent message'}"[:100]
                sent_opts.append(
                    discord.SelectOption(
                        label=lbl,
                        value=f"sent:{rec.channel_id}:{rec.message_id}",
                        description=desc,
                        default=(sess.editing_message_id == rec.message_id),
                    )
                )
            sent_opts.append(
                discord.SelectOption(
                    label="Paste a message link instead...",
                    value="sent:link",
                    description="Fallback for any message sent by Aiko",
                )
            )
            sent_sel = discord.ui.Select(
                placeholder="Edit a recently sent message...",
                options=sent_opts[:25],
            )
            sent_sel.callback = self._on_pick_sent
            rows.append([sent_sel])

            # Row 2: Saved Embeds Picker (for Rename / Duplicate / Delete / Export)
            saved_list = store.list_saved(sess.guild_id, limit=25)
            has_saved = bool(saved_list)
            if has_saved:
                saved_keys = {s.name for s in saved_list}
                if sess.selected_saved_name not in saved_keys:
                    sess.selected_saved_name = saved_list[0].name
                saved_opts = [
                    discord.SelectOption(
                        label=s.display_name[:100],
                        value=s.name[:100],
                        description=f"{_MODE_LABELS.get(s.draft.render_mode, s.draft.render_mode)} · {len(s.draft.fields)} fields"[:100],
                        default=(s.name == sess.selected_saved_name),
                    )
                    for s in saved_list[:25]
                ]
                saved_sel = discord.ui.Select(
                    placeholder="Select a saved embed to manage...",
                    options=saved_opts,
                )
                saved_sel.callback = self._on_pick_saved_manage
                rows.append([saved_sel])

            # Row 3: Saved & JSON actions
            rename_btn = discord.ui.Button(
                label="Rename",
                emoji=emoji.obj("edit"),
                style=discord.ButtonStyle.secondary,
                disabled=not has_saved,
            )
            rename_btn.callback = self._on_rename_saved

            dup_btn = discord.ui.Button(
                label="Duplicate",
                emoji=emoji.obj("copy"),
                style=discord.ButtonStyle.secondary,
            )
            dup_btn.callback = self._on_duplicate_saved

            del_btn = discord.ui.Button(
                label="Delete Saved",
                emoji=emoji.obj("delete"),
                style=discord.ButtonStyle.danger,
                disabled=not has_saved,
            )
            del_btn.callback = self._on_delete_saved

            export_btn = discord.ui.Button(
                label="Export JSON",
                emoji=emoji.obj("export"),
                style=discord.ButtonStyle.secondary,
            )
            export_btn.callback = self._on_export_json

            import_btn = discord.ui.Button(
                label="Import JSON",
                emoji=emoji.obj("import"),
                style=discord.ButtonStyle.secondary,
            )
            import_btn.callback = self._on_import_json

            rows.append([rename_btn, dup_btn, del_btn, export_btn, import_btn])

            # Row 4: Navigation & Quick Utilities
            back_btn = discord.ui.Button(
                label="Back to Editor",
                style=discord.ButtonStyle.primary,
            )
            back_btn.callback = self._on_tab_main

            ts_btn = discord.ui.Button(
                label=f"Timestamp: {'On' if d.timestamp else 'Off'}",
                emoji=emoji.obj("clock"),
                style=discord.ButtonStyle.secondary,
            )
            ts_btn.callback = self._on_toggle_timestamp

            vars_btn = discord.ui.Button(
                label="Variables Help",
                emoji=emoji.obj("help"),
                style=discord.ButtonStyle.secondary,
            )
            vars_btn.callback = self._on_vars_help

            row4: list[discord.ui.Item] = [back_btn, ts_btn, vars_btn]
            if sess.is_editing_existing:
                stop_edit_btn = discord.ui.Button(
                    label="New Message Mode",
                    style=discord.ButtonStyle.secondary,
                )
                stop_edit_btn.callback = self._on_stop_editing
                row4.append(stop_edit_btn)
            else:
                link_btn = discord.ui.Button(
                    label="Msg Link",
                    emoji=emoji.obj("code"),
                    style=discord.ButtonStyle.secondary,
                )
                link_btn.callback = self._on_open_msg_link
                row4.append(link_btn)

            rows.append(row4)
            return rows

        # Default Tab: "main" (Everything a first-time user needs on screen 1!)
        rows = []

        # Row 1: One-tap Starter Templates & Saved Embeds Picker
        quick_opts: list[discord.SelectOption] = []
        for tpl in STARTER_TEMPLATES.values():
            quick_opts.append(
                discord.SelectOption(
                    label=f"Template: {tpl.label}"[:100],
                    value=f"tpl:{tpl.key}",
                    description=tpl.summary[:100],
                    emoji=emoji.obj("sparkles"),
                )
            )
        saved_list = store.list_saved(sess.guild_id, limit=18)
        for s in saved_list[:18]:
            quick_opts.append(
                discord.SelectOption(
                    label=f"Saved: {s.display_name}"[:100],
                    value=f"saved:{s.name}"[:100],
                    description=f"{_MODE_LABELS.get(s.draft.render_mode, s.draft.render_mode)} · {len(s.draft.fields)} fields"[:100],
                    emoji=emoji.obj("bookmark"),
                )
            )
        quick_sel = discord.ui.Select(
            placeholder="Load a starter template or saved embed...",
            options=quick_opts[:25],
        )
        quick_sel.callback = self._on_quick_load
        rows.append([quick_sel])

        # Row 2: Content Editing Buttons
        text_btn = discord.ui.Button(
            label="Text & Color",
            emoji=emoji.obj("edit"),
            style=discord.ButtonStyle.secondary,
        )
        text_btn.callback = self._on_edit_text

        af_btn = discord.ui.Button(
            label="Author & Footer",
            emoji=emoji.obj("user"),
            style=discord.ButtonStyle.secondary,
        )
        af_btn.callback = self._on_edit_author_footer

        media_btn = discord.ui.Button(
            label="Media",
            emoji=emoji.obj("media"),
            style=discord.ButtonStyle.secondary,
        )
        media_btn.callback = self._on_edit_media

        fields_btn = discord.ui.Button(
            label=f"Fields ({len(d.fields)})",
            emoji=emoji.obj("todo"),
            style=discord.ButtonStyle.secondary,
        )
        fields_btn.callback = self._on_tab_fields

        more_btn = discord.ui.Button(
            label="More...",
            emoji=emoji.obj("settings"),
            style=discord.ButtonStyle.secondary,
        )
        more_btn.callback = self._on_tab_manage

        rows.append([text_btn, af_btn, media_btn, fields_btn, more_btn])

        # Row 3: Channel Picker
        ch_sel = discord.ui.ChannelSelect(
            placeholder="Pick destination channel...",
            channel_types=[discord.ChannelType.text, discord.ChannelType.news],
        )
        ch_sel.callback = self._on_pick_channel
        rows.append([ch_sel])

        # Row 4: Primary Actions (Send / Update, Save, Mode Switch, Undo, Cancel)
        if sess.is_editing_existing:
            primary_btn = discord.ui.Button(
                label="Update Message",
                emoji=emoji.obj("ok"),
                style=discord.ButtonStyle.success,
            )
            primary_btn.callback = self._on_update_existing

            alt_btn = discord.ui.Button(
                label="Send as New",
                emoji=emoji.obj("send"),
                style=discord.ButtonStyle.secondary,
            )
            alt_btn.callback = self._on_send
            row4_lead = [primary_btn, alt_btn]
        else:
            send_btn = discord.ui.Button(
                label="Send",
                emoji=emoji.obj("send"),
                style=discord.ButtonStyle.success,
            )
            send_btn.callback = self._on_send

            other_mode = "CV2" if d.render_mode == "classic" else "Classic"
            mode_btn = discord.ui.Button(
                label=f"Switch to {other_mode}",
                emoji=emoji.obj("sparkles"),
                style=discord.ButtonStyle.secondary,
            )
            mode_btn.callback = self._on_toggle_mode
            row4_lead = [send_btn, mode_btn]

        save_btn = discord.ui.Button(
            label="Save",
            emoji=emoji.obj("bookmark"),
            style=discord.ButtonStyle.secondary,
        )
        save_btn.callback = self._on_save

        undo_btn = discord.ui.Button(
            label="Undo",
            emoji=emoji.obj("undo"),
            style=discord.ButtonStyle.secondary,
            disabled=not sess.can_undo(),
        )
        undo_btn.callback = self._on_undo

        cancel_btn = discord.ui.Button(
            label="Cancel",
            emoji=emoji.obj("close"),
            style=discord.ButtonStyle.danger,
        )
        cancel_btn.callback = self._on_cancel

        rows.append([*row4_lead, save_btn, undo_btn, cancel_btn])
        return rows

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.session.owner_id:
            await interaction.response.send_message(
                view=ui.err("Only the person who opened this studio can edit it."),
                ephemeral=True,
            )
            return False
        if not (
            interaction.guild_id
            and isinstance(interaction.user, discord.Member)
            and interaction.user.guild_permissions.manage_guild
        ):
            await interaction.response.send_message(
                view=ui.err("Missing permissions: `manage_guild` (Manage Server)."),
                ephemeral=True,
            )
            return False
        return True

    def _resolve_target_channel(self, interaction: discord.Interaction):
        guild = interaction.guild or self.preview_guild
        if guild and hasattr(guild, "get_channel"):
            ch = guild.get_channel(self.session.channel_id)
            if ch is not None:
                return ch
        return interaction.channel or self.preview_channel

    async def refresh(self, interaction: discord.Interaction, *, status_note: str = "") -> None:
        self.session.status_note = status_note
        target_ch = self._resolve_target_channel(interaction)
        payload = build_studio_response(
            self.bot,
            self.session,
            user=interaction.user,
            guild=interaction.guild or self.preview_guild,
            channel=target_ch,
        )
        if self.session.draft.render_mode == "classic":
            edit_kwargs = {
                "content": payload.get("content") or "",
                "embeds": payload.get("embeds") or [],
                "view": payload["view"],
            }
        else:
            edit_kwargs = {"view": payload["view"]}

        if interaction.response.is_done():
            await interaction.edit_original_response(**edit_kwargs)
        else:
            await interaction.response.edit_message(**edit_kwargs)

    async def switch_mode_and_send(self, interaction: discord.Interaction, *, status_note: str = "") -> None:
        """Close the previous ephemeral preview cleanly and spawn a fresh ephemeral preview in the new render mode.

        Discord forbids toggling IS_COMPONENTS_V2 on an existing message; this keeps switching seamless.
        """
        self.session.status_note = status_note
        new_mode_lbl = _MODE_LABELS.get(self.session.draft.render_mode, self.session.draft.render_mode)
        # Close/clear old view buttons so stale controls cannot be clicked
        if self.session.draft.render_mode == "cv2":
            # Old message was classic
            old_edit = {
                "content": f"-# Switched Embed Studio to **{new_mode_lbl}** below.",
                "embeds": [],
                "view": None,
            }
        else:
            # Old message was CV2
            old_edit = {
                "view": ui.notice(f"{emoji.get('sparkles')} Switched Embed Studio to **{new_mode_lbl}** below."),
            }

        if not interaction.response.is_done():
            await interaction.response.edit_message(**old_edit)
        else:
            await interaction.edit_original_response(**old_edit)

        target_ch = self._resolve_target_channel(interaction)
        payload = build_studio_response(
            self.bot,
            self.session,
            user=interaction.user,
            guild=interaction.guild or self.preview_guild,
            channel=target_ch,
        )
        await interaction.followup.send(**payload, ephemeral=True)

    # ── Callbacks ────────────────────────────────────────────────────────────

    async def _on_quick_load(self, interaction: discord.Interaction) -> None:
        vals = interaction.data.get("values") if interaction.data else None
        if not vals:
            return
        choice = str(vals[0])
        prev_mode = self.session.draft.render_mode

        if choice.startswith("tpl:"):
            tpl = get_starter_template(choice.removeprefix("tpl:"))
            if not tpl:
                return
            self.session.push_undo()
            loaded = tpl.draft.clone()
            loaded.render_mode = prev_mode
            self.session.draft = loaded
            self.session.active_template_name = ""
            await self.refresh(interaction, status_note=f"Loaded template `{tpl.label}`.")
            return

        if choice.startswith("saved:"):
            name = choice.removeprefix("saved:")
            saved = get_embed_store(self.bot).get(self.session.guild_id, name)
            if not saved:
                return await interaction.response.send_message(
                    view=ui.err("That saved embed was deleted."),
                    ephemeral=True,
                )
            self.session.push_undo()
            loaded = saved.draft.clone()
            if self.session.is_editing_existing:
                loaded.render_mode = prev_mode
            self.session.draft = loaded
            self.session.active_template_name = saved.display_name
            self.session.selected_saved_name = saved.name
            note = f"Loaded saved embed `{saved.display_name}`."
            if loaded.render_mode != prev_mode:
                await self.switch_mode_and_send(interaction, status_note=note)
            else:
                await self.refresh(interaction, status_note=note)

    async def _on_edit_text(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(TextColorModal(self))

    async def _on_edit_author_footer(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(AuthorFooterModal(self))

    async def _on_edit_media(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(MediaModal(self))

    async def _on_tab_fields(self, interaction: discord.Interaction) -> None:
        self.session.tab = "fields"
        await self.refresh(interaction)

    async def _on_tab_manage(self, interaction: discord.Interaction) -> None:
        self.session.tab = "manage"
        await self.refresh(interaction)

    async def _on_tab_main(self, interaction: discord.Interaction) -> None:
        self.session.tab = "main"
        await self.refresh(interaction)

    async def _on_pick_channel(self, interaction: discord.Interaction) -> None:
        vals = interaction.data.get("values") if interaction.data else None
        if vals:
            self.session.channel_id = int(vals[0])
            await self.refresh(interaction, status_note=f"Target set to <#{self.session.channel_id}>.")

    async def _on_toggle_mode(self, interaction: discord.Interaction) -> None:
        if self.session.is_editing_existing:
            return await interaction.response.send_message(
                view=ui.warn(
                    "Discord doesn't allow changing Classic ↔ CV2 on an existing message. "
                    "Click **Send as New** or switch to **New Message Mode** first."
                ),
                ephemeral=True,
            )
        self.session.push_undo()
        self.session.draft.render_mode = "cv2" if self.session.draft.render_mode == "classic" else "classic"
        mode_lbl = _MODE_LABELS[self.session.draft.render_mode]
        await self.switch_mode_and_send(interaction, status_note=f"Switched to {mode_lbl}.")

    async def _on_toggle_timestamp(self, interaction: discord.Interaction) -> None:
        self.session.push_undo()
        self.session.draft.timestamp = not self.session.draft.timestamp
        state = "on" if self.session.draft.timestamp else "off"
        await self.refresh(interaction, status_note=f"Timestamp turned {state}.")

    async def _on_save(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(SaveNameModal(self, action="save"))

    async def _on_undo(self, interaction: discord.Interaction) -> None:
        prev_mode = self.session.draft.render_mode
        if not self.session.undo():
            return await interaction.response.send_message(
                view=ui.warn("Nothing to undo yet."),
                ephemeral=True,
            )
        if self.session.draft.render_mode != prev_mode:
            await self.switch_mode_and_send(interaction, status_note="Undid last change.")
        else:
            await self.refresh(interaction, status_note="Undid last change.")

    async def _on_cancel(self, interaction: discord.Interaction) -> None:
        get_embed_sessions(self.bot).remove(self.session.session_id)
        if self.session.draft.render_mode == "classic":
            closed = discord.Embed(
                description=f"{emoji.get('close')} Embed Studio closed.",
                color=discord.Color(ui.ACCENT),
            )
            await interaction.response.edit_message(content="", embeds=[closed], view=None)
        else:
            await interaction.response.edit_message(
                view=ui.notice(f"{emoji.get('close')} Embed Studio closed.")
            )

    async def _on_send(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        ch = guild.get_channel(self.session.channel_id) if guild else None
        if not isinstance(ch, (discord.TextChannel, discord.Thread)):
            return await interaction.response.send_message(
                view=ui.err("Selected channel is unavailable — pick a text channel first."),
                ephemeral=True,
            )

        errors = validate_embed_draft(self.session.draft)
        if errors:
            return await interaction.response.send_message(
                view=ui.err(" ".join(errors)),
                ephemeral=True,
            )

        try:
            msg = await send_embed_to_channel(
                ch,
                self.session.draft,
                user=interaction.user,
                guild=guild,
            )
        except (ValueError, discord.HTTPException) as exc:
            return await interaction.response.send_message(
                view=ui.err(f"Couldn't send message: {exc}"),
                ephemeral=True,
            )

        get_embed_store(self.bot).record_sent(
            guild.id,
            ch.id,
            msg.id,
            self.session.draft,
            template_name=self.session.active_template_name,
            user_id=interaction.user.id,
        )
        jump = discord.ui.Button(label="Jump to Message", style=discord.ButtonStyle.link, url=msg.jump_url)
        await interaction.response.send_message(
            view=ui.card(
                f"{emoji.get('ok')} Sent!",
                f"Posted to {ch.mention} (`{msg.id}`).\n"
                "-# Tracked automatically — you can edit it anytime from **More...** or `/embed edit`.",
                color=ui.GREEN,
                actions=[jump],
            ),
            ephemeral=True,
        )

    async def _on_update_existing(self, interaction: discord.Interaction) -> None:
        if not self.session.is_editing_existing or not interaction.guild:
            return await interaction.response.send_message(
                view=ui.err("No existing message selected to update."),
                ephemeral=True,
            )
        ch = interaction.guild.get_channel(self.session.editing_channel_id)
        if not isinstance(ch, (discord.TextChannel, discord.Thread)):
            return await interaction.response.send_message(
                view=ui.err("The original channel is no longer available."),
                ephemeral=True,
            )

        try:
            msg = await ch.fetch_message(self.session.editing_message_id)
            await edit_existing_message(
                msg,
                self.session.draft,
                user=interaction.user,
                guild=interaction.guild,
                channel=ch,
            )
        except (ValueError, discord.HTTPException) as exc:
            return await interaction.response.send_message(
                view=ui.err(f"Couldn't update message: {exc}"),
                ephemeral=True,
            )

        store = get_embed_store(self.bot)
        if store.get_sent(interaction.guild.id, msg.id):
            store.update_sent(interaction.guild.id, msg.id, self.session.draft, user_id=interaction.user.id)
        else:
            store.record_sent(
                interaction.guild.id,
                ch.id,
                msg.id,
                self.session.draft,
                template_name=self.session.active_template_name,
                user_id=interaction.user.id,
            )

        jump = discord.ui.Button(label="Jump to Message", style=discord.ButtonStyle.link, url=msg.jump_url)
        await interaction.response.send_message(
            view=ui.card(
                f"{emoji.get('ok')} Message Updated",
                f"Edited message `{msg.id}` in {ch.mention} in-place.",
                color=ui.GREEN,
                actions=[jump],
            ),
            ephemeral=True,
        )

    # ── Field Manager Callbacks ──────────────────────────────────────────────

    async def _on_select_field(self, interaction: discord.Interaction) -> None:
        vals = interaction.data.get("values") if interaction.data else None
        if vals and str(vals[0]).isdigit():
            self.session.selected_field_idx = int(vals[0])
            await self.refresh(interaction)

    async def _on_add_field(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(FieldEditModal(self, field_idx=None))

    async def _on_edit_field(self, interaction: discord.Interaction) -> None:
        if not self.session.draft.fields:
            return
        idx = max(0, min(self.session.selected_field_idx, len(self.session.draft.fields) - 1))
        await interaction.response.send_modal(FieldEditModal(self, field_idx=idx))

    async def _on_move_field_up(self, interaction: discord.Interaction) -> None:
        fields = self.session.draft.fields
        idx = self.session.selected_field_idx
        if idx <= 0 or idx >= len(fields):
            return
        self.session.push_undo()
        fields = self.session.draft.fields
        fields[idx - 1], fields[idx] = fields[idx], fields[idx - 1]
        self.session.selected_field_idx = idx - 1
        await self.refresh(interaction, status_note=f"Moved field up to #{idx}.")

    async def _on_move_field_down(self, interaction: discord.Interaction) -> None:
        fields = self.session.draft.fields
        idx = self.session.selected_field_idx
        if idx < 0 or idx >= len(fields) - 1:
            return
        self.session.push_undo()
        fields = self.session.draft.fields
        fields[idx], fields[idx + 1] = fields[idx + 1], fields[idx]
        self.session.selected_field_idx = idx + 1
        await self.refresh(interaction, status_note=f"Moved field down to #{idx + 2}.")

    async def _on_remove_field(self, interaction: discord.Interaction) -> None:
        fields = self.session.draft.fields
        if not fields:
            return
        idx = max(0, min(self.session.selected_field_idx, len(fields) - 1))
        removed_name = fields[idx].name
        self.session.push_undo()
        self.session.draft.fields.pop(idx)
        self.session.selected_field_idx = max(0, min(idx, len(self.session.draft.fields) - 1))
        await self.refresh(interaction, status_note=f"Removed field `{removed_name[:30]}`.")

    # ── Manage Tab Callbacks ─────────────────────────────────────────────────

    async def load_existing_message(
        self,
        interaction: discord.Interaction,
        channel_id: int,
        message_id: int,
    ) -> None:
        guild = interaction.guild
        if not guild:
            return
        store = get_embed_store(self.bot)
        prev_mode = self.session.draft.render_mode
        rec = store.get_sent(guild.id, message_id)

        if rec is not None:
            loaded = rec.draft.clone()
            ch_id = rec.channel_id
            tpl_name = rec.template_name
        else:
            ch = guild.get_channel(channel_id)
            if not isinstance(ch, (discord.TextChannel, discord.Thread)):
                return await interaction.response.send_message(
                    view=ui.err("Couldn't find that channel in this server."),
                    ephemeral=True,
                )
            try:
                msg = await ch.fetch_message(message_id)
            except discord.HTTPException as exc:
                return await interaction.response.send_message(
                    view=ui.err(f"Couldn't fetch that message (`{exc.status}`)."),
                    ephemeral=True,
                )
            bot_user = getattr(self.bot, "user", None)
            if bot_user and getattr(msg.author, "id", None) != bot_user.id:
                return await interaction.response.send_message(
                    view=ui.err("Discord only lets Aiko edit messages that Aiko sent."),
                    ephemeral=True,
                )
            loaded = draft_from_discord_message(msg)
            ch_id = ch.id
            tpl_name = ""

        self.session.push_undo()
        self.session.draft = loaded
        self.session.channel_id = ch_id
        self.session.editing_channel_id = ch_id
        self.session.editing_message_id = message_id
        self.session.active_template_name = tpl_name
        self.session.tab = "main"
        note = f"Loaded message `{message_id}` for in-place editing."

        if loaded.render_mode != prev_mode:
            await self.switch_mode_and_send(interaction, status_note=note)
        else:
            await self.refresh(interaction, status_note=note)

    async def _on_pick_sent(self, interaction: discord.Interaction) -> None:
        vals = interaction.data.get("values") if interaction.data else None
        if not vals:
            return
        choice = str(vals[0])
        if choice == "sent:link":
            return await interaction.response.send_modal(MessageLinkModal(self))
        parts = choice.split(":")
        if len(parts) == 3 and parts[1].isdigit() and parts[2].isdigit():
            await self.load_existing_message(interaction, int(parts[1]), int(parts[2]))

    async def _on_open_msg_link(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(MessageLinkModal(self))

    async def _on_stop_editing(self, interaction: discord.Interaction) -> None:
        self.session.clear_editing_target()
        self.session.tab = "main"
        await self.refresh(interaction, status_note="Switched back to new-message mode.")

    async def _on_pick_saved_manage(self, interaction: discord.Interaction) -> None:
        vals = interaction.data.get("values") if interaction.data else None
        if vals:
            self.session.selected_saved_name = str(vals[0])
            await self.refresh(interaction)

    async def _on_rename_saved(self, interaction: discord.Interaction) -> None:
        saved = get_embed_store(self.bot).get(self.session.guild_id, self.session.selected_saved_name)
        if not saved:
            return await interaction.response.send_message(
                view=ui.err("Pick a saved embed first."),
                ephemeral=True,
            )
        await interaction.response.send_modal(
            SaveNameModal(self, action="rename", source_name=saved.display_name)
        )

    async def _on_duplicate_saved(self, interaction: discord.Interaction) -> None:
        saved = get_embed_store(self.bot).get(self.session.guild_id, self.session.selected_saved_name)
        src = saved.display_name if saved else ""
        await interaction.response.send_modal(
            SaveNameModal(self, action="duplicate", source_name=src)
        )

    async def _on_delete_saved(self, interaction: discord.Interaction) -> None:
        store = get_embed_store(self.bot)
        saved = store.get(self.session.guild_id, self.session.selected_saved_name)
        if not saved:
            return await interaction.response.send_message(
                view=ui.err("No saved embed selected to delete."),
                ephemeral=True,
            )
        store.delete(self.session.guild_id, saved.name)
        self.session.selected_saved_name = ""
        await self.refresh(interaction, status_note=f"Deleted saved embed `{saved.display_name}`.")

    async def _on_export_json(self, interaction: discord.Interaction) -> None:
        name = self.session.active_template_name or self.session.draft.title or "embed"
        view, file = build_export_payload(self.session.draft, name=name)
        await interaction.response.send_message(view=view, file=file, ephemeral=True)

    async def _on_import_json(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(
            ImportJsonModal(self.bot, studio=self, channel_id=self.session.channel_id)
        )

    async def _on_vars_help(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_message(view=build_variables_guide_view(), ephemeral=True)


class ClassicEmbedStudioView(_StudioController, discord.ui.View):
    """V1 ActionRow studio controls attached directly below a real Classic discord.Embed preview."""

    def __init__(
        self,
        bot,
        session: StudioSession,
        *,
        user=None,
        guild=None,
        channel=None,
    ):
        discord.ui.View.__init__(self, timeout=1800)
        self.bot = bot
        self.session = session
        self.preview_user = user
        self.preview_guild = guild
        self.preview_channel = channel
        self._build()

    def _build(self) -> None:
        self.clear_items()
        rows = self._build_control_rows()
        for row_idx, items in enumerate(rows[:5]):
            for item in items:
                item.row = row_idx
                self.add_item(item)


class CV2EmbedStudioView(_StudioController, discord.ui.DesignerView):
    """Live Components V2 studio: real CV2 preview Container + compact Studio Deck Container (<= 40 nodes)."""

    def __init__(
        self,
        bot,
        session: StudioSession,
        *,
        user=None,
        guild=None,
        channel=None,
    ):
        discord.ui.DesignerView.__init__(self, timeout=1800)
        self.bot = bot
        self.session = session
        self.preview_user = user
        self.preview_guild = guild
        self.preview_channel = channel
        self._build()

    def _build(self) -> None:
        self.clear_items()
        plain_content, preview_container, was_trimmed = build_cv2_container(
            self.session.draft,
            user=self.preview_user,
            guild=self.preview_guild,
            channel=self.preview_channel,
            char_budget=3100,
        )
        if plain_content:
            self.add_item(discord.ui.TextDisplay(plain_content))
        self.add_item(preview_container)

        deck_items: list[discord.ui.ViewItem] = [
            discord.ui.TextDisplay(_format_studio_status(self.session, trimmed_for_cv2=was_trimmed))
        ]
        for row_items in self._build_control_rows():
            deck_items.append(discord.ui.ActionRow(*row_items))
        self.add_item(discord.ui.Container(*deck_items, color=ui.ACCENT))


def _embed_char_total(embed: discord.Embed) -> int:
    """Chars Discord counts toward the 6,000 combined-embed limit for one embed."""
    total = len(embed.title or "") + len(embed.description or "")
    total += len(embed.author.name or "") if embed.author else 0
    total += len(embed.footer.text or "") if embed.footer else 0
    for f in embed.fields:
        total += len(f.name or "") + len(f.value or "")
    return total


def _fit_classic_studio_embeds(
    preview_embed: discord.Embed | None,
    status_embed: discord.Embed,
) -> list[discord.Embed]:
    """Keep preview + status within Discord's 6,000-char combined embed limit.

    A near-max draft is valid on its own, but adding the studio status embed
    pushed the message over the limit and Discord 400'd the whole studio.
    Trim only the status display (footer first, then description, then drop
    it); the user's draft/preview is never altered.
    """
    if preview_embed is None:
        return [status_embed]
    budget = MAX_TOTAL_EMBED_CHARS - _embed_char_total(preview_embed)
    if _embed_char_total(status_embed) <= budget:
        return [preview_embed, status_embed]
    # Drop the variables footer first — cheapest chars, least loss.
    status_embed.set_footer(text=None)
    if _embed_char_total(status_embed) <= budget:
        return [preview_embed, status_embed]
    if budget < 40:
        # No room for a meaningful status embed; preview alone must open.
        return [preview_embed]
    desc, _, _ = _trim_to_budget(status_embed.description or "", budget)
    status_embed.description = desc
    return [preview_embed, status_embed]


def build_studio_response(
    bot,
    session: StudioSession,
    *,
    user=None,
    guild=None,
    channel=None,
) -> dict:
    """Return kwargs suitable for ctx.respond / interaction.response.send_message / followup.send."""
    if session.draft.render_mode == "cv2":
        return {
            "view": CV2EmbedStudioView(
                bot,
                session,
                user=user,
                guild=guild,
                channel=channel,
            )
        }

    content, preview_embed = build_classic_payload(
        session.draft,
        user=user,
        guild=guild,
        channel=channel,
    )
    embeds = _fit_classic_studio_embeds(preview_embed, build_classic_status_embed(session))
    view = ClassicEmbedStudioView(
        bot,
        session,
        user=user,
        guild=guild,
        channel=channel,
    )
    result: dict = {"embeds": embeds, "view": view}
    if content:
        result["content"] = content
    return result
