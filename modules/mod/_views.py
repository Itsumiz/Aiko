import io
import random
import string
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

import discord

from core import ui
from modules.logs._store import get_log_store
from modules.mod._store import ModCase, get_mod_store

ACTION_STYLE: dict[str, tuple[str, int]] = {
    "ban": ("🔨 Ban", ui.RED),
    "unban": ("🔓 Unban", ui.GREEN),
    "kick": ("👢 Kick", ui.YELLOW),
    "timeout": ("⏳ Timeout", ui.YELLOW),
    "untimeout": ("🔊 Untimeout", ui.GREEN),
    "warn": ("⚠️ Warn", ui.YELLOW),
    "purge": ("🧹 Purge", ui.ACCENT),
}

_IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".webp")
_MAX_ATTACH_BYTES = 8 * 1024 * 1024


def _is_image(att: discord.Attachment) -> bool:
    if att.content_type and att.content_type.startswith("image/"):
        return True
    return att.filename.lower().endswith(_IMAGE_EXTS)


async def extract_prefix_attachments(
    message: discord.Message | None,
) -> tuple[list[discord.File], list[tuple[str, bool, int]]]:
    """Download attachments from a prefix command message so proof survives deletion."""
    if not message or not message.attachments:
        return [], []

    files: list[discord.File] = []
    meta: list[tuple[str, bool, int]] = []

    for idx, att in enumerate(message.attachments[:4]):
        if att.size > _MAX_ATTACH_BYTES:
            continue
        try:
            data = await att.read()
        except discord.HTTPException:
            continue
        safe_name = f"proof_{idx}_{att.filename.replace(' ', '_')}"
        files.append(discord.File(io.BytesIO(data), filename=safe_name))
        meta.append((safe_name, _is_image(att), att.size))

    return files, meta


def _fmt_size(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / (1024 * 1024):.1f} MB"


def build_case_embeds(
    bot,
    guild: discord.Guild,
    case: ModCase,
    *,
    include_jump: bool = False,
    attachment_meta: list[tuple[str, bool, int]] | None = None,
) -> list[discord.Embed]:
    """Build 1 or 2 rich Discord embeds (Case + Profiles, plus Proof embed if attached)."""
    label, color = ACTION_STYLE.get(case.action, (f"✦ {case.action.title()}", ui.ACCENT))

    mod = guild.get_member(case.mod_id) or bot.get_user(case.mod_id)
    target = (
        (guild.get_member(case.target_id) or bot.get_user(case.target_id))
        if case.target_id
        else None
    )

    embed = discord.Embed(
        title=f"{label} · Case #{case.case_id}",
        color=color,
        timestamp=datetime.fromtimestamp(case.created_at, tz=UTC),
    )

    # Moderator profile (who is in charge)
    if mod:
        embed.set_author(
            name=f"Moderator: {mod.display_name} (@{mod.name})",
            icon_url=mod.display_avatar.url,
        )
        mod_val = f"{mod.mention}\n`{mod}`\nID: `{mod.id}`"
    else:
        embed.set_author(name=f"Moderator ID: {case.mod_id}")
        mod_val = f"<@{case.mod_id}>\nID: `{case.mod_id}`"

    # Target profile + avatar thumbnail
    if target:
        embed.set_thumbnail(url=target.display_avatar.url)
        created = discord.utils.format_dt(target.created_at, style="d")
        target_val = f"{target.mention}\n`{target}`\nID: `{target.id}` · Created {created}"
    elif case.target_id:
        target_val = f"<@{case.target_id}>\nID: `{case.target_id}`"
    else:
        target_val = "*Channel / Bulk Action*"

    embed.add_field(name="Target", value=target_val, inline=True)
    embed.add_field(name="In Charge", value=mod_val, inline=True)

    date_lines = [f"<t:{case.created_at}:F>", f"<t:{case.created_at}:R>"]
    if case.duration:
        date_lines.append(f"Duration: `{case.duration}`")
    if case.channel_id:
        date_lines.append(f"Channel: <#{case.channel_id}>")
    embed.add_field(name="Details", value="\n".join(date_lines), inline=False)

    embed.add_field(name="Reason", value=case.reason, inline=False)

    if include_jump and case.log_channel_id and case.log_message_id:
        url = f"https://discord.com/channels/{case.guild_id}/{case.log_channel_id}/{case.log_message_id}"
        embed.add_field(name="Mod Log", value=f"[Jump to log message]({url})", inline=False)

    footer_parts = [f"Case #{case.case_id}"]
    if case.target_id:
        footer_parts.append(f"Target ID: {case.target_id}")
    embed.set_footer(text=" · ".join(footer_parts))

    embeds = [embed]

    # Second embed: proof / attachments from prefix command (or saved proof URL)
    if attachment_meta:
        proof = discord.Embed(title="📎 Attached Proof", color=color)
        primary_img = next((name for name, is_img, _ in attachment_meta if is_img), None)
        if primary_img:
            proof.set_image(url=f"attachment://{primary_img}")
        extras = [
            f"• `{name}` ({_fmt_size(size)})"
            for name, _, size in attachment_meta
            if name != primary_img
        ]
        if extras:
            proof.description = "\n".join(extras)
        proof.set_footer(text=f"Case #{case.case_id} · {len(attachment_meta)} attachment(s)")
        embeds.append(proof)
    elif case.proof_url:
        proof = discord.Embed(title="📎 Attached Proof", color=color)
        if case.proof_url.split("?")[0].lower().endswith(_IMAGE_EXTS):
            proof.set_image(url=case.proof_url)
        else:
            proof.description = f"[Open attachment]({case.proof_url})"
        proof.set_footer(text=f"Case #{case.case_id}")
        embeds.append(proof)

    return embeds


