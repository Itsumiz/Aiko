import discord

from core import emoji, ui
from modules.boosts._store import BoostConfig, get_boost_store
from modules.utility._cards import parse_color

BOOST_PINK = 0xF47FFF

_ROLE_PRESETS = [
    ("Nitro Pink", "F47FFF"),
    ("Sakura", "FF9EBB"),
    ("Sky Cyan", "38BDF8"),
    ("Mint", "34D399"),
    ("Amber Gold", "FBBF24"),
    ("Lavender", "A78BFA"),
]


def build_boost_card(member: discord.Member, cfg: BoostConfig) -> discord.ui.DesignerView:
    g = member.guild
    rendered = (
        cfg.message.replace("{user}", member.mention)
        .replace("{name}", member.display_name)
        .replace("{server}", g.name)
        .replace("{boosts}", str(g.premium_subscription_count or 0))
        .replace("{tier}", str(g.premium_tier))
    )
    items: list[discord.ui.ViewItem] = [
        discord.ui.Section(
            discord.ui.TextDisplay(f"### {emoji.get('sparkles')} New Server Boost!\n{rendered}"),
            accessory=discord.ui.Thumbnail(member.display_avatar.url),
        ),
        discord.ui.Separator(),
        discord.ui.TextDisplay(
            f"**Boost Level** `Tier {g.premium_tier}` · **Total Boosts** `{g.premium_subscription_count or 0}`"
            + ("\n-# Customize your own booster role anytime with `/boosts role`." if cfg.allow_custom_roles else "")
        ),
    ]
    return discord.ui.DesignerView(discord.ui.Container(*items, color=BOOST_PINK))


