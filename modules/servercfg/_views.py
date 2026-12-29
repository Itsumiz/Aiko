import io
import json
import math

import discord

from core import emoji, ui
from modules.servercfg._store import PROTECTED_COGS, get_servercfg_store

_PER_PAGE = 5


class FeaturesToggleView(discord.ui.DesignerView):
    """Paginated per-server module toggle dashboard using inline CV2 Section rows."""

    def __init__(self, bot, *, guild_id: int, owner_id: int, page: int = 1):
        super().__init__(timeout=600)
        self.bot = bot
        self.guild_id = guild_id
        self.owner_id = owner_id
        self.page = max(1, page)
        self._build()

    def _toggleable_cogs(self) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        for name, cog in sorted(self.bot.cogs.items()):
            if name in PROTECTED_COGS:
                continue
            label = getattr(cog, "category", name)
            out.append((name, label))
        return out

    def _build(self) -> None:
        self.clear_items()
        store = get_servercfg_store(self.bot)
        disabled = store.get_disabled(self.guild_id)
        cogs = self._toggleable_cogs()
        total_pages = max(1, math.ceil(len(cogs) / _PER_PAGE))
        self.page = min(self.page, total_pages)
        chunk = cogs[(self.page - 1) * _PER_PAGE : self.page * _PER_PAGE]

        rows: list[discord.ui.ViewItem] = [
            discord.ui.TextDisplay(
                f"### {emoji.get('settings')} Server Module Toggles\n"
                f"Enable or disable feature modules for this server only (`{len(disabled)}` disabled)."
            ),
            discord.ui.Separator(),
        ]

        for cog_name, cat_label in chunk:
            is_off = cog_name in disabled
            btn = discord.ui.Button(
                label="Disabled" if is_off else "Enabled",
                emoji=emoji.obj("off" if is_off else "on"),
                style=discord.ButtonStyle.secondary if is_off else discord.ButtonStyle.success,
            )
            btn.callback = self._make_toggle(cog_name)
            rows.append(
                discord.ui.Section(
                    discord.ui.TextDisplay(f"**{cat_label}** (`{cog_name}`)"),
                    accessory=btn,
                )
            )

        prev_btn = discord.ui.Button(label="Prev", emoji=emoji.obj("prev"), style=discord.ButtonStyle.secondary, disabled=self.page <= 1)
        prev_btn.callback = self._on_prev
        ind_btn = discord.ui.Button(label=f"{self.page} / {total_pages}", style=discord.ButtonStyle.secondary, disabled=True)
        next_btn = discord.ui.Button(label="Next", emoji=emoji.obj("next"), style=discord.ButtonStyle.secondary, disabled=self.page >= total_pages)
        next_btn.callback = self._on_next

        rows.append(discord.ui.Separator())
        rows.append(discord.ui.ActionRow(prev_btn, ind_btn, next_btn))
        self.add_item(discord.ui.Container(*rows, color=ui.ACCENT))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(view=ui.err("Only the admin who opened this panel can use it."), ephemeral=True)
            return False
        if not (isinstance(interaction.user, discord.Member) and interaction.user.guild_permissions.manage_guild):
            await interaction.response.send_message(view=ui.err("Missing permissions: `manage_guild`."), ephemeral=True)
            return False
        return True

    def _make_toggle(self, cog_name: str):
        async def _cb(interaction: discord.Interaction) -> None:
            get_servercfg_store(self.bot).toggle_cog(self.guild_id, cog_name)
            self._build()
            await interaction.response.edit_message(view=self)

        return _cb

    async def _on_prev(self, interaction: discord.Interaction) -> None:
        self.page = max(1, self.page - 1)
        self._build()
        await interaction.response.edit_message(view=self)

    async def _on_next(self, interaction: discord.Interaction) -> None:
        self.page += 1
        self._build()
        await interaction.response.edit_message(view=self)


