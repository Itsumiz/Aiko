import discord

from core import emoji, ui
from modules.shield._store import get_shield_store


class WordFilterModal(discord.ui.DesignerModal):
    def __init__(self, bot, *, guild_id: int, parent: "ShieldSetupView"):
        self.bot = bot
        self.guild_id = guild_id
        self.parent = parent
        cfg = get_shield_store(bot).get(guild_id)

        self.words_in = discord.ui.InputText(
            style=discord.InputTextStyle.paragraph,
            placeholder="One word or wildcard per line (e.g. badword, free*nitro)",
            value="\n".join(cfg.blocked_words),
            max_length=1500,
            required=False,
        )
        self.action_in = discord.ui.RadioGroup(
            options=[
                discord.RadioGroupOption(label="Delete Only", value="delete", default=cfg.word_action == "delete"),
                discord.RadioGroupOption(label="Delete + Warn", value="warn", default=cfg.word_action == "warn"),
                discord.RadioGroupOption(label="Delete + 5m Timeout", value="timeout", default=cfg.word_action == "timeout"),
            ]
        )
        super().__init__(
            discord.ui.Label("Blocked Words / Wildcards (*)", self.words_in),
            discord.ui.Label("Filter Enforcement Action", self.action_in),
            title="Word Filter Rules",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        raw = self.words_in.value or ""
        words = [w.strip() for line in raw.splitlines() for w in line.split(",") if w.strip()]
        get_shield_store(self.bot).update(
            self.guild_id,
            blocked_words=words,
            word_action=self.action_in.value or "delete",
        )
        await self.parent.renew(interaction, guild_id=self.guild_id)


class AgeGateModal(discord.ui.DesignerModal):
    def __init__(self, bot, *, guild_id: int, parent: "ShieldSetupView"):
        self.bot = bot
        self.guild_id = guild_id
        self.parent = parent
        cfg = get_shield_store(bot).get(guild_id)

        self.days_in = discord.ui.InputText(
            placeholder="0 = disabled, e.g. 7 for 7-day minimum account age",
            value=str(cfg.min_account_days),
            max_length=3,
        )
        self.action_in = discord.ui.RadioGroup(
            options=[
                discord.RadioGroupOption(label="Alert Staff Channel Only", value="alert", default=cfg.age_action == "alert"),
                discord.RadioGroupOption(label="1h Timeout + Alert", value="timeout", default=cfg.age_action == "timeout"),
                discord.RadioGroupOption(label="Auto-Kick + Alert", value="kick", default=cfg.age_action == "kick"),
            ]
        )
        super().__init__(
            discord.ui.Label("Minimum Account Age (Days)", self.days_in),
            discord.ui.Label("Action on New Accounts", self.action_in),
            title="New-Account Age Gate",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        raw = (self.days_in.value or "0").strip()
        if not raw.isdigit():
            return await interaction.response.send_message(view=ui.err("Days must be a whole number."), ephemeral=True)
        get_shield_store(self.bot).update(
            self.guild_id,
            min_account_days=int(raw),
            age_action=self.action_in.value or "alert",
        )
        await self.parent.renew(interaction, guild_id=self.guild_id)


class ShieldSetupView(ui.PersistentView):
    """Multi-container CV2 Shield Dashboard (Word Filter, Duplicate Detection, Account Age Gate)."""

    def build(self) -> None:
        guild_id = self.state.get("guild_id")
        cfg = get_shield_store(self.bot).get(guild_id)

        words_btn = discord.ui.Button(
            label=f"Edit Words ({len(cfg.blocked_words)})",
            emoji=emoji.obj("edit"),
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:shield:words",
        )
        words_btn.callback = self._on_words

        dup_btn = discord.ui.Button(
            label="Dup-Spam On" if cfg.dup_spam else "Dup-Spam Off",
            emoji=emoji.obj("on" if cfg.dup_spam else "off"),
            style=discord.ButtonStyle.success if cfg.dup_spam else discord.ButtonStyle.secondary,
            custom_id="aiko:shield:dup",
        )
        dup_btn.callback = self._on_dup

        age_btn = discord.ui.Button(
            label=f"Age Gate ({cfg.min_account_days}d)" if cfg.min_account_days else "Age Gate Off",
            emoji=emoji.obj("clock"),
            style=discord.ButtonStyle.success if cfg.min_account_days else discord.ButtonStyle.secondary,
            custom_id="aiko:shield:age",
        )
        age_btn.callback = self._on_age

        ch_sel = discord.ui.ChannelSelect(
            placeholder="Pick Shield alert channel...",
            channel_types=[discord.ChannelType.text],
            custom_id="aiko:shield:alert_ch",
        )
        ch_sel.callback = self._on_channel

        alert_str = f"<#{cfg.alert_channel_id}>" if cfg.alert_channel_id else "*uses Mod Log*"
        preview = ", ".join(f"`{w}`" for w in cfg.blocked_words[:8]) or "*none*"
        if len(cfg.blocked_words) > 8:
            preview += f" *+{len(cfg.blocked_words) - 8}*"

        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(
                    f"### {emoji.get('automod')} Raid & Content Shield\n"
                    f"**Alert Channel** {alert_str}"
                ),
                discord.ui.Separator(),
                discord.ui.Section(
                    discord.ui.TextDisplay(
                        f"**Word / Wildcard Filter** (`{cfg.word_action}`)\n{preview}"
                    ),
                    accessory=words_btn,
                ),
                discord.ui.Section(
                    discord.ui.TextDisplay(
                        f"**Duplicate-Message Detection**\nBlocks `{cfg.dup_threshold}` identical messages in 20s"
                    ),
                    accessory=dup_btn,
                ),
                discord.ui.Section(
                    discord.ui.TextDisplay(
                        f"**New-Account Age Gate** (`{cfg.age_action}`)\n"
                        + (f"Flags accounts under `{cfg.min_account_days}` days old" if cfg.min_account_days else "Currently disabled")
                    ),
                    accessory=age_btn,
                ),
                discord.ui.Separator(),
                discord.ui.ActionRow(ch_sel),
                color=ui.ACCENT,
            )
        )

    async def _on_words(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        await interaction.response.send_modal(
            WordFilterModal(self.bot, guild_id=interaction.guild_id, parent=self)
        )

    async def _on_dup(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        store = get_shield_store(self.bot)
        cfg = store.get(interaction.guild_id)
        store.update(interaction.guild_id, dup_spam=not cfg.dup_spam)
        await self.renew(interaction, guild_id=interaction.guild_id)

    async def _on_age(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        await interaction.response.send_modal(
            AgeGateModal(self.bot, guild_id=interaction.guild_id, parent=self)
        )

    async def _on_channel(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        vals = interaction.data.get("values") or []
        if vals:
            get_shield_store(self.bot).update(interaction.guild_id, alert_channel_id=int(vals[0]))
            await self.renew(interaction, guild_id=interaction.guild_id)


class PanicLockdownView(ui.PersistentView):
    """Persistent CV2 Server-Wide Panic Lockdown Switch."""

    def build(self) -> None:
        guild_id = self.state.get("guild_id")
        store = get_shield_store(self.bot)
        locked = store.is_locked_down(guild_id)
        snap_count = len(store.get_lockdown_snapshot(guild_id)) if locked and guild_id else 0

        lock_btn = discord.ui.Button(
            label="ACTIVATE PANIC LOCKDOWN",
            emoji=emoji.obj("lock"),
            style=discord.ButtonStyle.danger,
            custom_id="aiko:shield:panic_lock",
            disabled=locked,
        )
        lock_btn.callback = self._on_lock

        unlock_btn = discord.ui.Button(
            label="Restore Channels",
            emoji=emoji.obj("unlock"),
            style=discord.ButtonStyle.success,
            custom_id="aiko:shield:panic_unlock",
            disabled=not locked,
        )
        unlock_btn.callback = self._on_unlock

        status_line = (
            f"**STATUS: LOCKED DOWN** — `{snap_count}` text channels frozen (`@everyone` cannot send messages)."
            if locked
            else "**STATUS: NORMAL** — Click below during an active raid to freeze all public text channels and save original permissions."
        )
        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(f"### {emoji.get('lock')} Server Panic Lockdown\n{status_line}"),
                discord.ui.Separator(),
                discord.ui.ActionRow(lock_btn, unlock_btn),
                color=ui.RED if locked else ui.YELLOW,
            )
        )

    async def _on_lock(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_channels"):
            return
        guild = interaction.guild
        if not guild or not guild.me:
            return
        store = get_shield_store(self.bot)
        if store.is_locked_down(guild.id):
            return await interaction.response.send_message(view=ui.warn("Server is already in panic lockdown."), ephemeral=True)

        await interaction.response.defer(ephemeral=True)
        everyone = guild.default_role
        snapshot: list[tuple[int, int | None, int]] = []
        locked_n = 0

        for ch in guild.text_channels:
            ow = ch.overwrites_for(everyone)
            # Only lock channels where @everyone isn't already explicitly denied send_messages
            if ow.send_messages is False:
                continue
            prev_int = None if ow.send_messages is None else (1 if ow.send_messages else 0)
            prev_slow = ch.slowmode_delay
            ow.send_messages = False
            try:
                await ch.set_permissions(everyone, overwrite=ow, reason=f"Panic lockdown by {interaction.user}")
                snapshot.append((ch.id, prev_int, prev_slow))
                locked_n += 1
            except discord.HTTPException:
                continue

        store.save_lockdown_snapshot(guild.id, snapshot)
        await self.renew(interaction, guild_id=guild.id)
        await interaction.followup.send(
            view=ui.card(
                f"{emoji.get('lock')} Panic Lockdown Activated",
                f"Frozen **`{locked_n}`** text channels. Original permission overwrites are saved in SQLite — click **Restore Channels** when the raid passes.",
                color=ui.RED,
            ),
            ephemeral=True,
        )

    async def _on_unlock(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_channels"):
            return
        guild = interaction.guild
        if not guild:
            return
        store = get_shield_store(self.bot)
        snap = store.get_lockdown_snapshot(guild.id)
        if not snap:
            return await interaction.response.send_message(view=ui.warn("No active lockdown snapshot."), ephemeral=True)

        await interaction.response.defer(ephemeral=True)
        everyone = guild.default_role
        restored = 0
        for cid, prev_int, _ in snap:
            ch = guild.get_channel(cid)
            if not isinstance(ch, discord.TextChannel):
                continue
            ow = ch.overwrites_for(everyone)
            ow.send_messages = None if prev_int is None else bool(prev_int)
            try:
                await ch.set_permissions(everyone, overwrite=ow, reason=f"Panic lockdown lifted by {interaction.user}")
                restored += 1
            except discord.HTTPException:
                continue

        store.clear_lockdown_snapshot(guild.id)
        await self.renew(interaction, guild_id=guild.id)
        await interaction.followup.send(
            view=ui.ok(f"Lifted panic lockdown and restored **`{restored}`** channels."),
            ephemeral=True,
        )