class BoostMessageModal(discord.ui.DesignerModal):
    def __init__(self, bot, *, guild_id: int, parent: "BoostSetupView"):
        self.bot = bot
        self.guild_id = guild_id
        self.parent = parent
        cfg = get_boost_store(bot).get_config(guild_id)
        self.msg_in = discord.ui.InputText(
            style=discord.InputTextStyle.paragraph,
            value=cfg.message,
            max_length=800,
        )
        super().__init__(
            discord.ui.Label(
                "Thank-You Message",
                self.msg_in,
                description="Placeholders: {user}, {name}, {server}, {boosts}, {tier}",
            ),
            title="Edit Boost Message",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        get_boost_store(self.bot).update_config(
            self.guild_id,
            message=(self.msg_in.value or "").strip() or BoostConfig(self.guild_id).message,
        )
        await self.parent.renew(interaction, guild_id=self.guild_id)


class BoosterRoleModal(discord.ui.DesignerModal):
    def __init__(self, bot, *, guild_id: int, member: discord.Member, existing: discord.Role | None):
        self.bot = bot
        self.guild_id = guild_id
        self.member = member
        cur_hex = f"{existing.color.value:06X}" if existing and existing.color.value else "F47FFF"

        self.name_in = discord.ui.InputText(
            value=existing.name if existing else f"{member.display_name}'s Role"[:40],
            max_length=50,
        )
        self.preset_in = discord.ui.RadioGroup(
            options=[
                discord.RadioGroupOption(label=lbl, value=hx, default=(cur_hex == hx))
                for lbl, hx in _ROLE_PRESETS
            ],
            required=False,
        )
        self.hex_in = discord.ui.InputText(
            placeholder="Optional custom hex e.g. #FF77AA",
            max_length=16,
            required=False,
        )
        super().__init__(
            discord.ui.Label("Role Name", self.name_in),
            discord.ui.Label("Color Preset", self.preset_in),
            discord.ui.Label("Custom Hex Color", self.hex_in),
            title="Customize Your Booster Role",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        member = interaction.user
        if not guild or not isinstance(member, discord.Member) or not guild.me:
            return await interaction.response.send_message(view=ui.err("Guild only."), ephemeral=True)

        cfg = get_boost_store(self.bot).get_config(guild.id)
        if not cfg.allow_custom_roles:
            return await interaction.response.send_message(
                view=ui.warn("Custom booster roles are disabled on this server."),
                ephemeral=True,
            )
        if not member.premium_since and not member.guild_permissions.manage_guild:
            return await interaction.response.send_message(
                view=ui.err("Only active server boosters can customize a booster role."),
                ephemeral=True,
            )

        raw_hex = (self.hex_in.value or "").strip()
        try:
            col_int = parse_color(raw_hex) if raw_hex else int(self.preset_in.value or "F47FFF", 16)
        except ValueError as err:
            return await interaction.response.send_message(view=ui.err(str(err)), ephemeral=True)

        name = (self.name_in.value or "").strip()[:50] or "Booster"
        await interaction.response.defer(ephemeral=True)

        store = get_boost_store(self.bot)
        rid = store.get_booster_role(guild.id, member.id)
        role = guild.get_role(rid) if rid else None

        try:
            if role is None:
                role = await guild.create_role(
                    name=name,
                    colour=discord.Colour(col_int),
                    reason=f"Custom booster role for {member}",
                )
                if cfg.anchor_role_id:
                    anchor = guild.get_role(cfg.anchor_role_id)
                    if anchor and anchor.position < guild.me.top_role.position:
                        try:
                            await role.edit(position=max(1, anchor.position - 1))
                        except discord.HTTPException:
                            pass
                await member.add_roles(role, reason="Custom booster role")
                store.set_booster_role(guild.id, member.id, role.id)
            else:
                await role.edit(name=name, colour=discord.Colour(col_int), reason=f"Updated by {member}")
                if role not in member.roles:
                    await member.add_roles(role, reason="Re-applied custom booster role")
        except discord.HTTPException as err:
            return await interaction.followup.send(
                view=ui.err(f"Couldn't update role (`{err.status}`). Check Manage Roles & role hierarchy."),
                ephemeral=True,
            )

        await interaction.followup.send(
            view=ui.card(
                f"{emoji.get('sparkles')} Booster Role Saved",
                f"**Role** {role.mention}\n**Color** `#{col_int:06X}`",
                color=col_int,
            ),
            ephemeral=True,
        )


class BoostSetupView(ui.PersistentView):
    """Interactive CV2 setup dashboard for Booster Perks & Thank-You Cards."""

    def build(self) -> None:
        guild_id = self.state.get("guild_id")
        cfg = get_boost_store(self.bot).get_config(guild_id)

        ch_str = f"<#{cfg.channel_id}>" if cfg.channel_id else "*not set*"
        anchor_str = f"<@&{cfg.anchor_role_id}>" if cfg.anchor_role_id else "*bottom*"

        tog_btn = discord.ui.Button(
            label="Alerts On" if cfg.enabled else "Alerts Off",
            emoji=emoji.obj("on" if cfg.enabled else "off"),
            style=discord.ButtonStyle.success if cfg.enabled else discord.ButtonStyle.secondary,
            custom_id="aiko:boosts:toggle",
        )
        tog_btn.callback = self._on_toggle

        roles_btn = discord.ui.Button(
            label="Custom Roles On" if cfg.allow_custom_roles else "Custom Roles Off",
            emoji=emoji.obj("roles"),
            style=discord.ButtonStyle.success if cfg.allow_custom_roles else discord.ButtonStyle.secondary,
            custom_id="aiko:boosts:toggle_roles",
        )
        roles_btn.callback = self._on_toggle_roles

        msg_btn = discord.ui.Button(
            label="Edit Message",
            emoji=emoji.obj("edit"),
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:boosts:edit_msg",
        )
        msg_btn.callback = self._on_edit_msg

        ch_sel = discord.ui.ChannelSelect(
            placeholder="Pick boost thank-you channel...",
            channel_types=[discord.ChannelType.text],
            custom_id="aiko:boosts:channel",
        )
        ch_sel.callback = self._on_channel

        anchor_sel = discord.ui.RoleSelect(
            placeholder="Optional anchor role (new booster roles placed below)...",
            custom_id="aiko:boosts:anchor",
        )
        anchor_sel.callback = self._on_anchor

        self.add_item(
            discord.ui.Container(
                discord.ui.Section(
                    discord.ui.TextDisplay(
                        f"### {emoji.get('sparkles')} Booster Perks\n"
                        f"**Thank-You Channel** {ch_str} · **Anchor Role** {anchor_str}\n"
                        f"> {cfg.message[:220]}"
                    ),
                    accessory=tog_btn,
                ),
                discord.ui.Separator(),
                discord.ui.ActionRow(ch_sel),
                discord.ui.ActionRow(anchor_sel),
                discord.ui.ActionRow(roles_btn, msg_btn),
                color=BOOST_PINK,
            )
        )

    async def _on_toggle(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        store = get_boost_store(self.bot)
        cfg = store.get_config(interaction.guild_id)
        store.update_config(interaction.guild_id, enabled=not cfg.enabled)
        await self.renew(interaction, guild_id=interaction.guild_id)

    async def _on_toggle_roles(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        store = get_boost_store(self.bot)
        cfg = store.get_config(interaction.guild_id)
        store.update_config(interaction.guild_id, allow_custom_roles=not cfg.allow_custom_roles)
        await self.renew(interaction, guild_id=interaction.guild_id)

    async def _on_channel(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        vals = interaction.data.get("values") or []
        if vals:
            get_boost_store(self.bot).update_config(interaction.guild_id, channel_id=int(vals[0]))
            await self.renew(interaction, guild_id=interaction.guild_id)

    async def _on_anchor(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        vals = interaction.data.get("values") or []
        if vals:
            get_boost_store(self.bot).update_config(interaction.guild_id, anchor_role_id=int(vals[0]))
            await self.renew(interaction, guild_id=interaction.guild_id)

    async def _on_edit_msg(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        await interaction.response.send_modal(
            BoostMessageModal(self.bot, guild_id=interaction.guild_id, parent=self)
        )
