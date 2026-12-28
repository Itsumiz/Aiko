import discord

from core import ui
from modules.logs._store import LOG_EVENTS, get_log_store


class LogSetupView(ui.PersistentView):
    """Interactive Components V2 setup panel for server logging."""

    def build(self) -> None:
        guild_id = self.state.get("guild_id")
        cfg = get_log_store(self.bot).get(guild_id)

        ch_text = f"<#{cfg.channel_id}>" if cfg.channel_id else "*disabled*"
        status_line = "  ".join(
            f"{'🟢' if k in cfg.enabled else '⚪'} {label}"
            for k, label in LOG_EVENTS.items()
        )

        ch_select = discord.ui.Select(
            select_type=discord.ComponentType.channel_select,
            channel_types=[discord.ChannelType.text],
            placeholder="Select log channel...",
            custom_id="aiko:logs:channel",
        )
        ch_select.callback = self._on_channel

        toggle_buttons: list[discord.ui.Button] = []
        for key, label in LOG_EVENTS.items():
            active = key in cfg.enabled
            btn = discord.ui.Button(
                label=label,
                style=discord.ButtonStyle.success if active else discord.ButtonStyle.secondary,
                custom_id=f"aiko:logs:toggle:{key}",
            )
            btn.callback = self._make_toggle(key)
            toggle_buttons.append(btn)

        disable_btn = discord.ui.Button(
            label="Disable Logs",
            style=discord.ButtonStyle.danger,
            custom_id="aiko:logs:disable",
            disabled=(cfg.channel_id is None),
        )
        disable_btn.callback = self._on_disable

        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(
                    f"### ✦ Server Logs\n"
                    f"**Channel** {ch_text}\n"
                    f"{status_line}"
                ),
                discord.ui.ActionRow(ch_select),
                discord.ui.ActionRow(*toggle_buttons),
                discord.ui.ActionRow(disable_btn),
                discord.ui.TextDisplay("-# Changes save automatically"),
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

    async def _on_channel(self, interaction: discord.Interaction) -> None:
        if not await self._guard(interaction):
            return
        values = interaction.data.get("values", []) if interaction.data else []
        ch_id = int(values[0]) if values else None
        get_log_store(self.bot).set_channel(interaction.guild_id, ch_id)
        await self.renew(interaction, guild_id=interaction.guild_id)

    def _make_toggle(self, event_key: str):
        async def _cb(interaction: discord.Interaction) -> None:
            if not await self._guard(interaction):
                return
            get_log_store(self.bot).toggle_event(interaction.guild_id, event_key)
            await self.renew(interaction, guild_id=interaction.guild_id)

        return _cb

    async def _on_disable(self, interaction: discord.Interaction) -> None:
        if not await self._guard(interaction):
            return
        get_log_store(self.bot).set_channel(interaction.guild_id, None)
        await self.renew(interaction, guild_id=interaction.guild_id)