async def dispatch_case_log(
    bot,
    guild: discord.Guild,
    case: ModCase,
    *,
    files: list[discord.File] | None = None,
    attachment_meta: list[tuple[str, bool, int]] | None = None,
) -> None:
    """Post 1 or 2 rich embeds to dedicated /modlog channel (or fallback to /logs)."""
    store = get_mod_store(bot)
    ch_id = store.get_modlog_channel(guild.id)

    if not ch_id:
        log_cfg = get_log_store(bot).get(guild.id)
        if log_cfg.channel_id and "mod" in log_cfg.enabled:
            ch_id = log_cfg.channel_id

    if not ch_id:
        return

    channel = guild.get_channel(ch_id)
    if not isinstance(channel, discord.TextChannel):
        return

    embeds = build_case_embeds(bot, guild, case, attachment_meta=attachment_meta)
    try:
        msg = await channel.send(embeds=embeds, files=files or [])
        saved_url = msg.attachments[0].url if msg.attachments else case.proof_url
        store.set_case_log_message(guild.id, case.case_id, channel.id, msg.id, proof_url=saved_url)
    except discord.HTTPException:
        pass


async def refresh_case_log(bot, guild: discord.Guild, case: ModCase) -> None:
    """Update the original mod-log message when a case reason is edited."""
    if not (case.log_channel_id and case.log_message_id):
        return
    channel = guild.get_channel(case.log_channel_id)
    if not isinstance(channel, discord.TextChannel):
        return
    try:
        msg = await channel.fetch_message(case.log_message_id)
        embeds = build_case_embeds(bot, guild, case)
        await msg.edit(embeds=embeds)
    except discord.HTTPException:
        pass


class ModLogSetupView(ui.PersistentView):
    """Interactive Components V2 setup panel for the dedicated mod-log channel."""

    def build(self) -> None:
        guild_id = self.state.get("guild_id")
        ch_id = get_mod_store(self.bot).get_modlog_channel(guild_id)
        ch_text = f"<#{ch_id}>" if ch_id else "*not set (falls back to `/logs`)*"

        select = discord.ui.Select(
            select_type=discord.ComponentType.channel_select,
            channel_types=[discord.ChannelType.text],
            placeholder="Select mod-log channel...",
            custom_id="aiko:modlog:channel",
        )
        disable_btn = discord.ui.Button(
            label="Disable",
            style=discord.ButtonStyle.danger,
            custom_id="aiko:modlog:disable",
            disabled=(ch_id is None),
        )
        select.callback = self._on_select
        disable_btn.callback = self._on_disable

        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(
                    f"### ✦ Mod Log\n"
                    f"**Channel** {ch_text}\n"
                    f"-# Every ban, kick, timeout, warn, and purge logs here with full profiles & proof"
                ),
                discord.ui.ActionRow(select),
                discord.ui.ActionRow(disable_btn),
                color=ui.ACCENT,
            )
        )

    async def _guard(self, interaction: discord.Interaction) -> bool:
        if (
            interaction.guild_id
            and isinstance(interaction.user, discord.Member)
            and interaction.user.guild_permissions.manage_guild
        ):
            return True
        await interaction.response.send_message(
            view=ui.err("Missing permissions: `manage_guild`."),
            ephemeral=True,
        )
        return False

    async def _on_select(self, interaction: discord.Interaction) -> None:
        if not await self._guard(interaction):
            return
        values = interaction.data.get("values", []) if interaction.data else []
        ch_id = int(values[0]) if values else None
        get_mod_store(self.bot).set_modlog_channel(interaction.guild_id, ch_id)
        await self.renew(interaction, guild_id=interaction.guild_id)

    async def _on_disable(self, interaction: discord.Interaction) -> None:
        if not await self._guard(interaction):
            return
        get_mod_store(self.bot).set_modlog_channel(interaction.guild_id, None)
        await self.renew(interaction, guild_id=interaction.guild_id)


_CHALLENGE_EMOJIS = ("🔨", "🛡️", "⚡", "🔥", "🎯", "❄️", "🌙", "💎")


