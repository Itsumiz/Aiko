import asyncio

import discord

from core import emoji, ui
from modules.applications._store import AppForm, AppSubmission, get_app_store

_STATUS_STYLE: dict[str, tuple[str, int]] = {
    "pending": ("Pending Review", ui.ACCENT),
    "interview": ("Interview Stage", ui.YELLOW),
    "accepted": ("Accepted", ui.GREEN),
    "denied": ("Denied", ui.RED),
}


class FormBuilderModal(discord.ui.DesignerModal):
    def __init__(self, bot, *, guild_id: int, parent: "AppSetupView | None" = None, existing: AppForm | None = None):
        self.bot = bot
        self.guild_id = guild_id
        self.parent = parent

        self.name_in = discord.ui.InputText(
            placeholder="e.g. Moderator, Event Host, Helper",
            value=existing.name if existing else "",
            max_length=60,
        )
        self.desc_in = discord.ui.InputText(
            placeholder="Short summary shown on the application panel",
            value=existing.description if existing else "",
            max_length=200,
            required=False,
        )
        self.qs_in = discord.ui.InputText(
            style=discord.InputTextStyle.paragraph,
            placeholder="One question per line (1 to 5 questions)",
            value="\n".join(existing.questions) if existing else "Why do you want to join?\nWhat is your timezone & availability?\nAny prior experience?",
            max_length=450,
        )

        super().__init__(
            discord.ui.Label("Form Name", self.name_in),
            discord.ui.Label("Description", self.desc_in),
            discord.ui.Label("Questions (1 per line, max 5)", self.qs_in),
            title="Configure Application Form",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        qs = [line.strip() for line in (self.qs_in.value or "").splitlines() if line.strip()][:5]
        if not qs:
            return await interaction.response.send_message(
                view=ui.err("Add at least 1 question (one per line)."),
                ephemeral=True,
            )
        form = get_app_store(self.bot).upsert_form(
            self.guild_id,
            self.name_in.value or "Application",
            self.desc_in.value or "",
            qs,
        )
        if self.parent is not None:
            await self.parent.renew(interaction, guild_id=self.guild_id, form_id=form.form_id)
        else:
            await interaction.response.send_message(
                view=ui.ok(f"Saved form **{form.name}** (`{len(form.questions)}` questions)."),
                ephemeral=True,
            )


class ApplySubmitModal(discord.ui.DesignerModal):
    def __init__(self, bot, *, form: AppForm):
        self.bot = bot
        self.form = form
        self.fields: list[tuple[str, discord.ui.InputText]] = []
        children: list[discord.ui.Label] = []

        for idx, q in enumerate(form.questions[:5], start=1):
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
        answers = [(q, (inp.value or "").strip() or "*no answer*") for q, inp in self.fields]
        sub = store.create_submission(
            guild_id=interaction.guild.id,
            form=self.form,
            user_id=interaction.user.id,
            answers=answers,
        )

        review_ch = (
            interaction.guild.get_channel(self.form.review_channel_id)
            if self.form.review_channel_id
            else None
        )
        if isinstance(review_ch, discord.TextChannel):
            review_view = AppReviewView(self.bot, sub_id=sub.sub_id, guild_id=interaction.guild.id)
            try:
                msg = await review_ch.send(view=review_view)
                store.bind_submission_message(sub.sub_id, review_ch.id, msg.id)
                review_view.track(msg)
            except discord.HTTPException:
                pass

        await interaction.followup.send(
            view=ui.card(
                f"{emoji.get('ok')} Application Submitted",
                f"Your **{self.form.name}** application (`#{sub.sub_id}`) has been sent to staff for review.",
                color=ui.GREEN,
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
            discord.ui.Label("DM Applicant", self.notify, description="Send a CV2 status update card to the applicant"),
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
                        role_note = f"\nGranted {role.mention}"
                    except discord.HTTPException:
                        pass

        await self.parent.renew(interaction, sub_id=sub.sub_id, guild_id=interaction.guild_id)

        if self.notify.value and interaction.guild:
            member = interaction.guild.get_member(sub.user_id)
            if member:
                st_label, color = _STATUS_STYLE.get(self.status, ("Updated", ui.ACCENT))
                dm_body = (
                    f"**Server** {interaction.guild.name}\n"
                    f"**Form** {sub.form_name} (`#{sub.sub_id}`)\n"
                    f"**Decision** {st_label}"
                    + (f"\n**Note** {sub.review_note}" if sub.review_note else "")
                    + role_note
                )
                try:
                    await asyncio.wait_for(
                        member.send(view=ui.card(f"{emoji.get('tickets')} Application Update", dm_body, color=color)),
                        timeout=2.0,
                    )
                except (discord.HTTPException, TimeoutError):
                    pass


class AppReviewView(ui.PersistentView):
    """Multi-container CV2 staff review dossier with Accept / Interview / Deny buttons."""

    def build(self) -> None:
        sub_id = self.state.get("sub_id")
        store = get_app_store(self.bot)
        sub = store.get_submission(sub_id)

        status = sub.status if sub else "pending"
        st_label, color = _STATUS_STYLE.get(status, ("Pending", ui.ACCENT))
        form_name = sub.form_name if sub else "Application"
        user_mention = f"<@{sub.user_id}>" if sub else "—"
        created = f"<t:{sub.created_at}:R>" if sub else "—"

        avatar_url = None
        if sub:
            g = self.bot.get_guild(sub.guild_id)
            u = (g.get_member(sub.user_id) if g else None) or self.bot.get_user(sub.user_id)
            if u:
                avatar_url = u.display_avatar.url

        header_text = discord.ui.TextDisplay(
            f"### {emoji.get('tickets')} {form_name} · #{sub_id or '—'}\n"
            f"**Applicant** {user_mention} · **Status** `{st_label}` · **Submitted** {created}"
        )
        header: discord.ui.ViewItem = (
            discord.ui.Section(header_text, accessory=discord.ui.Thumbnail(avatar_url))
            if avatar_url
            else header_text
        )

        qa_blocks: list[str] = []
        if sub:
            for idx, (q, a) in enumerate(sub.answers, start=1):
                qa_blocks.append(f"**{idx}. {q}**\n{a[:420]}")
        qa_text = "\n\n".join(qa_blocks)[:2400] or "*No responses recorded.*"

        self.add_item(
            discord.ui.Container(
                header,
                discord.ui.Separator(),
                discord.ui.TextDisplay(qa_text),
                color=color,
            )
        )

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

        foot_lines: list[discord.ui.ViewItem] = []
        if sub and sub.reviewer_id:
            note_part = f" · *{sub.review_note}*" if sub.review_note else ""
            foot_lines.append(
                discord.ui.TextDisplay(f"**Reviewed by** <@{sub.reviewer_id}>{note_part}")
            )
        foot_lines.append(discord.ui.ActionRow(accept_btn, interview_btn, deny_btn))
        self.add_item(discord.ui.Container(*foot_lines, color=color))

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
    """Public persistent CV2 application portal with StringSelect form picker."""

    def build(self) -> None:
        guild_id = self.state.get("guild_id")
        forms = get_app_store(self.bot).list_forms(guild_id, only_enabled=True)

        lines = [
            f"• **{f.name}**" + (f" — {f.description}" if f.description else "")
            for f in forms[:10]
        ]
        body = "\n".join(lines) if lines else "*No open applications right now.*"

        options = [
            discord.SelectOption(
                label=f.name[:100],
                value=str(f.form_id),
                description=(f.description or f"{len(f.questions)} questions")[:100],
            )
            for f in forms[:25]
        ] or [discord.SelectOption(label="No open forms", value="none")]

        sel = discord.ui.Select(
            placeholder="Choose an application to fill out...",
            options=options,
            disabled=not forms,
            custom_id="aiko:apps:apply_select",
        )
        sel.callback = self._on_pick

        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(f"### {emoji.get('tickets')} Server Applications\n{body}"),
                discord.ui.Separator(),
                discord.ui.ActionRow(sel),
                discord.ui.TextDisplay("-# Select a position below to open the form"),
                color=ui.ACCENT,
            )
        )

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


class AppSetupView(ui.PersistentView):
    """Interactive CV2 form studio for creating forms, setting review channels, and posting panels."""

    def build(self) -> None:
        guild_id = self.state.get("guild_id")
        store = get_app_store(self.bot)
        forms = store.list_forms(guild_id)
        selected_id = self.state.get("form_id")
        active = next((f for f in forms if f.form_id == selected_id), forms[0] if forms else None)

        new_btn = discord.ui.Button(
            label="New Form",
            emoji=emoji.obj("add"),
            style=discord.ButtonStyle.success,
            custom_id="aiko:apps:new_form",
        )
        new_btn.callback = self._on_new

        post_btn = discord.ui.Button(
            label="Post Panel Here",
            emoji=emoji.obj("send"),
            style=discord.ButtonStyle.success,
            custom_id="aiko:apps:post_panel",
            disabled=not any(f.enabled for f in forms),
        )
        post_btn.callback = self._on_post

        items: list[discord.ui.ViewItem] = [
            discord.ui.Section(
                discord.ui.TextDisplay(
                    f"### {emoji.get('settings')} Applications Studio ({len(forms)})\n"
                    "Create custom forms, pick a review channel, and grant a role on accept."
                ),
                accessory=new_btn,
            )
        ]

        if forms:
            form_sel = discord.ui.Select(
                placeholder="Select a form to edit...",
                options=[
                    discord.SelectOption(
                        label=f.name[:100],
                        value=str(f.form_id),
                        description=f"{'Open' if f.enabled else 'Closed'} · {len(f.questions)} questions",
                        default=bool(active and f.form_id == active.form_id),
                    )
                    for f in forms[:25]
                ],
                custom_id="aiko:apps:pick_form",
            )
            form_sel.callback = self._on_select_form
            items.append(discord.ui.ActionRow(form_sel))

        if active:
            rch = f"<#{active.review_channel_id}>" if active.review_channel_id else "*not set*"
            arole = f"<@&{active.accept_role_id}>" if active.accept_role_id else "*none*"
            q_preview = "\n".join(f"`{i}.` {q}" for i, q in enumerate(active.questions, start=1))
            items.extend(
                [
                    discord.ui.Separator(),
                    discord.ui.TextDisplay(
                        f"**{active.name}** ({'Open' if active.enabled else 'Closed'})\n"
                        f"**Review Channel** {rch} · **Accept Role** {arole}\n"
                        f"{q_preview}"
                    ),
                ]
            )

            ch_sel = discord.ui.ChannelSelect(
                placeholder="Set review channel...",
                channel_types=[discord.ChannelType.text],
                custom_id="aiko:apps:set_channel",
            )
            ch_sel.callback = self._on_set_channel

            role_sel = discord.ui.RoleSelect(
                placeholder="Set auto-grant role on Accept...",
                custom_id="aiko:apps:set_role",
            )
            role_sel.callback = self._on_set_role

            edit_btn = discord.ui.Button(
                label="Edit Questions",
                emoji=emoji.obj("edit"),
                style=discord.ButtonStyle.secondary,
                custom_id="aiko:apps:edit_form",
            )
            edit_btn.callback = self._on_edit

            tog_btn = discord.ui.Button(
                label="Close Form" if active.enabled else "Reopen Form",
                emoji=emoji.obj("off" if active.enabled else "on"),
                style=discord.ButtonStyle.secondary,
                custom_id="aiko:apps:toggle_form",
            )
            tog_btn.callback = self._on_toggle

            del_btn = discord.ui.Button(
                label="Delete",
                emoji=emoji.obj("delete"),
                style=discord.ButtonStyle.danger,
                custom_id="aiko:apps:del_form",
            )
            del_btn.callback = self._on_delete

            items.extend(
                [
                    discord.ui.ActionRow(ch_sel),
                    discord.ui.ActionRow(role_sel),
                    discord.ui.ActionRow(edit_btn, tog_btn, post_btn, del_btn),
                ]
            )
        else:
            items.append(discord.ui.ActionRow(post_btn))

        self.add_item(discord.ui.Container(*items, color=ui.ACCENT))

    def _active_form(self, guild_id: int | None) -> AppForm | None:
        forms = get_app_store(self.bot).list_forms(guild_id)
        fid = self.state.get("form_id")
        return next((f for f in forms if f.form_id == fid), forms[0] if forms else None)

    async def _on_new(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        await interaction.response.send_modal(
            FormBuilderModal(self.bot, guild_id=interaction.guild_id, parent=self)
        )

    async def _on_select_form(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        vals = interaction.data.get("values") or []
        if vals and vals[0].isdigit():
            await self.renew(interaction, guild_id=interaction.guild_id, form_id=int(vals[0]))

    async def _on_set_channel(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        form = self._active_form(interaction.guild_id)
        vals = interaction.data.get("values") or []
        if form and vals:
            get_app_store(self.bot).update_form_targets(form.form_id, review_channel_id=int(vals[0]))
            await self.renew(interaction, guild_id=interaction.guild_id, form_id=form.form_id)

    async def _on_set_role(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        form = self._active_form(interaction.guild_id)
        vals = interaction.data.get("values") or []
        if form and vals:
            get_app_store(self.bot).update_form_targets(form.form_id, accept_role_id=int(vals[0]))
            await self.renew(interaction, guild_id=interaction.guild_id, form_id=form.form_id)

    async def _on_edit(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        form = self._active_form(interaction.guild_id)
        if form:
            await interaction.response.send_modal(
                FormBuilderModal(self.bot, guild_id=interaction.guild_id, parent=self, existing=form)
            )

    async def _on_toggle(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        form = self._active_form(interaction.guild_id)
        if form:
            get_app_store(self.bot).update_form_targets(form.form_id, enabled=not form.enabled)
            await self.renew(interaction, guild_id=interaction.guild_id, form_id=form.form_id)

    async def _on_delete(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        form = self._active_form(interaction.guild_id)
        if form:
            get_app_store(self.bot).delete_form(interaction.guild_id, form.form_id)
            await self.renew(interaction, guild_id=interaction.guild_id, form_id=None)

    async def _on_post(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        if not isinstance(interaction.channel, (discord.TextChannel, discord.Thread)):
            return await interaction.response.send_message(view=ui.err("Cannot post panel here."), ephemeral=True)
        panel = AppApplyPanelView(self.bot, guild_id=interaction.guild_id)
        msg = await interaction.channel.send(view=panel)
        panel.track(msg)
        await interaction.response.send_message(view=ui.ok("Application panel posted!"), ephemeral=True)
