import discord

from core import emoji, ui
from modules.automod._store import AUTOMOD_RULES, get_automod_store

_ACTION_LABELS: dict[str, str] = {
    "delete": "Delete Only",
    "warn": "Delete + Warn",
    "timeout": "Delete + Timeout 5m",
}


class AutoModSetupView(ui.PersistentView):
    """Inline-Section Components V2 dashboard for Auto-Mod rules & bypasses."""

    def build(self) -> None:
        guild_id = self.state.get("guild_id")
        cfg = get_automod_store(self.bot).get(guild_id)

        ign_ch = " ".join(f"<#{c}>" for c in cfg.ignored_channels[:4]) or "*none*"
        if len(cfg.ignored_channels) > 4:
            ign_ch += f" +{len(cfg.ignored_channels) - 4}"
        ign_role = " ".join(f"<@&{r}>" for r in cfg.ignored_roles[:4]) or "*none*"
        if len(cfg.ignored_roles) > 4:
            ign_role += f" +{len(cfg.ignored_roles) - 4}"

        items: list[discord.ui.ViewItem] = [
            discord.ui.TextDisplay(
                f"### {emoji.get('automod')} Auto-Mod\n"
                f"**Action** `{_ACTION_LABELS.get(cfg.action, cfg.action)}`\n"
                f"-# Bypass Channels: {ign_ch} · Bypass Roles: {ign_role}"
            ),
            discord.ui.Separator(),
        ]

        for key, label, desc in AUTOMOD_RULES:
            is_on = bool(getattr(cfg, key, False))
            badge = emoji.get("on") if is_on else emoji.get("off")
            btn = discord.ui.Button(
                label="On" if is_on else "Off",
                style=discord.ButtonStyle.success if is_on else discord.ButtonStyle.secondary,
                custom_id=f"aiko:automod:rule:{key}",
            )
            btn.callback = self._make_toggle(key)
            items.append(
                discord.ui.Section(
                    discord.ui.TextDisplay(f"{badge} **{label}**\n-# {desc}"),
                    accessory=btn,
                )
            )

        action_btn = discord.ui.Button(
            label=f"Action: {_ACTION_LABELS.get(cfg.action, cfg.action)}",
            emoji=emoji.obj("settings"),
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:automod:action",
        )
        ch_select = discord.ui.Select(
            select_type=discord.ComponentType.channel_select,
            channel_types=[discord.ChannelType.text],
            placeholder="Bypass channels (optional)",
            min_values=0,
            max_values=10,
            custom_id="aiko:automod:bypass_ch",
        )
        role_select = discord.ui.Select(
            select_type=discord.ComponentType.role_select,
            placeholder="Bypass roles (optional)",
            min_values=0,
            max_values=10,
            custom_id="aiko:automod:bypass_role",
        )
        action_btn.callback = self._on_action
        ch_select.callback = self._on_bypass_ch
        role_select.callback = self._on_bypass_role

        items.extend(
            [
                discord.ui.Separator(),
                discord.ui.ActionRow(action_btn),
                discord.ui.ActionRow(ch_select),
                discord.ui.ActionRow(role_select),
                discord.ui.TextDisplay("-# Staff with Manage Messages always bypass Auto-Mod · logs to Mod Log"),
            ]
        )
        self.add_item(discord.ui.Container(*items, color=ui.ACCENT))

    def _make_toggle(self, rule: str):
        async def _cb(interaction: discord.Interaction) -> None:
            if not await self.require_perm(interaction, "manage_guild"):
                return
            get_automod_store(self.bot).toggle_rule(interaction.guild_id, rule)
            await self.renew(interaction, guild_id=interaction.guild_id)

        return _cb

    async def _on_action(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        get_automod_store(self.bot).cycle_action(interaction.guild_id)
        await self.renew(interaction, guild_id=interaction.guild_id)

    async def _on_bypass_ch(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        vals = interaction.data.get("values", []) if interaction.data else []
        get_automod_store(self.bot).set_ignored_channels(
            interaction.guild_id, [int(v) for v in vals if v.isdigit()]
        )
        await self.renew(interaction, guild_id=interaction.guild_id)

    async def _on_bypass_role(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        vals = interaction.data.get("values", []) if interaction.data else []
        get_automod_store(self.bot).set_ignored_roles(
            interaction.guild_id, [int(v) for v in vals if v.isdigit()]
        )
        await self.renew(interaction, guild_id=interaction.guild_id)