class BanCodeModal(discord.ui.DesignerModal):
    def __init__(
        self,
        code: str,
        target_label: str,
        on_confirm: Callable[[discord.Interaction], Awaitable[None]],
    ):
        super().__init__(title="Confirm Ban")
        self.expected = code
        self.on_confirm = on_confirm
        self.code_input = discord.ui.InputText(
            placeholder=f"Type {code}",
            max_length=12,
        )
        self.add_item(
            discord.ui.Label(
                f"Enter code: {code}",
                self.code_input,
                description=f"Confirm banning {target_label}",
            )
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        entered = (self.code_input.value or "").strip().upper()
        if entered != self.expected:
            return await interaction.response.edit_message(
                view=ui.warn(f"Wrong code (`{entered or 'empty'}` != `{self.expected}`) — ban cancelled.")
            )
        await self.on_confirm(interaction)


class BanConfirmView(discord.ui.DesignerView):
    """Randomized human-verification challenge before executing a ban."""

    def __init__(
        self,
        *,
        author_id: int,
        target: discord.Member,
        reason: str,
        on_confirm: Callable[[discord.Interaction], Awaitable[None]],
        challenge_kind: str | None = None,
    ):
        super().__init__(timeout=45)
        self.author_id = author_id
        self.target = target
        self.reason = reason
        self.on_confirm = on_confirm
        self.done = False
        self.source_message: discord.Message | None = None

        kind = challenge_kind or random.choice(("emoji", "math", "code"))
        self._build_challenge(kind)

    def _build_challenge(self, kind: str) -> None:
        cancel_btn = discord.ui.Button(label="Cancel", style=discord.ButtonStyle.secondary)
        cancel_btn.callback = self._on_cancel

        if kind == "emoji":
            picked = random.sample(_CHALLENGE_EMOJIS, 4)
            answer = picked[0]
            random.shuffle(picked)
            prompt = f"Click **{answer}** to confirm banning {self.target.mention}."
            buttons = []
            for icon in picked:
                btn = discord.ui.Button(label=icon, style=discord.ButtonStyle.secondary)
                btn.callback = self._make_choice_cb(icon == answer)
                buttons.append(btn)
            rows = [discord.ui.ActionRow(*buttons), discord.ui.ActionRow(cancel_btn)]

        elif kind == "math":
            a, b = random.randint(2, 12), random.randint(2, 12)
            answer = a + b
            decoys = set()
            while len(decoys) < 3:
                cand = answer + random.choice((-4, -3, -2, -1, 1, 2, 3, 4))
                if cand > 0 and cand != answer:
                    decoys.add(cand)
            choices = [answer, *decoys]
            random.shuffle(choices)
            prompt = f"Solve **`{a} + {b}`** to confirm banning {self.target.mention}."
            buttons = []
            for num in choices:
                btn = discord.ui.Button(label=str(num), style=discord.ButtonStyle.secondary)
                btn.callback = self._make_choice_cb(num == answer)
                buttons.append(btn)
            rows = [discord.ui.ActionRow(*buttons), discord.ui.ActionRow(cancel_btn)]

        else:  # code modal
            code = "".join(random.choices(string.ascii_uppercase + string.digits, k=4))
            prompt = f"Click **Verify & Ban** and type **`{code}`** to ban {self.target.mention}."
            verify_btn = discord.ui.Button(label="Verify & Ban", style=discord.ButtonStyle.danger)

            async def _open_modal(interaction: discord.Interaction) -> None:
                if not await self._guard(interaction):
                    return
                await interaction.response.send_modal(
                    BanCodeModal(code, str(self.target), self._finish_confirm)
                )

            verify_btn.callback = _open_modal
            rows = [discord.ui.ActionRow(verify_btn, cancel_btn)]

        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(
                    f"### 🔨 Confirm Ban\n"
                    f"Are you sure you want to ban {self.target.mention} (`{self.target}`)?\n"
                    f"**Reason** {self.reason}\n"
                    f"{prompt}\n"
                    f"-# Expires in 45s · Use fban to skip confirmation"
                ),
                *rows,
                color=ui.RED,
            )
        )

    async def _guard(self, interaction: discord.Interaction) -> bool:
        if interaction.user and interaction.user.id == self.author_id:
            return True
        await interaction.response.send_message(
            view=ui.err("Only the moderator who ran this command can confirm."),
            ephemeral=True,
        )
        return False

    async def _finish_confirm(self, interaction: discord.Interaction) -> None:
        if self.done:
            return
        self.done = True
        self.stop()
        await self.on_confirm(interaction)

    def _make_choice_cb(self, is_correct: bool):
        async def _cb(interaction: discord.Interaction) -> None:
            if not await self._guard(interaction):
                return
            if self.done:
                return
            if not is_correct:
                self.done = True
                self.stop()
                return await interaction.response.edit_message(
                    view=ui.warn("Wrong choice — ban cancelled.")
                )
            await self._finish_confirm(interaction)

        return _cb

    async def _on_cancel(self, interaction: discord.Interaction) -> None:
        if not await self._guard(interaction):
            return
        self.done = True
        self.stop()
        await interaction.response.edit_message(view=ui.warn("Ban cancelled."))

    async def on_timeout(self) -> None:
        if self.done or not self.source_message:
            return
        self.done = True
        try:
            await self.source_message.edit(view=ui.warn("Ban cancelled (timed out)."))
        except discord.HTTPException:
            pass
