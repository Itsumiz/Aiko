import random

import discord

from core import emoji, ui
from modules.verify._store import VerifyConfig, get_verify_store


async def _grant_verified(bot, interaction: discord.Interaction, cfg: VerifyConfig) -> None:
    guild = interaction.guild
    member = interaction.user
    if not guild or not isinstance(member, discord.Member) or not cfg.verified_role_id:
        return await interaction.response.send_message(
            view=ui.err("Verification isn't fully configured yet."),
            ephemeral=True,
        )

    v_role = guild.get_role(cfg.verified_role_id)
    if not v_role or not guild.me or v_role >= guild.me.top_role or v_role.managed:
        return await interaction.response.send_message(
            view=ui.err("I can't assign the verified role — ask staff to check role hierarchy."),
            ephemeral=True,
        )

    if v_role in member.roles:
        return await interaction.response.send_message(
            view=ui.notice(f"{emoji.get('ok')} You are already verified!"),
            ephemeral=True,
        )

    try:
        await member.add_roles(v_role, reason="Passed verification gate")
        if cfg.unverified_role_id:
            u_role = guild.get_role(cfg.unverified_role_id)
            if u_role and u_role in member.roles and u_role < guild.me.top_role:
                await member.remove_roles(u_role, reason="Passed verification gate")
    except discord.HTTPException:
        return await interaction.response.send_message(
            view=ui.err("Couldn't update your roles. Please notify staff."),
            ephemeral=True,
        )

    total = get_verify_store(bot).record_verified(guild.id, member.id)
    await interaction.response.send_message(
        view=ui.card(
            f"{emoji.get('ok')} Verified!",
            f"Granted {v_role.mention}. Welcome to **{guild.name}**!",
            color=ui.GREEN,
            footer=f"Member #{total} verified",
        ),
        ephemeral=True,
    )

    if cfg.log_channel_id:
        log_ch = guild.get_channel(cfg.log_channel_id)
        if isinstance(log_ch, discord.TextChannel):
            created = discord.utils.format_dt(member.created_at, style="R")
            try:
                await log_ch.send(
                    view=discord.ui.DesignerView(
                        discord.ui.Container(
                            discord.ui.Section(
                                discord.ui.TextDisplay(
                                    f"### {emoji.get('ok')} Member Verified\n"
                                    f"{member.mention} (`{member}`)\n"
                                    f"**Mode** `{cfg.mode}` · **Account Created** {created}"
                                ),
                                accessory=discord.ui.Thumbnail(member.display_avatar.url),
                            ),
                            color=ui.GREEN,
                        )
                    )
                )
            except discord.HTTPException:
                pass


