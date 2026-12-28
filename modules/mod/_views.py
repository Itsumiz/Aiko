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


def render_case_card(case: ModCase, *, include_jump: bool = False) -> discord.ui.DesignerView:
    label, color = ACTION_STYLE.get(case.action, (f"✦ {case.action.title()}", ui.ACCENT))
    lines = []
    if case.target_id:
        lines.append(f"**Target** <@{case.target_id}> (`{case.target_id}`)")
    lines.append(f"**Mod** <@{case.mod_id}>  ·  <t:{case.created_at}:R>")
    if case.duration:
        lines.append(f"**Duration** `{case.duration}`")
    lines.append(f"**Reason** {case.reason}")

    if include_jump and case.log_channel_id and case.log_message_id:
        url = f"https://discord.com/channels/{case.guild_id}/{case.log_channel_id}/{case.log_message_id}"
        lines.append(f"-# [Jump to mod log]({url})")

    return ui.card(f"{label} · Case #{case.case_id}", "\n".join(lines), color=color)


async def dispatch_case_log(bot, guild: discord.Guild, case: ModCase) -> None:
    """Post case card to dedicated /modlog channel (or fallback to /logs mod channel)."""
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

    try:
        msg = await channel.send(view=render_case_card(case))
        store.set_case_log_message(guild.id, case.case_id, channel.id, msg.id)
    except discord.HTTPException:
        pass


async def refresh_case_log(guild: discord.Guild, case: ModCase) -> None:
    """Update the original mod-log message when a case reason is edited."""
    if not (case.log_channel_id and case.log_message_id):
        return
    channel = guild.get_channel(case.log_channel_id)
    if not isinstance(channel, discord.TextChannel):
        return
    try:
        msg = await channel.fetch_message(case.log_message_id)
        await msg.edit(view=render_case_card(case))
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
                    f"-# Every ban, kick, timeout, warn, and purge creates a case here"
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
