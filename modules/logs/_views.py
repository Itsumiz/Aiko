import discord

from core import emoji, ui
from modules.logs._store import LOG_EVENTS, get_log_store

_EVENT_META: dict[str, tuple[str, str]] = {
    "messages": ("message", "Deleted & edited messages"),
    "members": ("user", "Joins, leaves, and role updates"),
    "mod": ("mod", "Moderation actions & cases"),
    "voice": ("voice", "Voice joins, leaves, and moves"),
    "server": ("channel", "Channel & role changes"),
}


class LogSetupView(ui.PersistentView):
    """Native-style Components V2 settings dashboard with inline toggle buttons."""

    def build(self) -> None:
        guild_id = self.state.get("guild_id")
        cfg = get_log_store(self.bot).get(guild_id)
        ch_text = f"<#{cfg.channel_id}>" if cfg.channel_id else "*disabled*"

        ch_select = discord.ui.Select(
            select_type=discord.ComponentType.channel_select,
            channel_types=[discord.ChannelType.text],
            placeholder="Select log channel...",
            custom_id="aiko:logs:channel",
        )
        ch_select.callback = self._on_channel

        disable_btn = discord.ui.Button(
            label="Disable Logs",
            style=discord.ButtonStyle.danger,
            custom_id="aiko:logs:disable",
            disabled=(cfg.channel_id is None),
        )
        disable_btn.callback = self._on_disable

        items: list[discord.ui.ViewItem] = [
            discord.ui.TextDisplay(
                f"### {emoji.get('logs')} Server Logs\n**Channel** {ch_text}"
            ),
            discord.ui.ActionRow(ch_select),
            discord.ui.Separator(),
        ]

        for key, label in LOG_EVENTS.items():
            active = key in cfg.enabled
            icon_key, desc = _EVENT_META.get(key, ("logs", label))
            btn = discord.ui.Button(
                label="On" if active else "Off",
                style=discord.ButtonStyle.success if active else discord.ButtonStyle.secondary,
                custom_id=f"aiko:logs:toggle:{key}",
            )
            btn.callback = self._make_toggle(key)
            items.append(
                discord.ui.Section(
                    discord.ui.TextDisplay(
                        f"{emoji.get(icon_key)} **{label}**\n-# {desc}"
                    ),
                    accessory=btn,
                )
            )

        items.append(discord.ui.Separator())
        items.append(discord.ui.ActionRow(disable_btn))
        self.add_item(discord.ui.Container(*items, color=ui.ACCENT))

    async def _on_channel(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        values = interaction.data.get("values", []) if interaction.data else []
        ch_id = int(values[0]) if values else None
        get_log_store(self.bot).set_channel(interaction.guild_id, ch_id)
        await self.renew(interaction, guild_id=interaction.guild_id)

    def _make_toggle(self, event_key: str):
        async def _cb(interaction: discord.Interaction) -> None:
            if not await self.require_perm(interaction, "manage_guild"):
                return
            get_log_store(self.bot).toggle_event(interaction.guild_id, event_key)
            await self.renew(interaction, guild_id=interaction.guild_id)

        return _cb

    async def _on_disable(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        get_log_store(self.bot).set_channel(interaction.guild_id, None)
        await self.renew(interaction, guild_id=interaction.guild_id)
