import discord

from core import emoji, ui
from modules.welcome._store import get_welcome_store


def _render_template(template: str, member: discord.Member) -> str:
    guild = member.guild
    count = guild.member_count or len(guild.members)
    return (
        template.replace("{user}", member.mention)
        .replace("{username}", member.display_name)
        .replace("{server}", guild.name)
        .replace("{count}", str(count))
    )


def build_welcome_card(member: discord.Member, template: str) -> discord.ui.DesignerView:
    created = discord.utils.format_dt(member.created_at, style="R")
    body = _render_template(template, member)
    return discord.ui.DesignerView(
        discord.ui.Container(
            discord.ui.Section(
                discord.ui.TextDisplay(
                    f"### {emoji.get('welcome')} Welcome, {member.display_name}\n"
                    f"{body}\n"
                    f"-# Account created {created} · ID {member.id}"
                ),
                accessory=discord.ui.Thumbnail(member.display_avatar.url),
            ),
            color=ui.GREEN,
        )
    )


def build_leave_card(member: discord.Member, template: str) -> discord.ui.DesignerView:
    body = _render_template(template, member)
    joined = discord.utils.format_dt(member.joined_at, style="R") if member.joined_at else "—"
    return discord.ui.DesignerView(
        discord.ui.Container(
            discord.ui.Section(
                discord.ui.TextDisplay(
                    f"### {emoji.get('leave')} Member Left\n"
                    f"{body}\n"
                    f"-# Joined {joined} · ID {member.id}"
                ),
                accessory=discord.ui.Thumbnail(member.display_avatar.url),
            ),
            color=ui.YELLOW,
        )
    )


