import discord

from core import emoji, ui
from modules.audit._store import get_audit_store
from modules.logs._store import get_log_store


class AuditSetupView(ui.PersistentView):
    """Interactive CV2 setup dashboard for Audit Attribution & Invite Tracking."""

    def build(self) -> None:
        guild_id = self.state.get("guild_id")
        cfg = get_audit_store(self.bot).get_config(guild_id)
        fallback_log = get_log_store(self.bot).get(guild_id).channel_id if guild_id else None

        ch_label = (
            f"<#{cfg.channel_id}>"
            if cfg.channel_id
            else (f"<#{fallback_log}> *(from /logs)*" if fallback_log else "*not set*")
        )

        audit_btn = discord.ui.Button(
            label="Audit Attribution On" if cfg.track_audit else "Audit Attribution Off",
            emoji=emoji.obj("on" if cfg.track_audit else "off"),
            style=discord.ButtonStyle.success if cfg.track_audit else discord.ButtonStyle.secondary,
            custom_id="aiko:audit:tog_audit",
        )
        audit_btn.callback = self._on_audit

        inv_btn = discord.ui.Button(
            label="Invite Tracker On" if cfg.track_invites else "Invite Tracker Off",
            emoji=emoji.obj("on" if cfg.track_invites else "off"),
            style=discord.ButtonStyle.success if cfg.track_invites else discord.ButtonStyle.secondary,
            custom_id="aiko:audit:tog_invites",
        )
        inv_btn.callback = self._on_invites

        ch_sel = discord.ui.ChannelSelect(
            placeholder="Pick dedicated audit/invite log channel...",
            channel_types=[discord.ChannelType.text],
            custom_id="aiko:audit:channel",
        )
        ch_sel.callback = self._on_channel

        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(
                    f"### {emoji.get('logs')} Audit Attribution & Invite Tracker\n"
                    f"**Output Channel** {ch_label}"
                ),
                discord.ui.Separator(),
                discord.ui.Section(
                    discord.ui.TextDisplay(
                        "**Audit Log Attribution**\nResolves *who* kicked, banned, unbanned, or edited channels/roles"
                    ),
                    accessory=audit_btn,
                ),
                discord.ui.Section(
                    discord.ui.TextDisplay(
                        "**Invite Join Tracker**\nAttributes every join to its invite code & inviter with total counts"
                    ),
                    accessory=inv_btn,
                ),
                discord.ui.Separator(),
                discord.ui.ActionRow(ch_sel),
                color=ui.ACCENT,
            )
        )

    async def _on_audit(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        store = get_audit_store(self.bot)
        cfg = store.get_config(interaction.guild_id)
        store.update_config(interaction.guild_id, track_audit=not cfg.track_audit)
        await self.renew(interaction, guild_id=interaction.guild_id)

    async def _on_invites(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        store = get_audit_store(self.bot)
        cfg = store.get_config(interaction.guild_id)
        store.update_config(interaction.guild_id, track_invites=not cfg.track_invites)
        await self.renew(interaction, guild_id=interaction.guild_id)

    async def _on_channel(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        vals = interaction.data.get("values") or []
        if vals:
            get_audit_store(self.bot).update_config(interaction.guild_id, channel_id=int(vals[0]))
            await self.renew(interaction, guild_id=interaction.guild_id)