class RulesAgreeModal(discord.ui.DesignerModal):
    def __init__(self, bot, cfg: VerifyConfig):
        self.bot = bot
        self.cfg = cfg
        self.agree = discord.ui.Checkbox(default=False)
        self.pledge = discord.ui.RadioGroup(
            options=[
                discord.RadioGroupOption(label="I have read and agree to follow all server rules", value="yes"),
                discord.RadioGroupOption(label="I do not agree", value="no"),
            ]
        )
        super().__init__(
            discord.ui.Label("Rules Agreement", self.pledge),
            discord.ui.Label("Confirm Human Member", self.agree, description="Check to complete verification"),
            title="Rules Verification",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if self.pledge.value != "yes" or not self.agree.value:
            return await interaction.response.send_message(
                view=ui.warn("You must agree to the server rules and check the confirmation box."),
                ephemeral=True,
            )
        await _grant_verified(self.bot, interaction, self.cfg)


class MathVerifyModal(discord.ui.DesignerModal):
    def __init__(self, bot, cfg: VerifyConfig):
        self.bot = bot
        self.cfg = cfg
        a = random.randint(4, 19)
        b = random.randint(3, 15)
        self.expected = str(a + b)
        self.ans = discord.ui.InputText(placeholder=f"Enter the sum of {a} + {b}", max_length=6)
        super().__init__(
            discord.ui.Label(f"Quick Check: What is {a} + {b}?", self.ans),
            title="Verification Challenge",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if (self.ans.value or "").strip() != self.expected:
            return await interaction.response.send_message(
                view=ui.err("Incorrect answer — click Verify to try again."),
                ephemeral=True,
            )
        await _grant_verified(self.bot, interaction, self.cfg)


class VerifyCopyModal(discord.ui.DesignerModal):
    def __init__(self, bot, *, guild_id: int, parent: "VerifySetupView"):
        self.bot = bot
        self.guild_id = guild_id
        self.parent = parent
        cfg = get_verify_store(bot).get(guild_id)

        self.title_in = discord.ui.InputText(value=cfg.title, max_length=100)
        self.desc_in = discord.ui.InputText(
            style=discord.InputTextStyle.paragraph,
            value=cfg.description,
            max_length=1000,
        )
        self.mode_in = discord.ui.RadioGroup(
            options=[
                discord.RadioGroupOption(label="One-Click Button", value="button", description="Instant verification on click", default=cfg.mode == "button"),
                discord.RadioGroupOption(label="Rules Agreement Modal", value="rules", description="Radio + checkbox confirmation", default=cfg.mode == "rules"),
                discord.RadioGroupOption(label="Math Challenge Modal", value="code", description="Simple addition check", default=cfg.mode == "code"),
            ]
        )
        super().__init__(
            discord.ui.Label("Panel Title", self.title_in),
            discord.ui.Label("Panel Description / Rules Summary", self.desc_in),
            discord.ui.Label("Verification Mode", self.mode_in),
            title="Customize Verification Gate",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        get_verify_store(self.bot).update(
            self.guild_id,
            title=(self.title_in.value or "Server Verification").strip(),
            description=(self.desc_in.value or "").strip(),
            mode=self.mode_in.value or "button",
        )
        await self.parent.renew(interaction, guild_id=self.guild_id)


class VerifyGateView(ui.PersistentView):
    """Public persistent CV2 verification gate panel."""

    def build(self) -> None:
        guild_id = self.state.get("guild_id")
        cfg = get_verify_store(self.bot).get(guild_id)
        guild = self.bot.get_guild(guild_id) if guild_id else None

        mode_labels = {"button": "One-Click", "rules": "Rules Agreement", "code": "Challenge"}
        head_text = discord.ui.TextDisplay(
            f"### {emoji.get('mod')} {cfg.title}\n"
            f"{cfg.description}"
        )
        head: discord.ui.ViewItem = (
            discord.ui.Section(head_text, accessory=discord.ui.Thumbnail(guild.icon.url))
            if guild and guild.icon
            else head_text
        )

        btn = discord.ui.Button(
            label="Verify Me",
            emoji=emoji.obj("ok"),
            style=discord.ButtonStyle.success,
            custom_id="aiko:verify:go",
        )
        btn.callback = self._on_verify

        self.add_item(
            discord.ui.Container(
                head,
                discord.ui.Separator(),
                discord.ui.ActionRow(btn),
                discord.ui.TextDisplay(
                    f"-# Mode: {mode_labels.get(cfg.mode, cfg.mode)} · {cfg.verified_count:,} verified"
                ),
                color=ui.GREEN,
            )
        )

    async def _on_verify(self, interaction: discord.Interaction) -> None:
        cfg = get_verify_store(self.bot).get(interaction.guild_id)
        if cfg.mode == "rules":
            await interaction.response.send_modal(RulesAgreeModal(self.bot, cfg))
        elif cfg.mode == "code":
            await interaction.response.send_modal(MathVerifyModal(self.bot, cfg))
        else:
            await _grant_verified(self.bot, interaction, cfg)


class VerifySetupView(ui.PersistentView):
    """Interactive CV2 setup dashboard for the Verification Gate."""

    def build(self) -> None:
        guild_id = self.state.get("guild_id")
        cfg = get_verify_store(self.bot).get(guild_id)

        v_role = f"<@&{cfg.verified_role_id}>" if cfg.verified_role_id else "*not set*"
        u_role = f"<@&{cfg.unverified_role_id}>" if cfg.unverified_role_id else "*none*"
        log_ch = f"<#{cfg.log_channel_id}>" if cfg.log_channel_id else "*off*"

        v_sel = discord.ui.RoleSelect(placeholder="Select Verified role (granted)...", custom_id="aiko:verify:vrole")
        v_sel.callback = self._on_vrole

        u_sel = discord.ui.RoleSelect(placeholder="Optional Unverified role (removed)...", custom_id="aiko:verify:urole")
        u_sel.callback = self._on_urole

        l_sel = discord.ui.ChannelSelect(
            placeholder="Optional Verification log channel...",
            channel_types=[discord.ChannelType.text],
            custom_id="aiko:verify:logch",
        )
        l_sel.callback = self._on_logch

        edit_btn = discord.ui.Button(
            label="Edit Text & Mode",
            emoji=emoji.obj("edit"),
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:verify:edit",
        )
        edit_btn.callback = self._on_edit

        post_btn = discord.ui.Button(
            label="Post Gate Panel",
            emoji=emoji.obj("send"),
            style=discord.ButtonStyle.success,
            custom_id="aiko:verify:post",
            disabled=cfg.verified_role_id is None,
        )
        post_btn.callback = self._on_post

        self.add_item(
            discord.ui.Container(
                discord.ui.Section(
                    discord.ui.TextDisplay(
                        f"### {emoji.get('mod')} Verification Gate Setup\n"
                        f"**Verified Role** {v_role} · **Remove Role** {u_role}\n"
                        f"**Mode** `{cfg.mode}` · **Log Channel** {log_ch}"
                    ),
                    accessory=post_btn,
                ),
                discord.ui.Separator(),
                discord.ui.ActionRow(v_sel),
                discord.ui.ActionRow(u_sel),
                discord.ui.ActionRow(l_sel),
                discord.ui.ActionRow(edit_btn),
                color=ui.ACCENT,
            )
        )

    async def _on_vrole(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        vals = interaction.data.get("values") or []
        if vals:
            get_verify_store(self.bot).update(interaction.guild_id, verified_role_id=int(vals[0]))
            await self.renew(interaction, guild_id=interaction.guild_id)

    async def _on_urole(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        vals = interaction.data.get("values") or []
        if vals:
            get_verify_store(self.bot).update(interaction.guild_id, unverified_role_id=int(vals[0]))
            await self.renew(interaction, guild_id=interaction.guild_id)

    async def _on_logch(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        vals = interaction.data.get("values") or []
        if vals:
            get_verify_store(self.bot).update(interaction.guild_id, log_channel_id=int(vals[0]))
            await self.renew(interaction, guild_id=interaction.guild_id)

    async def _on_edit(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        await interaction.response.send_modal(
            VerifyCopyModal(self.bot, guild_id=interaction.guild_id, parent=self)
        )

    async def _on_post(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        if not isinstance(interaction.channel, (discord.TextChannel, discord.Thread)):
            return await interaction.response.send_message(view=ui.err("Cannot post panel here."), ephemeral=True)
        panel = VerifyGateView(self.bot, guild_id=interaction.guild_id)
        msg = await interaction.channel.send(view=panel)
        panel.track(msg)
        await interaction.response.send_message(view=ui.ok("Verification gate posted!"), ephemeral=True)