class WelcomeMessageModal(discord.ui.DesignerModal):
    def __init__(self, bot, guild_id: int):
        super().__init__(title="Welcome & Leave Messages")
        self.bot = bot
        self.guild_id = guild_id
        cfg = get_welcome_store(bot).get(guild_id)

        self.welcome_input = discord.ui.InputText(
            style=discord.InputTextStyle.paragraph,
            value=cfg.welcome_msg,
            max_length=500,
            required=False,
        )
        self.leave_input = discord.ui.InputText(
            style=discord.InputTextStyle.paragraph,
            value=cfg.leave_msg,
            max_length=500,
            required=False,
        )
        self.add_item(
            discord.ui.Label(
                "Welcome Message",
                self.welcome_input,
                description="Placeholders: {user}, {username}, {server}, {count}",
            )
        )
        self.add_item(
            discord.ui.Label(
                "Leave Message",
                self.leave_input,
                description="Placeholders: {username}, {server}, {count}",
            )
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        get_welcome_store(self.bot).update(
            self.guild_id,
            welcome_msg=self.welcome_input.value or "",
            leave_msg=self.leave_input.value or "",
        )
        await interaction.response.edit_message(
            view=WelcomeSetupView(self.bot, guild_id=self.guild_id, status="messages saved")
        )


class WelcomeSetupView(ui.PersistentView):
    """Interactive Components V2 dashboard for welcome/leave cards and auto-roles."""

    def build(self) -> None:
        guild_id = self.state.get("guild_id")
        cfg = get_welcome_store(self.bot).get(guild_id)
        status = self.state.get("status")

        w_ch = f"<#{cfg.welcome_channel_id}>" if cfg.welcome_channel_id else "*off*"
        l_ch = f"<#{cfg.leave_channel_id}>" if cfg.leave_channel_id else "*off*"
        h_role = f"<@&{cfg.autorole_human_id}>" if cfg.autorole_human_id else "*none*"
        b_role = f"<@&{cfg.autorole_bot_id}>" if cfg.autorole_bot_id else "*none*"
        w_st = emoji.get("on") if cfg.enabled_welcome else emoji.get("off")
        l_st = emoji.get("on") if cfg.enabled_leave else emoji.get("off")

        w_select = discord.ui.Select(
            select_type=discord.ComponentType.channel_select,
            channel_types=[discord.ChannelType.text],
            placeholder="Welcome channel",
            custom_id="aiko:welcome:wch",
        )
        l_select = discord.ui.Select(
            select_type=discord.ComponentType.channel_select,
            channel_types=[discord.ChannelType.text],
            placeholder="Leave channel (optional)",
            custom_id="aiko:welcome:lch",
        )
        h_select = discord.ui.Select(
            select_type=discord.ComponentType.role_select,
            placeholder="Human auto-role (optional)",
            custom_id="aiko:welcome:hrole",
        )
        b_select = discord.ui.Select(
            select_type=discord.ComponentType.role_select,
            placeholder="Bot auto-role (optional)",
            custom_id="aiko:welcome:brole",
        )

        w_btn = discord.ui.Button(
            label=f"Welcome: {'On' if cfg.enabled_welcome else 'Off'}",
            style=discord.ButtonStyle.success if cfg.enabled_welcome else discord.ButtonStyle.secondary,
            custom_id="aiko:welcome:wtoggle",
        )
        l_btn = discord.ui.Button(
            label=f"Leave: {'On' if cfg.enabled_leave else 'Off'}",
            style=discord.ButtonStyle.success if cfg.enabled_leave else discord.ButtonStyle.secondary,
            custom_id="aiko:welcome:ltoggle",
        )
        msg_btn = discord.ui.Button(
            label="Messages",
            emoji=emoji.obj("edit"),
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:welcome:msgs",
        )
        test_btn = discord.ui.Button(
            label="Test",
            emoji=emoji.obj("send"),
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:welcome:test",
        )

        w_select.callback = self._on_wch
        l_select.callback = self._on_lch
        h_select.callback = self._on_hrole
        b_select.callback = self._on_brole
        w_btn.callback = self._on_wtoggle
        l_btn.callback = self._on_ltoggle
        msg_btn.callback = self._on_msgs
        test_btn.callback = self._on_test

        footer = f"-# {status}" if status else "-# Placeholders: {user} {username} {server} {count}"
        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(
                    f"### {emoji.get('welcome')} Welcome & Auto-Role\n"
                    f"{w_st} **Welcome** {w_ch} · {l_st} **Leave** {l_ch}\n"
                    f"**Human Role** {h_role} · **Bot Role** {b_role}"
                ),
                discord.ui.ActionRow(w_select),
                discord.ui.ActionRow(l_select),
                discord.ui.ActionRow(h_select),
                discord.ui.ActionRow(b_select),
                discord.ui.ActionRow(w_btn, l_btn, msg_btn, test_btn),
                discord.ui.TextDisplay(footer),
                color=ui.ACCENT,
            )
        )

    async def _on_wch(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        vals = interaction.data.get("values", []) if interaction.data else []
        cid = int(vals[0]) if vals else None
        get_welcome_store(self.bot).update(interaction.guild_id, welcome_channel_id=cid, enabled_welcome=bool(cid))
        await self.renew(interaction, guild_id=interaction.guild_id, status="welcome channel updated")

    async def _on_lch(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        vals = interaction.data.get("values", []) if interaction.data else []
        cid = int(vals[0]) if vals else None
        get_welcome_store(self.bot).update(interaction.guild_id, leave_channel_id=cid, enabled_leave=bool(cid))
        await self.renew(interaction, guild_id=interaction.guild_id, status="leave channel updated")

    async def _on_hrole(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_roles"):
            return
        vals = interaction.data.get("values", []) if interaction.data else []
        rid = int(vals[0]) if vals else None
        get_welcome_store(self.bot).update(interaction.guild_id, autorole_human_id=rid)
        await self.renew(interaction, guild_id=interaction.guild_id, status="human auto-role updated")

    async def _on_brole(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_roles"):
            return
        vals = interaction.data.get("values", []) if interaction.data else []
        rid = int(vals[0]) if vals else None
        get_welcome_store(self.bot).update(interaction.guild_id, autorole_bot_id=rid)
        await self.renew(interaction, guild_id=interaction.guild_id, status="bot auto-role updated")

    async def _on_wtoggle(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        store = get_welcome_store(self.bot)
        cfg = store.get(interaction.guild_id)
        store.update(interaction.guild_id, enabled_welcome=not cfg.enabled_welcome)
        await self.renew(interaction, guild_id=interaction.guild_id, status="welcome toggled")

    async def _on_ltoggle(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        store = get_welcome_store(self.bot)
        cfg = store.get(interaction.guild_id)
        store.update(interaction.guild_id, enabled_leave=not cfg.enabled_leave)
        await self.renew(interaction, guild_id=interaction.guild_id, status="leave toggled")

    async def _on_msgs(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        await interaction.response.send_modal(WelcomeMessageModal(self.bot, interaction.guild_id))

    async def _on_test(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        if not isinstance(interaction.user, discord.Member):
            return
        cfg = get_welcome_store(self.bot).get(interaction.guild_id)
        await interaction.response.send_message(
            view=build_welcome_card(interaction.user, cfg.welcome_msg),
            ephemeral=True,
        )
