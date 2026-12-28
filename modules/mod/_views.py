import io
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
