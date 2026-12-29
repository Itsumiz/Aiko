import discord

from core import emoji, ui
from modules.mod._store import get_mod_store
from modules.modplus._store import get_modplus_store


class AddNoteModal(discord.ui.DesignerModal):
    def __init__(self, bot, *, guild_id: int, user_id: int, parent: "HistoryDossierView"):
        self.bot = bot
        self.guild_id = guild_id
        self.user_id = user_id
        self.parent = parent
        self.note_in = discord.ui.InputText(
            style=discord.InputTextStyle.paragraph,
            placeholder="Private staff note (never shown to the member)...",
            max_length=550,
        )
        super().__init__(discord.ui.Label("Moderator Note", self.note_in), title="Add Private Mod Note")

    async def callback(self, interaction: discord.Interaction) -> None:
        text = (self.note_in.value or "").strip()
        if not text:
            return await interaction.response.send_message(view=ui.err("Note cannot be empty."), ephemeral=True)
        get_modplus_store(self.bot).add_note(self.guild_id, self.user_id, interaction.user.id, text)
        await self.parent.refresh(interaction, tab="notes")


class HistoryDossierView(discord.ui.DesignerView):
    """Multi-container Components V2 moderation dossier combining cases, warnings, notes, and active tempbans."""

    def __init__(self, bot, *, guild_id: int, target: discord.abc.User, viewer_id: int, tab: str = "all"):
        super().__init__(timeout=600)
        self.bot = bot
        self.guild_id = guild_id
        self.target = target
        self.viewer_id = viewer_id
        self.tab = tab
        self._build()

    def _build(self) -> None:
        self.clear_items()
        mod_store = get_mod_store(self.bot)
        mp_store = get_modplus_store(self.bot)

        cases = [c for c in mod_store.list_cases(self.guild_id, target_id=self.target.id, limit=25)]
        warns = mod_store.list_warnings(self.guild_id, self.target.id)
        notes = mp_store.list_notes(self.guild_id, self.target.id)
        tban = mp_store.get_tempban(self.guild_id, self.target.id)

        tban_line = (
            f"\n{emoji.get('ban')} **Active Temp-Ban** expires <t:{tban.expires_at}:R> · *{tban.reason[:80]}*"
            if tban
            else ""
        )
        add_note_btn = discord.ui.Button(
            label="Add Note",
            emoji=emoji.obj("add"),
            style=discord.ButtonStyle.success,
        )
        add_note_btn.callback = self._on_add_note

        # Container 1: Member Summary Header
        self.add_item(
            discord.ui.Container(
                discord.ui.Section(
                    discord.ui.TextDisplay(
                        f"### {emoji.get('mod')} Mod Dossier · {self.target.display_name}\n"
                        f"`@{self.target.name}` (`{self.target.id}`)\n"
                        f"**Cases** `{len(cases)}` · **Warnings** `{len(warns)}` · **Notes** `{len(notes)}`"
                        f"{tban_line}"
                    ),
                    accessory=discord.ui.Thumbnail(self.target.display_avatar.url),
                ),
                color=ui.RED if tban else (ui.YELLOW if warns else ui.ACCENT),
            )
        )

        # Container 2: Tabbed Timeline / Notes
        body_items: list[discord.ui.ViewItem] = []

        if self.tab == "all":
            events: list[tuple[int, str]] = []
            for c in cases[:12]:
                dur = f" (`{c.duration}`)" if c.duration else ""
                events.append(
                    (c.created_at, f"**Case #{c.case_id}** `{c.action.upper()}`{dur} · <t:{c.created_at}:R> by <@{c.mod_id}>\n> {c.reason[:140]}")
                )
            for n in notes[:10]:
                events.append(
                    (n.created_at, f"**Note #{n.note_id}** · <t:{n.created_at}:R> by <@{n.mod_id}>\n> {n.content[:140]}")
                )
            events.sort(key=lambda x: x[0], reverse=True)
            text = "\n\n".join(line for _, line in events[:8]) or "*Clean record — no cases, warnings, or notes.*"
            body_items.append(discord.ui.TextDisplay(f"### {emoji.get('logs')} Unified Timeline\n{text}"))

        elif self.tab == "cases":
            lines = [
                f"**#{c.case_id}** `{c.action.upper()}`"
                + (f" (`{c.duration}`)" if c.duration else "")
                + f" · <t:{c.created_at}:R> by <@{c.mod_id}>\n> {c.reason[:160]}"
                for c in cases[:10]
            ]
            body_items.append(
                discord.ui.TextDisplay(
                    f"### {emoji.get('mod')} Mod Cases ({len(cases)})\n"
                    + ("\n\n".join(lines) if lines else "*No mod cases recorded.*")
                )
            )

        elif self.tab == "warns":
            lines = [
                f"**Warn #{w.warn_id}** · <t:{w.created_at}:R> by <@{w.mod_id}>\n> {w.reason[:160]}"
                for w in warns[:10]
            ]
            body_items.append(
                discord.ui.TextDisplay(
                    f"### {emoji.get('warn')} Warnings ({len(warns)})\n"
                    + ("\n\n".join(lines) if lines else "*No active warnings.*")
                )
            )

        else:  # notes
            body_items.append(discord.ui.TextDisplay(f"### {emoji.get('edit')} Private Mod Notes ({len(notes)})"))
            if not notes:
                body_items.append(discord.ui.TextDisplay("*No private notes on this user.*"))
            else:
                for n in notes[:5]:
                    del_btn = discord.ui.Button(
                        label="Delete",
                        style=discord.ButtonStyle.danger,
                    )
                    del_btn.callback = self._make_del_note(n.note_id)
                    body_items.append(
                        discord.ui.Section(
                            discord.ui.TextDisplay(
                                f"**#{n.note_id}** · <t:{n.created_at}:R> by <@{n.mod_id}>\n> {n.content[:220]}"
                            ),
                            accessory=del_btn,
                        )
                    )

        tabs = [
            ("All", "all"),
            (f"Cases ({len(cases)})", "cases"),
            (f"Warns ({len(warns)})", "warns"),
            (f"Notes ({len(notes)})", "notes"),
        ]
        tab_btns: list[discord.ui.Button] = []
        for lbl, key in tabs:
            b = discord.ui.Button(
                label=lbl,
                style=discord.ButtonStyle.success if self.tab == key else discord.ButtonStyle.secondary,
            )
            b.callback = self._make_tab(key)
            tab_btns.append(b)
        tab_btns.append(add_note_btn)

        body_items.append(discord.ui.Separator())
        body_items.append(discord.ui.ActionRow(*tab_btns))
        self.add_item(discord.ui.Container(*body_items, color=ui.ACCENT))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.viewer_id:
            await interaction.response.send_message(view=ui.err("Open your own `/history` view."), ephemeral=True)
            return False
        return True

    async def refresh(self, interaction: discord.Interaction, *, tab: str | None = None) -> None:
        if tab:
            self.tab = tab
        self._build()
        await interaction.response.edit_message(view=self)

    def _make_tab(self, key: str):
        async def _cb(interaction: discord.Interaction) -> None:
            await self.refresh(interaction, tab=key)

        return _cb

    def _make_del_note(self, note_id: int):
        async def _cb(interaction: discord.Interaction) -> None:
            get_modplus_store(self.bot).delete_note(self.guild_id, note_id)
            await self.refresh(interaction, tab="notes")

        return _cb

    async def _on_add_note(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(
            AddNoteModal(self.bot, guild_id=self.guild_id, user_id=self.target.id, parent=self)
        )
