import asyncio
import re

import discord

from core import emoji, ui
from modules.applications._store import AppForm, AppPanelConfig, AppSubmission, get_app_store
from modules.rolemenu._views import parse_safe_emoji
from modules.utility._cards import parse_color

_LEAD_NUM_RE = re.compile(r"^\d+[\.\)\-:]\s*")


def _clean_question(text: str) -> str:
    """Collapse newlines, strip duplicate leading numbering, and escape Markdown safely."""
    flat = " ".join((text or "").replace("\r", " ").split())
    flat = _LEAD_NUM_RE.sub("", flat)
    flat = flat.replace("**", "").replace("__", "").replace("~~", "")
    return discord.utils.escape_markdown(flat)


def _clean_answer_lines(text: str, limit: int = 420) -> str:
    """Escape special characters and strip empty/broken lines so answers stay crisp inside blockquotes."""
    raw = (text or "").replace("\r\n", "\n").replace("\r", "\n")[:limit]
    cleaned: list[str] = []
    for line in raw.split("\n"):
        s = line.strip()
        if not s:
            continue
        # Prevent leading markdown heading/quote/list prefixes from hijacking CV2 layout
        s = s.lstrip("#>").strip() or s
        cleaned.append(f"> - {discord.utils.escape_markdown(s)}")
    return "\n".join(cleaned) if cleaned else "> - *no answer*"

_MAX_INLINE_FORMS = 7

_STATUS_STYLE: dict[str, tuple[str, int | None]] = {
    "pending": ("Pending Review", None),
    "interview": ("Interview Stage", ui.YELLOW),
    "accepted": ("Accepted", ui.GREEN),
    "denied": ("Denied", ui.RED),
}

_PANEL_COLORS = [
    ("Clean Dark (No Stripe)", "none"),
    ("Blurple", "5865F2"),
    ("Mint Green", "57F287"),
    ("Soft Pink", "F47FFF"),
    ("Sky Cyan", "38BDF8"),
    ("Amber Gold", "FEE75C"),
]


async def sync_live_app_panel(bot, guild: discord.Guild | None) -> bool:
    """Refresh the guild's posted application panel in-place whenever forms/design change."""
    if not guild:
        return False
    cfg = get_app_store(bot).get_panel_config(guild.id)
    if not (cfg.panel_channel_id and cfg.panel_message_id):
        return False
    ch = guild.get_channel(cfg.panel_channel_id)
    if not isinstance(ch, (discord.TextChannel, discord.Thread)):
        return False
    try:
        msg = await ch.fetch_message(cfg.panel_message_id)
        view = AppApplyPanelView(bot, guild_id=guild.id)
        await msg.edit(view=view)
        view.track(msg)
        return True
    except discord.HTTPException:
        return False


def _build_app_panel_containers(
    cfg: AppPanelConfig,
    open_forms: list[AppForm],
    *,
    preview: bool = False,
    slot_callback_factory=None,
    select_callback=None,
) -> list[discord.ui.Container]:
    """Build the clean multi-container Niko-style CV2 Application Portal."""
    # Container 1: Hero Header
    hero_md = f"# {cfg.title}"
    if cfg.description:
        hero_md += f"\n{cfg.description}"
    if cfg.footer:
        hero_md += f"\n-# {cfg.footer}"

    hero_items: list[discord.ui.ViewItem] = []
    if cfg.thumbnail_url.startswith(("http://", "https://")):
        hero_items.append(
            discord.ui.Section(
                discord.ui.TextDisplay(hero_md),
                accessory=discord.ui.Thumbnail(cfg.thumbnail_url),
            )
        )
    else:
        hero_items.append(discord.ui.TextDisplay(hero_md))

    if cfg.banner_url.startswith(("http://", "https://")):
        hero_items.append(discord.ui.MediaGallery(discord.MediaGalleryItem(cfg.banner_url)))

    hero_container = discord.ui.Container(*hero_items, color=cfg.color)

    # Container 2: Open Positions (clean blockquote rows + right-aligned Apply buttons)
    count_label = f"{len(open_forms)} open {'position' if len(open_forms) == 1 else 'positions'}"
    body_items: list[discord.ui.ViewItem] = [
        discord.ui.TextDisplay(
            f"## Open Positions\n"
            f"-# {count_label} · Click Apply to open the form"
            + (" · LIVE PREVIEW" if preview else "")
        ),
        discord.ui.Separator(divider=True, spacing=discord.SeparatorSpacingSize.large),
    ]

    if not open_forms:
        body_items.append(discord.ui.TextDisplay("> *No open positions right now — check back soon.*"))
    elif len(open_forms) <= _MAX_INLINE_FORMS and (not preview or len(open_forms) <= 4):
        shown = open_forms[: (4 if preview else _MAX_INLINE_FORMS)]
        for idx, form in enumerate(shown):
            em = parse_safe_emoji(form.emoji)
            em_p = f"{em} " if em else ""
            lines = [f"> **{idx + 1}. {em_p}{form.name}**"]
            if form.description:
                lines.append(f"> - {form.description}")
            lines.append(f"> - `{len(form.questions)}` {'question' if len(form.questions) == 1 else 'questions'}")

            btn = discord.ui.Button(
                label="Apply",
                emoji=em,
                style=discord.ButtonStyle.secondary,
                disabled=preview,
                custom_id=None if preview else f"aiko:apps:apply_slot:{idx}",
            )
            if not preview and slot_callback_factory is not None:
                btn.callback = slot_callback_factory(idx)

            body_items.append(
                discord.ui.Section(
                    discord.ui.TextDisplay("\n".join(lines)),
                    accessory=btn,
                )
            )
            if idx < len(shown) - 1:
                body_items.append(discord.ui.Separator(divider=False, spacing=discord.SeparatorSpacingSize.small))
    else:
        # >7 open forms (or preview >4): sleek blockquote overview + Select menu
        lines = []
        for idx, form in enumerate(open_forms[:12], start=1):
            em = parse_safe_emoji(form.emoji)
            em_p = f"{em} " if em else ""
            desc = f"\n> - {form.description}" if form.description else ""
            lines.append(f"> **{idx}. {em_p}{form.name}**{desc}")
        body_items.append(discord.ui.TextDisplay("\n\n".join(lines)[:2000]))

        sel = discord.ui.Select(
            placeholder="Choose a position to apply for...",
            options=[
                discord.SelectOption(
                    label=f.name[:100],
                    value=str(f.form_id),
                    description=(f.description or f"{len(f.questions)} questions")[:100],
                    emoji=parse_safe_emoji(f.emoji),
                )
                for f in open_forms[:25]
            ],
            disabled=preview,
            custom_id=None if preview else "aiko:apps:apply_select",
        )
        if not preview and select_callback is not None:
            sel.callback = select_callback
        body_items.append(discord.ui.ActionRow(sel))

    body_container = discord.ui.Container(*body_items, color=cfg.color)
    return [hero_container, body_container]