class EraseDataModal(discord.ui.DesignerModal):
    def __init__(self, bot, *, user_id: int, parent: "PrivacyView"):
        self.bot = bot
        self.user_id = user_id
        self.parent = parent

        self.scopes_in = discord.ui.CheckboxGroup(
            options=[
                discord.CheckboxGroupOption(
                    label="Personal Data",
                    value="personal",
                    description="Reminders, Todo list, AFK status & missed pings",
                    default=True,
                ),
                discord.CheckboxGroupOption(
                    label="Community Entries",
                    value="community",
                    description="Event RSVPs, raffle/giveaway entries, votes, applications",
                    default=False,
                ),
            ],
            min_values=1,
            max_values=2,
        )
        self.confirm_in = discord.ui.InputText(
            placeholder="Type DELETE to confirm permanent removal",
            max_length=12,
        )
        super().__init__(
            discord.ui.Label("Data Categories to Erase", self.scopes_in),
            discord.ui.Label("Confirm Erasure", self.confirm_in),
            title="Erase Stored User Data",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if (self.confirm_in.value or "").strip().upper() != "DELETE":
            return await interaction.response.send_message(
                view=ui.err("Type `DELETE` to confirm data erasure."),
                ephemeral=True,
            )
        chosen = list(self.scopes_in.values or [])
        removed = get_servercfg_store(self.bot).erase_user_data(self.user_id, chosen)
        await self.parent.refresh(interaction, note=f"Erased `{removed}` record(s).")


class PrivacyView(discord.ui.DesignerView):
    """User-installable CV2 Privacy & Self-Service Data Export / Erasure dashboard."""

    def __init__(self, bot, *, user: discord.abc.User, note: str = ""):
        super().__init__(timeout=600)
        self.bot = bot
        self.user = user
        self.note = note
        self._build()

    def _build(self) -> None:
        self.clear_items()
        counts = get_servercfg_store(self.bot).summarize_user_data(self.user.id)

        exp_btn = discord.ui.Button(label="Export My Data (JSON)", emoji=emoji.obj("transcript"), style=discord.ButtonStyle.success)
        exp_btn.callback = self._on_export

        erase_btn = discord.ui.Button(label="Erase My Data", emoji=emoji.obj("delete"), style=discord.ButtonStyle.danger)
        erase_btn.callback = self._on_erase

        note_line = f"\n**Status** {self.note}" if self.note else ""
        self.add_item(
            discord.ui.Container(
                discord.ui.Section(
                    discord.ui.TextDisplay(
                        f"### {emoji.get('mod')} Privacy & Your Data\n"
                        f"**Personal records** `{counts.get('personal', 0)}` (reminders, todos, AFK)\n"
                        f"**Community records** `{counts.get('community', 0)}` (RSVPs, entries, votes, applications)"
                        f"{note_line}"
                    ),
                    accessory=discord.ui.Thumbnail(self.user.display_avatar.url),
                ),
                discord.ui.Separator(),
                discord.ui.TextDisplay(
                    "-# Moderation records (warnings/cases) are owned by server staff and excluded from self-erasure."
                ),
                discord.ui.ActionRow(exp_btn, erase_btn),
                color=ui.ACCENT,
            )
        )

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.user.id

    async def refresh(self, interaction: discord.Interaction, *, note: str = "") -> None:
        self.note = note
        self._build()
        await interaction.response.edit_message(view=self)

    async def _on_export(self, interaction: discord.Interaction) -> None:
        dump = get_servercfg_store(self.bot).export_user_data(self.user.id)
        raw = json.dumps(dump, indent=2).encode("utf-8")
        file = discord.File(io.BytesIO(raw), filename=f"aiko-data-{self.user.id}.json")
        view = discord.ui.DesignerView(
            discord.ui.Container(
                discord.ui.TextDisplay(
                    f"### {emoji.get('transcript')} Your Data Export\n"
                    f"Included `{len(dump['records'])}` table(s) with records for `{self.user.id}`."
                ),
                discord.ui.File(f"attachment://aiko-data-{self.user.id}.json"),
                color=ui.GREEN,
            )
        )
        await interaction.response.send_message(view=view, file=file, ephemeral=True)

    async def _on_erase(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(
            EraseDataModal(self.bot, user_id=self.user.id, parent=self)
        )


class BackupRestoreModal(discord.ui.DesignerModal):
    def __init__(self, bot, *, guild_id: int):
        self.bot = bot
        self.guild_id = guild_id
        self.file_in = discord.ui.FileUpload(min_values=1, max_values=1, required=True)
        self.confirm = discord.ui.Checkbox(default=False)
        super().__init__(
            discord.ui.Label("Aiko Backup JSON", self.file_in, description="Upload a JSON file exported by /backup"),
            discord.ui.Label("Overwrite Current Server Config", self.confirm),
            title="Restore Server Backup",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.confirm.value:
            return await interaction.response.send_message(
                view=ui.warn("Check the overwrite confirmation box to restore."),
                ephemeral=True,
            )
        files = self.file_in.values or []
        if not files:
            return await interaction.response.send_message(view=ui.err("No file uploaded."), ephemeral=True)
        att = files[0]
        if att.size > 1_000_000:
            return await interaction.response.send_message(view=ui.err("Backup file too large (max 1 MB)."), ephemeral=True)

        await interaction.response.defer(ephemeral=True)
        try:
            raw = await att.read()
            payload = json.loads(raw.decode("utf-8"))
            tbls, rows = get_servercfg_store(self.bot).restore_guild_backup(self.guild_id, payload)
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as err:
            return await interaction.followup.send(view=ui.err(f"Restore failed: {err}"), ephemeral=True)

        await interaction.followup.send(
            view=ui.card(
                f"{emoji.get('ok')} Backup Restored",
                f"Restored **`{rows}`** config row(s) across **`{tbls}`** table(s).",
                color=ui.GREEN,
            ),
            ephemeral=True,
        )


class BackupPanelView(discord.ui.DesignerView):
    """Interactive CV2 Guild Configuration Backup & Restore panel."""

    def __init__(self, bot, *, guild_id: int, owner_id: int):
        super().__init__(timeout=600)
        self.bot = bot
        self.guild_id = guild_id
        self.owner_id = owner_id

        exp_btn = discord.ui.Button(label="Download Backup JSON", emoji=emoji.obj("transcript"), style=discord.ButtonStyle.success)
        exp_btn.callback = self._on_export

        imp_btn = discord.ui.Button(label="Restore from JSON", emoji=emoji.obj("sync"), style=discord.ButtonStyle.secondary)
        imp_btn.callback = self._on_import

        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(
                    f"### {emoji.get('settings')} Server Configuration Backup\n"
                    "Export all server settings (prefixes, logs, automod, shield, verify, boosts, templates, module toggles) as a portable JSON file, or restore via modal upload."
                ),
                discord.ui.Separator(),
                discord.ui.ActionRow(exp_btn, imp_btn),
                color=ui.ACCENT,
            )
        )

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.owner_id

    async def _on_export(self, interaction: discord.Interaction) -> None:
        dump = get_servercfg_store(self.bot).export_guild_backup(self.guild_id)
        fname = f"aiko-backup-{self.guild_id}.json"
        raw = json.dumps(dump, indent=2).encode("utf-8")
        file = discord.File(io.BytesIO(raw), filename=fname)
        view = discord.ui.DesignerView(
            discord.ui.Container(
                discord.ui.TextDisplay(
                    f"### {emoji.get('transcript')} Guild Backup Ready\n"
                    f"Captured `{len(dump['tables'])}` configured table(s)."
                ),
                discord.ui.File(f"attachment://{fname}"),
                color=ui.GREEN,
            )
        )
        await interaction.response.send_message(view=view, file=file, ephemeral=True)

    async def _on_import(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(BackupRestoreModal(self.bot, guild_id=self.guild_id))