# ── Modals ───────────────────────────────────────────────────────────────────


class FormBuilderModal(discord.ui.DesignerModal):
    def __init__(self, bot, *, guild_id: int, studio: "AppStudioView | None" = None, existing: AppForm | None = None):
        self.bot = bot
        self.guild_id = guild_id
        self.studio = studio
        self.existing = existing

        self.name_in = discord.ui.InputText(
            placeholder="e.g. Moderator, Event Host, Helper",
            value=existing.name if existing else "",
            max_length=60,
        )
        self.desc_in = discord.ui.InputText(
            placeholder="Short summary shown under the position title",
            value=existing.description if existing else "",
            max_length=200,
            required=False,
        )
        self.emoji_in = discord.ui.InputText(
            placeholder="Optional emoji (🛡️ or <:name:id>)",
            value=existing.emoji if existing else "",
            max_length=64,
            required=False,
        )
        self.qs_in = discord.ui.InputText(
            style=discord.InputTextStyle.paragraph,
            placeholder="One question per line (1 to 5 questions)",
            value="\n".join(existing.questions)
            if existing
            else "Why do you want to join the team?\nWhat is your timezone and weekly availability?\nTell us about any relevant experience.",
            max_length=450,
        )

        super().__init__(
            discord.ui.Label("Position / Form Name", self.name_in),
            discord.ui.Label("Short Description", self.desc_in),
            discord.ui.Label("Button Emoji", self.emoji_in),
            discord.ui.Label("Questions (1 per line, max 5)", self.qs_in),
            title="Edit Form" if existing else "New Application Form",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        qs = [line.strip() for line in (self.qs_in.value or "").splitlines() if line.strip()][:5]
        if not qs:
            return await interaction.response.send_message(
                view=ui.err("Add at least 1 question (one per line)."),
                ephemeral=True,
            )
        raw_em = (self.emoji_in.value or "").strip()
        if raw_em and parse_safe_emoji(raw_em) is None:
            return await interaction.response.send_message(
                view=ui.err("Invalid emoji — use a standard Unicode emoji or `<:name:id>`."),
                ephemeral=True,
            )
        form = get_app_store(self.bot).upsert_form(
            self.guild_id,
            self.name_in.value or "Application",
            self.desc_in.value or "",
            qs,
            form_id=self.existing.form_id if self.existing else None,
            emoji_str=raw_em,
        )
        synced = await sync_live_app_panel(self.bot, interaction.guild)
        if self.studio is not None:
            self.studio.active_form_id = form.form_id
            note = f"Saved **{form.name}**" + (" and updated live panel." if synced else ".")
            await self.studio.refresh(interaction, status=note)
        else:
            await interaction.response.send_message(
                view=ui.ok(f"Saved form **{form.name}** (`{len(form.questions)}` questions)."),
                ephemeral=True,
            )


class PanelDesignModal(discord.ui.DesignerModal):
    def __init__(self, bot, *, guild_id: int, studio: "AppStudioView"):
        self.bot = bot
        self.guild_id = guild_id
        self.studio = studio
        cfg = get_app_store(bot).get_panel_config(guild_id)
        cur_hex = f"{cfg.color:06X}" if cfg.color is not None else "none"

        self.title_in = discord.ui.InputText(value=cfg.title, max_length=120)
        self.desc_in = discord.ui.InputText(
            style=discord.InputTextStyle.paragraph,
            value=cfg.description,
            max_length=1000,
            required=False,
        )
        self.footer_in = discord.ui.InputText(value=cfg.footer, max_length=160, required=False)
        self.color_in = discord.ui.RadioGroup(
            options=[
                discord.RadioGroupOption(label=lbl, value=val, default=(cur_hex == val))
                for lbl, val in _PANEL_COLORS
            ],
            required=False,
        )
        self.banner_up = discord.ui.FileUpload(min_values=0, max_values=1, required=False)

        super().__init__(
            discord.ui.Label("Panel Title", self.title_in),
            discord.ui.Label("Intro Paragraph", self.desc_in),
            discord.ui.Label("Subtle Footer Note", self.footer_in),
            discord.ui.Label("Card Accent Style", self.color_in),
            discord.ui.Label("Optional Banner Image", self.banner_up),
            title="Application Panel Design",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        pick = self.color_in.value
        color: int | None = None if (not pick or pick == "none") else int(pick, 16)
        up = self.banner_up.values or []
        kwargs: dict = {
            "title": (self.title_in.value or "Applications").strip(),
            "description": (self.desc_in.value or "").strip(),
            "footer": (self.footer_in.value or "").strip(),
            "color": color,
        }
        if up:
            kwargs["banner_url"] = up[0].url
        get_app_store(self.bot).update_panel_config(self.guild_id, **kwargs)
        synced = await sync_live_app_panel(self.bot, interaction.guild)
        note = "Updated panel design" + (" and refreshed live message." if synced else ".")
        await self.studio.refresh(interaction, status=note)


class ApplySubmitModal(discord.ui.DesignerModal):
    def __init__(self, bot, *, form: AppForm):
        self.bot = bot
        self.form = form
        self.fields: list[tuple[str, discord.ui.InputText]] = []
        children: list[discord.ui.Label] = []

        for q in form.questions[:5]:
            inp = discord.ui.InputText(
                style=discord.InputTextStyle.paragraph if len(form.questions) <= 3 else discord.InputTextStyle.short,
                placeholder="Type your response...",
                max_length=450,
            )
            self.fields.append((q, inp))
            children.append(discord.ui.Label(q[:45], inp, description=q if len(q) > 45 else None))

        super().__init__(*children, title=f"Apply · {form.name}"[:45])

    async def callback(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return await interaction.response.send_message(view=ui.err("Guild only."), ephemeral=True)

        await interaction.response.defer(ephemeral=True)
        store = get_app_store(self.bot)
        # Re-fetch fresh form from DB so role/review channel edits after posting ALWAYS apply!
        fresh_form = store.get_form(self.form.form_id) or self.form
        answers = [(q, (inp.value or "").strip() or "*no answer*") for q, inp in self.fields]
        sub = store.create_submission(
            guild_id=interaction.guild.id,
            form=fresh_form,
            user_id=interaction.user.id,
            answers=answers,
        )

        review_ch = (
            interaction.guild.get_channel(fresh_form.review_channel_id)
            if fresh_form.review_channel_id
            else None
        )
        if isinstance(review_ch, discord.TextChannel):
            review_view = AppReviewView(self.bot, sub_id=sub.sub_id, guild_id=interaction.guild.id)
            try:
                msg = await review_ch.send(
                    view=review_view,
                    allowed_mentions=discord.AllowedMentions(roles=bool(fresh_form.ping_role_id), users=True),
                )
                store.bind_submission_message(sub.sub_id, review_ch.id, msg.id)
                review_view.track(msg)
            except discord.HTTPException:
                pass

        await interaction.followup.send(
            view=discord.ui.DesignerView(
                discord.ui.Container(
                    discord.ui.TextDisplay(
                        f"## Application Submitted\n"
                        f"> Your **{fresh_form.name}** application (`#{sub.sub_id}`) has been sent to staff for review.\n"
                        f"-# You'll receive a DM once a decision is made."
                    ),
                    color=ui.GREEN,
                )
            ),
            ephemeral=True,
        )


class DecisionModal(discord.ui.DesignerModal):
    def __init__(self, bot, *, sub_id: int, status: str, parent: "AppReviewView"):
        self.bot = bot
        self.sub_id = sub_id
        self.status = status
        self.parent = parent

        self.note_in = discord.ui.InputText(
            style=discord.InputTextStyle.paragraph,
            placeholder="Optional feedback sent to the applicant via DM...",
            max_length=400,
            required=False,
        )
        self.notify = discord.ui.Checkbox(default=True)

        label_map = {"accepted": "Accept", "denied": "Deny", "interview": "Move to Interview"}
        super().__init__(
            discord.ui.Label("Staff Note / Feedback", self.note_in),
            discord.ui.Label("DM Applicant", self.notify, description="Send a status card to the applicant"),
            title=f"{label_map.get(status, 'Review')} Application #{sub_id}",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        store = get_app_store(self.bot)
        sub = store.decide_submission(
            self.sub_id,
            self.status,
            interaction.user.id,
            self.note_in.value or "",
        )
        if not sub:
            return await interaction.response.send_message(view=ui.err("Submission not found."), ephemeral=True)

        role_note = ""
        if self.status == "accepted" and interaction.guild:
            form = store.get_form(sub.form_id)
            member = interaction.guild.get_member(sub.user_id)
            if form and form.accept_role_id and member and interaction.guild.me:
                role = interaction.guild.get_role(form.accept_role_id)
                if role and role < interaction.guild.me.top_role and not role.managed:
                    try:
                        await member.add_roles(role, reason=f"Application #{sub.sub_id} accepted")
                        role_note = f"\n> - Granted {role.mention}"
                    except discord.HTTPException:
                        pass

        await self.parent.renew(interaction, sub_id=sub.sub_id, guild_id=interaction.guild_id)

        if self.notify.value and interaction.guild:
            member = interaction.guild.get_member(sub.user_id)
            if member:
                st_label, color = _STATUS_STYLE.get(self.status, ("Updated", None))
                dm_lines = [
                    f"# Application Update",
                    f"Your **{sub.form_name}** application in **{interaction.guild.name}** was updated.",
                    "",
                    f"> **Status** · {st_label}",
                ]
                if sub.review_note:
                    dm_lines.append(f"> - **Staff Note:** {sub.review_note}")
                if role_note:
                    dm_lines.append(role_note.strip())
                try:
                    await asyncio.wait_for(
                        member.send(
                            view=discord.ui.DesignerView(
                                discord.ui.Container(discord.ui.TextDisplay("\n".join(dm_lines)), color=color)
                            )
                        ),
                        timeout=2.0,
                    )
                except (discord.HTTPException, TimeoutError):
                    pass


# ── Persistent Public & Staff Review Views ───────────────────────────────────


class AppReviewView(ui.PersistentView):
    """Niko-style multi-container CV2 staff review dossier with Accept / Interview / Deny."""

    def build(self) -> None:
        sub_id = self.state.get("sub_id")
        store = get_app_store(self.bot)
        sub = store.get_submission(sub_id)
        form = store.get_form(sub.form_id) if sub else None

        status = sub.status if sub else "pending"
        st_label, color = _STATUS_STYLE.get(status, ("Pending Review", None))
        form_name = sub.form_name if sub else "Application"
        user_mention = f"<@{sub.user_id}>" if sub else "—"
        created = f"<t:{sub.created_at}:R>" if sub else "—"
        ping_line = f"\n<@&{form.ping_role_id}>" if (form and form.ping_role_id and status == "pending") else ""

        avatar_url = None
        if sub:
            g = self.bot.get_guild(sub.guild_id)
            u = (g.get_member(sub.user_id) if g else None) or self.bot.get_user(sub.user_id)
            if u:
                avatar_url = u.display_avatar.url

        header_text = discord.ui.TextDisplay(
            f"# {form_name} · #{sub_id or '—'}\n"
            f"Applicant {user_mention} · Submitted {created}\n"
            f"-# Status: {st_label}"
            f"{ping_line}"
        )
        header: discord.ui.ViewItem = (
            discord.ui.Section(header_text, accessory=discord.ui.Thumbnail(avatar_url))
            if avatar_url
            else header_text
        )
        self.add_item(discord.ui.Container(header, color=color))

        qa_blocks: list[str] = []
        if sub:
            for idx, (q, a) in enumerate(sub.answers, start=1):
                qa_blocks.append(f"> **{idx}. {_clean_question(q)}**\n{_clean_answer_lines(a)}")
        qa_text = "\n\n".join(qa_blocks)[:2400] or "> *No responses recorded.*"

        decided = status in ("accepted", "denied")
        accept_btn = discord.ui.Button(
            label="Accept",
            emoji=emoji.obj("ok"),
            style=discord.ButtonStyle.success,
            custom_id="aiko:apps:accept",
            disabled=decided,
        )
        accept_btn.callback = self._on_accept

        interview_btn = discord.ui.Button(
            label="Interview",
            emoji=emoji.obj("clock"),
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:apps:interview",
            disabled=decided,
        )
        interview_btn.callback = self._on_interview

        deny_btn = discord.ui.Button(
            label="Deny",
            emoji=emoji.obj("close"),
            style=discord.ButtonStyle.danger,
            custom_id="aiko:apps:deny",
            disabled=decided,
        )
        deny_btn.callback = self._on_deny

        body_items: list[discord.ui.ViewItem] = [
            discord.ui.TextDisplay("## Responses"),
            discord.ui.Separator(divider=True, spacing=discord.SeparatorSpacingSize.large),
            discord.ui.TextDisplay(qa_text),
            discord.ui.Separator(divider=True, spacing=discord.SeparatorSpacingSize.small),
        ]
        if sub and sub.reviewer_id:
            note_part = f" — *{discord.utils.escape_markdown(sub.review_note)}*" if sub.review_note else ""
            body_items.append(discord.ui.TextDisplay(f"-# Reviewed by <@{sub.reviewer_id}>{note_part}"))
        body_items.append(discord.ui.ActionRow(accept_btn, interview_btn, deny_btn))
        self.add_item(discord.ui.Container(*body_items, color=color))

    def _resolve_sub(self, interaction: discord.Interaction) -> AppSubmission | None:
        store = get_app_store(self.bot)
        sub_id = self.state.get("sub_id")
        if sub_id:
            return store.get_submission(sub_id)
        if interaction.message:
            return store.get_submission_by_message(interaction.message.id)
        return None

    async def _open_decision(self, interaction: discord.Interaction, status: str) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        sub = self._resolve_sub(interaction)
        if not sub:
            return await interaction.response.send_message(view=ui.err("Submission not found."), ephemeral=True)
        await interaction.response.send_modal(
            DecisionModal(self.bot, sub_id=sub.sub_id, status=status, parent=self)
        )

    async def _on_accept(self, interaction: discord.Interaction) -> None:
        await self._open_decision(interaction, "accepted")

    async def _on_interview(self, interaction: discord.Interaction) -> None:
        await self._open_decision(interaction, "interview")

    async def _on_deny(self, interaction: discord.Interaction) -> None:
        await self._open_decision(interaction, "denied")


class AppApplyPanelView(ui.PersistentView):
    """Public persistent Niko-style CV2 application portal (inline Apply buttons + >7 select fallback)."""

    def build(self) -> None:
        guild_id = self.state.get("guild_id")
        if not guild_id:
            # Boot fallback: register all 7 inline Apply buttons + select fallback (<= 30 CV2 nodes)
            rows: list[discord.ui.ViewItem] = [discord.ui.TextDisplay("# Applications")]
            for slot in range(_MAX_INLINE_FORMS):
                b = discord.ui.Button(label="Apply", style=discord.ButtonStyle.secondary, custom_id=f"aiko:apps:apply_slot:{slot}")
                b.callback = self._make_slot(slot)
                rows.append(discord.ui.Section(discord.ui.TextDisplay("Position"), accessory=b))
            sel = discord.ui.Select(
                placeholder="Choose a position...",
                options=[discord.SelectOption(label="Position", value="0")],
                custom_id="aiko:apps:apply_select",
            )
            sel.callback = self._on_pick
            rows.append(discord.ui.ActionRow(sel))
            self.add_item(discord.ui.Container(*rows, color=None))
            return

        store = get_app_store(self.bot)
        cfg = store.get_panel_config(guild_id)
        forms = store.list_forms(guild_id, only_enabled=True)
        for container in _build_app_panel_containers(
            cfg,
            forms,
            preview=False,
            slot_callback_factory=self._make_slot,
            select_callback=self._on_pick,
        ):
            self.add_item(container)

    def _make_slot(self, slot: int):
        async def _cb(interaction: discord.Interaction) -> None:
            forms = get_app_store(self.bot).list_forms(interaction.guild_id, only_enabled=True)
            if not 0 <= slot < len(forms):
                return await interaction.response.send_message(
                    view=ui.err("That application form is no longer open."),
                    ephemeral=True,
                )
            await interaction.response.send_modal(ApplySubmitModal(self.bot, form=forms[slot]))

        return _cb

    async def _on_pick(self, interaction: discord.Interaction) -> None:
        vals = interaction.data.get("values") or []
        if not vals or not vals[0].isdigit():
            return await interaction.response.send_message(view=ui.warn("No forms open."), ephemeral=True)
        form = get_app_store(self.bot).get_form(int(vals[0]))
        if not form or form.guild_id != interaction.guild_id or not form.enabled:
            return await interaction.response.send_message(
                view=ui.err("That application form is no longer open."),
                ephemeral=True,
            )
        await interaction.response.send_modal(ApplySubmitModal(self.bot, form=form))


# ── Live-Preview Interactive Applications Studio ─────────────────────────────


class AppStudioView(discord.ui.DesignerView):
    """
    Live-preview CV2 Applications Studio.
    Supports editing forms, Accept Role, Ping Role, Review Channel, AND Panel Destination Channel
    both BEFORE and AFTER posting, with automatic in-place live panel updates!
    """

    def __init__(
        self,
        bot,
        *,
        owner_id: int,
        guild_id: int,
        channel_id: int,
        active_form_id: int | None = None,
        tab: str = "forms",
        status: str = "",
    ):
        super().__init__(timeout=900)
        self.bot = bot
        self.owner_id = owner_id
        self.guild_id = guild_id
        self.channel_id = channel_id
        self.active_form_id = active_form_id
        self.tab = tab  # forms | routing | panel
        self.status = status
        self._build()

    def _active_form(self, forms: list[AppForm]) -> AppForm | None:
        if not forms:
            return None
        if self.active_form_id:
            found = next((f for f in forms if f.form_id == self.active_form_id), None)
            if found:
                return found
        self.active_form_id = forms[0].form_id
        return forms[0]

    def _build(self) -> None:
        self.clear_items()
        store = get_app_store(self.bot)
        cfg = store.get_panel_config(self.guild_id)
        all_forms = store.list_forms(self.guild_id)
        open_forms = [f for f in all_forms if f.enabled]
        active = self._active_form(all_forms)

        # Container 1: Compact Live Preview of the public Niko-style panel
        preview_containers = _build_app_panel_containers(cfg, open_forms, preview=True)
        # Merge preview into a single clean preview container to keep studio well below 40 nodes
        p_items: list[discord.ui.ViewItem] = [
            discord.ui.TextDisplay(
                f"# {cfg.title}\n"
                + (f"{cfg.description}\n" if cfg.description else "")
                + f"-# LIVE PREVIEW · {len(open_forms)} open position(s)"
            ),
            discord.ui.Separator(divider=True, spacing=discord.SeparatorSpacingSize.large),
        ]
        if not open_forms:
            p_items.append(discord.ui.TextDisplay("> *Create a form below to preview open positions.*"))
        else:
            for idx, f in enumerate(open_forms[:3], start=1):
                em = parse_safe_emoji(f.emoji)
                em_p = f"{em} " if em else ""
                desc = f"\n> - {f.description}" if f.description else ""
                p_items.append(
                    discord.ui.Section(
                        discord.ui.TextDisplay(f"> **{idx}. {em_p}{f.name}**{desc}"),
                        accessory=discord.ui.Button(label="Apply", emoji=em, style=discord.ButtonStyle.secondary, disabled=True),
                    )
                )
            if len(open_forms) > 3:
                p_items.append(discord.ui.TextDisplay(f"-# +{len(open_forms) - 3} more position(s) shown when posted"))
        if cfg.banner_url.startswith(("http://", "https://")):
            p_items.append(discord.ui.MediaGallery(discord.MediaGalleryItem(cfg.banner_url)))
        self.add_item(discord.ui.Container(*p_items, color=cfg.color))
        del preview_containers

        # Container 2: Tabbed Studio Controls
        has_live = bool(cfg.panel_channel_id and cfg.panel_message_id)
        dest_ch = cfg.panel_channel_id or self.channel_id
        pub_btn = discord.ui.Button(
            label="Update Live Panel" if has_live else "Publish Panel",
            emoji=emoji.obj("send"),
            style=discord.ButtonStyle.success,
            disabled=not open_forms,
        )
        pub_btn.callback = self._on_publish

        status_line = f"\n*{self.status}*" if self.status else ""
        deck: list[discord.ui.ViewItem] = [
            discord.ui.Section(
                discord.ui.TextDisplay(
                    f"## Applications Studio\n"
                    f"-# Destination <#{dest_ch}> · {len(all_forms)} form(s) ({len(open_forms)} open)"
                    f"{status_line}"
                ),
                accessory=pub_btn,
            ),
            discord.ui.Separator(divider=True, spacing=discord.SeparatorSpacingSize.small),
        ]

        # Tabs
        tab_btns: list[discord.ui.Button] = []
        for lbl, key in (("Forms", "forms"), ("Roles & Channels", "routing"), ("Panel & Destination", "panel")):
            b = discord.ui.Button(
                label=lbl,
                style=discord.ButtonStyle.success if self.tab == key else discord.ButtonStyle.secondary,
            )
            b.callback = self._make_tab(key)
            tab_btns.append(b)
        deck.append(discord.ui.ActionRow(*tab_btns))

        if self.tab == "forms":
            if all_forms:
                sel = discord.ui.Select(
                    placeholder="Select a form to edit...",
                    options=[
                        discord.SelectOption(
                            label=f.name[:100],
                            value=str(f.form_id),
                            description=f"{'Open' if f.enabled else 'Closed'} · {len(f.questions)} questions",
                            emoji=parse_safe_emoji(f.emoji),
                            default=bool(active and f.form_id == active.form_id),
                        )
                        for f in all_forms[:25]
                    ],
                )
                sel.callback = self._on_pick_form
                deck.append(discord.ui.ActionRow(sel))

            if active:
                rch = f"<#{active.review_channel_id}>" if active.review_channel_id else "*not set*"
                arole = f"<@&{active.accept_role_id}>" if active.accept_role_id else "*none*"
                prole = f"<@&{active.ping_role_id}>" if active.ping_role_id else "*none*"
                qs_md = "\n".join(f"> {i}. {q}" for i, q in enumerate(active.questions, start=1))
                deck.append(
                    discord.ui.TextDisplay(
                        f"**{active.name}** (`{'Open' if active.enabled else 'Closed'}`)\n"
                        f"-# Review {rch} · Accept Role {arole} · Staff Ping {prole}\n"
                        f"{qs_md}"
                    )
                )

            new_btn = discord.ui.Button(label="New Form", emoji=emoji.obj("add"), style=discord.ButtonStyle.success)
            new_btn.callback = self._on_new

            edit_btn = discord.ui.Button(label="Edit Form", emoji=emoji.obj("edit"), style=discord.ButtonStyle.secondary, disabled=active is None)
            edit_btn.callback = self._on_edit

            tog_btn = discord.ui.Button(
                label="Close" if (active and active.enabled) else "Reopen",
                style=discord.ButtonStyle.secondary,
                disabled=active is None,
            )
            tog_btn.callback = self._on_toggle

            del_btn = discord.ui.Button(label="Delete", emoji=emoji.obj("delete"), style=discord.ButtonStyle.danger, disabled=active is None)
            del_btn.callback = self._on_delete

            deck.append(discord.ui.ActionRow(new_btn, edit_btn, tog_btn, del_btn))

        elif self.tab == "routing":
            if not active:
                deck.append(discord.ui.TextDisplay("> *Create a form on the **Forms** tab first.*"))
            else:
                rch = f"<#{active.review_channel_id}>" if active.review_channel_id else "*not set*"
                arole = f"<@&{active.accept_role_id}>" if active.accept_role_id else "*none*"
                prole = f"<@&{active.ping_role_id}>" if active.ping_role_id else "*none*"
                deck.append(
                    discord.ui.TextDisplay(
                        f"**Editing Routing for `{active.name}`**\n"
                        f"-# Review Channel {rch} · Accept Role {arole} · Ping Role {prole}"
                    )
                )

                rev_sel = discord.ui.ChannelSelect(
                    placeholder="Set Review Channel (where submissions are sent)...",
                    channel_types=[discord.ChannelType.text],
                )
                rev_sel.callback = self._on_review_channel

                acc_sel = discord.ui.RoleSelect(placeholder="Set Accept Role (auto-granted on Accept)...")
                acc_sel.callback = self._on_accept_role

                ping_sel = discord.ui.RoleSelect(placeholder="Set Staff Ping Role (optional)...")
                ping_sel.callback = self._on_ping_role

                clr_acc = discord.ui.Button(label="Clear Accept Role", style=discord.ButtonStyle.secondary, disabled=active.accept_role_id is None)
                clr_acc.callback = self._on_clear_accept

                clr_ping = discord.ui.Button(label="Clear Ping Role", style=discord.ButtonStyle.secondary, disabled=active.ping_role_id is None)
                clr_ping.callback = self._on_clear_ping

                deck.extend(
                    [
                        discord.ui.ActionRow(rev_sel),
                        discord.ui.ActionRow(acc_sel),
                        discord.ui.ActionRow(ping_sel),
                        discord.ui.ActionRow(clr_acc, clr_ping),
                    ]
                )

        else:  # panel & destination channel
            live_str = (
                f"<#{cfg.panel_channel_id}> (`{cfg.panel_message_id}`)"
                if has_live
                else f"Not posted yet (will post to <#{dest_ch}>)"
            )
            deck.append(discord.ui.TextDisplay(f"**Live Panel Status**\n-# {live_str}"))

            dest_sel = discord.ui.ChannelSelect(
                placeholder="Pick Destination Channel (where public panel posts)...",
                channel_types=[discord.ChannelType.text, discord.ChannelType.news],
            )
            dest_sel.callback = self._on_dest_channel

            design_btn = discord.ui.Button(label="Edit Title, Intro & Banner", emoji=emoji.obj("edit"), style=discord.ButtonStyle.secondary)
            design_btn.callback = self._on_design

            repost_btn = discord.ui.Button(
                label="Post Fresh Copy in Destination",
                emoji=emoji.obj("send"),
                style=discord.ButtonStyle.secondary,
                disabled=not open_forms,
            )
            repost_btn.callback = self._on_repost

            deck.extend(
                [
                    discord.ui.ActionRow(dest_sel),
                    discord.ui.ActionRow(design_btn, repost_btn),
                ]
            )

        self.add_item(discord.ui.Container(*deck, color=None))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(view=ui.err("Only the admin who opened this studio can edit it."), ephemeral=True)
            return False
        if not (isinstance(interaction.user, discord.Member) and interaction.user.guild_permissions.manage_guild):
            await interaction.response.send_message(view=ui.err("Missing permissions: `manage_guild`."), ephemeral=True)
            return False
        return True

    async def refresh(self, interaction: discord.Interaction, *, tab: str | None = None, status: str = "") -> None:
        if tab is not None:
            self.tab = tab
        self.status = status
        self._build()
        if interaction.response.is_done():
            await interaction.edit_original_response(view=self)
        else:
            await interaction.response.edit_message(view=self)

    def _make_tab(self, key: str):
        async def _cb(interaction: discord.Interaction) -> None:
            await self.refresh(interaction, tab=key)

        return _cb

    async def _on_pick_form(self, interaction: discord.Interaction) -> None:
        vals = interaction.data.get("values") or []
        if vals and vals[0].isdigit():
            self.active_form_id = int(vals[0])
            await self.refresh(interaction)

    async def _on_new(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(FormBuilderModal(self.bot, guild_id=self.guild_id, studio=self))

    async def _on_edit(self, interaction: discord.Interaction) -> None:
        form = self._active_form(get_app_store(self.bot).list_forms(self.guild_id))
        if form:
            await interaction.response.send_modal(
                FormBuilderModal(self.bot, guild_id=self.guild_id, studio=self, existing=form)
            )

    async def _on_toggle(self, interaction: discord.Interaction) -> None:
        store = get_app_store(self.bot)
        form = self._active_form(store.list_forms(self.guild_id))
        if form:
            updated = store.update_form_targets(form.form_id, enabled=not form.enabled)
            synced = await sync_live_app_panel(self.bot, interaction.guild)
            st = "reopened" if (updated and updated.enabled) else "closed"
            await self.refresh(interaction, status=f"**{form.name}** {st}" + (" · live panel updated." if synced else "."))

    async def _on_delete(self, interaction: discord.Interaction) -> None:
        store = get_app_store(self.bot)
        form = self._active_form(store.list_forms(self.guild_id))
        if form:
            name = form.name
            store.delete_form(self.guild_id, form.form_id)
            self.active_form_id = None
            synced = await sync_live_app_panel(self.bot, interaction.guild)
            await self.refresh(interaction, status=f"Deleted **{name}**" + (" · live panel updated." if synced else "."))

    async def _on_review_channel(self, interaction: discord.Interaction) -> None:
        store = get_app_store(self.bot)
        form = self._active_form(store.list_forms(self.guild_id))
        vals = interaction.data.get("values") or []
        if form and vals:
            store.update_form_targets(form.form_id, review_channel_id=int(vals[0]))
            await self.refresh(interaction, status=f"Review channel for **{form.name}** set to <#{vals[0]}>.")

    async def _on_accept_role(self, interaction: discord.Interaction) -> None:
        store = get_app_store(self.bot)
        form = self._active_form(store.list_forms(self.guild_id))
        vals = interaction.data.get("values") or []
        if form and vals:
            store.update_form_targets(form.form_id, accept_role_id=int(vals[0]))
            await self.refresh(interaction, status=f"Accept role for **{form.name}** set to <@&{vals[0]}>.")

    async def _on_ping_role(self, interaction: discord.Interaction) -> None:
        store = get_app_store(self.bot)
        form = self._active_form(store.list_forms(self.guild_id))
        vals = interaction.data.get("values") or []
        if form and vals:
            store.update_form_targets(form.form_id, ping_role_id=int(vals[0]))
            await self.refresh(interaction, status=f"Staff ping role for **{form.name}** set to <@&{vals[0]}>.")

    async def _on_clear_accept(self, interaction: discord.Interaction) -> None:
        store = get_app_store(self.bot)
        form = self._active_form(store.list_forms(self.guild_id))
        if form:
            store.update_form_targets(form.form_id, accept_role_id=None)
            await self.refresh(interaction, status=f"Cleared Accept role for **{form.name}**.")

    async def _on_clear_ping(self, interaction: discord.Interaction) -> None:
        store = get_app_store(self.bot)
        form = self._active_form(store.list_forms(self.guild_id))
        if form:
            store.update_form_targets(form.form_id, ping_role_id=None)
            await self.refresh(interaction, status=f"Cleared Staff ping role for **{form.name}**.")

    async def _on_dest_channel(self, interaction: discord.Interaction) -> None:
        vals = interaction.data.get("values") or []
        if vals:
            cid = int(vals[0])
            self.channel_id = cid
            get_app_store(self.bot).update_panel_config(self.guild_id, panel_channel_id=cid)
            await self.refresh(interaction, status=f"Destination channel set to <#{cid}>.")

    async def _on_design(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(PanelDesignModal(self.bot, guild_id=self.guild_id, studio=self))

    async def _publish_or_update(self, interaction: discord.Interaction, *, force_new: bool = False) -> None:
        if not interaction.guild:
            return
        await interaction.response.defer(ephemeral=True)
        store = get_app_store(self.bot)
        cfg = store.get_panel_config(self.guild_id)
        dest_id = cfg.panel_channel_id or self.channel_id

        # If already live in the same destination channel and not forcing a repost, edit in-place!
        if not force_new and cfg.panel_channel_id == dest_id and cfg.panel_message_id:
            if await sync_live_app_panel(self.bot, interaction.guild):
                await self.refresh(interaction, status=f"Updated live panel in <#{dest_id}>.")
                return

        ch = interaction.guild.get_channel(dest_id)
        if not isinstance(ch, (discord.TextChannel, discord.Thread)):
            return await interaction.followup.send(view=ui.err("Destination channel is unavailable."), ephemeral=True)

        panel = AppApplyPanelView(self.bot, guild_id=self.guild_id)
        try:
            msg = await ch.send(view=panel)
        except discord.HTTPException as err:
            return await interaction.followup.send(view=ui.err(f"Couldn't post panel (`{err.status}`)."), ephemeral=True)

        store.update_panel_config(self.guild_id, panel_channel_id=ch.id, panel_message_id=msg.id)
        panel.track(msg)
        await self.refresh(interaction, status=f"Published live panel in {ch.mention}!")
        jump = discord.ui.Button(label="Jump to Panel", style=discord.ButtonStyle.link, url=msg.jump_url)
        await interaction.followup.send(
            view=ui.card(f"{emoji.get('ok')} Application Panel Live", f"Posted in {ch.mention}. Any edits you make in `/applications` will update it in place.", color=ui.GREEN, actions=[jump]),
            ephemeral=True,
        )

    async def _on_publish(self, interaction: discord.Interaction) -> None:
        await self._publish_or_update(interaction, force_new=False)

    async def _on_repost(self, interaction: discord.Interaction) -> None:
        await self._publish_or_update(interaction, force_new=True)
