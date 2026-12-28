import discord

from core import emoji, ui
from modules.tempvc._store import get_tempvc_store


class TempVCTemplateModal(discord.ui.DesignerModal):
    def __init__(self, bot, guild_id: int):
        super().__init__(title="Temp VC Name Template")
        self.bot = bot
        self.guild_id = guild_id
        current = get_tempvc_store(bot).get_config(guild_id).name_template
        self.tpl_input = discord.ui.InputText(
            style=discord.InputTextStyle.short,
            value=current,
            placeholder="{user}'s VC",
            max_length=64,
            required=True,
        )
        self.add_item(
            discord.ui.Label(
                "Channel Name Template",
                self.tpl_input,
                description="Use {user} for the member's display name",
            )
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        get_tempvc_store(self.bot).update_config(
            self.guild_id, name_template=self.tpl_input.value or "{user}'s VC"
        )
        await interaction.response.edit_message(
            view=TempVCSetupView(self.bot, guild_id=self.guild_id, status="template saved")
        )


class TempVCRenameModal(discord.ui.DesignerModal):
    def __init__(self, bot, channel: discord.VoiceChannel):
        super().__init__(title="Rename Voice Channel")
        self.bot = bot
        self.channel = channel
        self.name_input = discord.ui.InputText(
            style=discord.InputTextStyle.short,
            value=channel.name[:64],
            max_length=64,
            required=True,
        )
        self.add_item(discord.ui.Label("New Name", self.name_input))

    async def callback(self, interaction: discord.Interaction) -> None:
        new_name = (self.name_input.value or "").strip()[:64]
        if not new_name:
            return await interaction.response.send_message(view=ui.err("Name cannot be empty."), ephemeral=True)
        await self.channel.edit(name=new_name)
        await interaction.response.edit_message(
            view=TempVCControlView(self.bot, channel_id=self.channel.id, guild_id=interaction.guild_id)
        )


class TempVCLimitModal(discord.ui.DesignerModal):
    def __init__(self, bot, channel: discord.VoiceChannel):
        super().__init__(title="Set User Limit")
        self.bot = bot
        self.channel = channel
        self.limit_input = discord.ui.InputText(
            style=discord.InputTextStyle.short,
            value=str(channel.user_limit),
            placeholder="0 for unlimited (0–99)",
            max_length=2,
            required=True,
        )
        self.add_item(discord.ui.Label("User Limit (0 = unlimited)", self.limit_input))

    async def callback(self, interaction: discord.Interaction) -> None:
        raw = (self.limit_input.value or "").strip()
        if not raw.isdigit() or not (0 <= int(raw) <= 99):
            return await interaction.response.send_message(
                view=ui.err("Enter a number from `0` to `99`."),
                ephemeral=True,
            )
        await self.channel.edit(user_limit=int(raw))
        await interaction.response.edit_message(
            view=TempVCControlView(self.bot, channel_id=self.channel.id, guild_id=interaction.guild_id)
        )


class TempVCSetupView(ui.PersistentView):
    """Interactive Components V2 setup panel for Join-to-Create Temp VCs."""

    def build(self) -> None:
        guild_id = self.state.get("guild_id")
        cfg = get_tempvc_store(self.bot).get_config(guild_id)
        status = self.state.get("status")

        lobby = f"<#{cfg.lobby_channel_id}>" if cfg.lobby_channel_id else "*not set*"
        cat = f"<#{cfg.category_id}>" if cfg.category_id else "*same as lobby*"
        limit = f"`{cfg.default_limit}`" if cfg.default_limit else "*unlimited*"

        lobby_select = discord.ui.Select(
            select_type=discord.ComponentType.channel_select,
            channel_types=[discord.ChannelType.voice],
            placeholder="Join-to-Create lobby voice channel",
            custom_id="aiko:tempvc:lobby",
        )
        cat_select = discord.ui.Select(
            select_type=discord.ComponentType.channel_select,
            channel_types=[discord.ChannelType.category],
            placeholder="Target category (optional)",
            custom_id="aiko:tempvc:category",
        )
        limit_btn = discord.ui.Button(
            label=f"Limit: {cfg.default_limit or '∞'}",
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:tempvc:limit",
        )
        tpl_btn = discord.ui.Button(
            label="Template",
            emoji=emoji.obj("edit"),
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:tempvc:template",
        )
        auto_btn = discord.ui.Button(
            label="Auto-Create Lobby",
            emoji=emoji.obj("add"),
            style=discord.ButtonStyle.success,
            custom_id="aiko:tempvc:autocreate",
        )

        lobby_select.callback = self._on_lobby
        cat_select.callback = self._on_category
        limit_btn.callback = self._on_limit
        tpl_btn.callback = self._on_template
        auto_btn.callback = self._on_autocreate

        footer = f"-# {status}" if status else "-# Members joining the lobby get their own temporary VC"
        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(
                    f"### {emoji.get('tempvc')} Temp Voice Setup\n"
                    f"**Lobby** {lobby} · **Category** {cat}\n"
                    f"**Default Limit** {limit} · **Template** `{cfg.name_template}`"
                ),
                discord.ui.ActionRow(lobby_select),
                discord.ui.ActionRow(cat_select),
                discord.ui.ActionRow(limit_btn, tpl_btn, auto_btn),
                discord.ui.TextDisplay(footer),
                color=ui.ACCENT,
            )
        )

    async def _on_lobby(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        vals = interaction.data.get("values", []) if interaction.data else []
        cid = int(vals[0]) if vals else None
        get_tempvc_store(self.bot).update_config(interaction.guild_id, lobby_channel_id=cid)
        await self.renew(interaction, guild_id=interaction.guild_id, status="lobby updated")

    async def _on_category(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        vals = interaction.data.get("values", []) if interaction.data else []
        cid = int(vals[0]) if vals else None
        get_tempvc_store(self.bot).update_config(interaction.guild_id, category_id=cid)
        await self.renew(interaction, guild_id=interaction.guild_id, status="category updated")

    async def _on_limit(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        store = get_tempvc_store(self.bot)
        cfg = store.get_config(interaction.guild_id)
        steps = (0, 2, 4, 6, 8, 10)
        nxt = next((s for s in steps if s > cfg.default_limit), steps[0])
        store.update_config(interaction.guild_id, default_limit=nxt)
        await self.renew(interaction, guild_id=interaction.guild_id, status="default limit updated")

    async def _on_template(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        await interaction.response.send_modal(TempVCTemplateModal(self.bot, interaction.guild_id))

    async def _on_autocreate(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_channels"):
            return
        if not interaction.guild:
            return
        await interaction.response.defer(ephemeral=True)
        store = get_tempvc_store(self.bot)
        cfg = store.get_config(interaction.guild_id)
        cat = interaction.guild.get_channel(cfg.category_id) if cfg.category_id else None
        if not isinstance(cat, discord.CategoryChannel):
            cat = await interaction.guild.create_category("Voice Channels", reason="Aiko Temp VC")
        lobby = await interaction.guild.create_voice_channel(
            "➕ Join to Create", category=cat, reason="Aiko Temp VC lobby"
        )
        store.update_config(interaction.guild_id, lobby_channel_id=lobby.id, category_id=cat.id)
        await interaction.edit_original_response(
            view=TempVCSetupView(self.bot, guild_id=interaction.guild_id, status="lobby created")
        )


class TempVCControlView(ui.PersistentView):
    """Persistent live control panel posted inside each temporary voice channel."""

    def build(self) -> None:
        channel_id = self.state.get("channel_id")
        guild_id = self.state.get("guild_id")
        rec = get_tempvc_store(self.bot).get_channel(channel_id)
        guild = self.bot.get_guild(rec.guild_id if rec else guild_id) if (rec or guild_id) else None
        vc = guild.get_channel(channel_id) if (guild and channel_id) else None

        is_locked = False
        is_hidden = False
        limit_str = "∞"
        vc_name = "Temp VC"
        if isinstance(vc, discord.VoiceChannel):
            ow = vc.overwrites_for(guild.default_role)
            is_locked = ow.connect is False
            is_hidden = ow.view_channel is False
            limit_str = str(vc.user_limit) if vc.user_limit else "∞"
            vc_name = vc.name

        owner = f"<@{rec.owner_id}>" if rec else "—"
        status_bits = []
        if is_locked:
            status_bits.append("Locked")
        if is_hidden:
            status_bits.append("Hidden")
        status_label = " · ".join(status_bits) if status_bits else "Open"

        lock_btn = discord.ui.Button(
            label="Unlock" if is_locked else "Lock",
            emoji=emoji.obj("unlock" if is_locked else "lock"),
            style=discord.ButtonStyle.danger if is_locked else discord.ButtonStyle.secondary,
            custom_id="aiko:tempvc:ctrl:lock",
        )
        hide_btn = discord.ui.Button(
            label="Show" if is_hidden else "Hide",
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:tempvc:ctrl:hide",
        )
        rename_btn = discord.ui.Button(
            label="Rename",
            emoji=emoji.obj("edit"),
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:tempvc:ctrl:rename",
        )
        limit_btn = discord.ui.Button(
            label="Limit",
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:tempvc:ctrl:limit",
        )
        claim_btn = discord.ui.Button(
            label="Claim",
            emoji=emoji.obj("user"),
            style=discord.ButtonStyle.success,
            custom_id="aiko:tempvc:ctrl:claim",
        )
        lock_btn.callback = self._on_lock
        hide_btn.callback = self._on_hide
        rename_btn.callback = self._on_rename
        limit_btn.callback = self._on_limit
        claim_btn.callback = self._on_claim

        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(
                    f"### {emoji.get('tempvc')} {vc_name}\n"
                    f"**Owner** {owner} · **Status** `{status_label}` · **Limit** `{limit_str}`\n"
                    f"-# Auto-deletes when empty"
                ),
                discord.ui.ActionRow(lock_btn, hide_btn, rename_btn, limit_btn, claim_btn),
                color=ui.YELLOW if is_locked else ui.ACCENT,
            )
        )

    async def _resolve_owner_vc(
        self, interaction: discord.Interaction
    ) -> discord.VoiceChannel | None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return None
        vc = interaction.channel if isinstance(interaction.channel, discord.VoiceChannel) else None
        if vc is None:
            await interaction.response.send_message(view=ui.err("Voice channel not found."), ephemeral=True)
            return None
        rec = get_tempvc_store(self.bot).get_channel(vc.id)
        if not rec:
            await interaction.response.send_message(view=ui.err("This is not a tracked Temp VC."), ephemeral=True)
            return None
        if interaction.user.id != rec.owner_id and not interaction.user.guild_permissions.manage_channels:
            await interaction.response.send_message(
                view=ui.err("Only the VC owner (or staff) can use these controls."),
                ephemeral=True,
            )
            return None
        return vc

    async def _on_lock(self, interaction: discord.Interaction) -> None:
        vc = await self._resolve_owner_vc(interaction)
        if not vc:
            return
        ow = vc.overwrites_for(vc.guild.default_role)
        ow.connect = None if ow.connect is False else False
        await vc.set_permissions(vc.guild.default_role, overwrite=ow)
        await self.renew(interaction, channel_id=vc.id, guild_id=vc.guild.id)

    async def _on_hide(self, interaction: discord.Interaction) -> None:
        vc = await self._resolve_owner_vc(interaction)
        if not vc:
            return
        ow = vc.overwrites_for(vc.guild.default_role)
        ow.view_channel = None if ow.view_channel is False else False
        await vc.set_permissions(vc.guild.default_role, overwrite=ow)
        await self.renew(interaction, channel_id=vc.id, guild_id=vc.guild.id)

    async def _on_rename(self, interaction: discord.Interaction) -> None:
        vc = await self._resolve_owner_vc(interaction)
        if vc:
            await interaction.response.send_modal(TempVCRenameModal(self.bot, vc))

    async def _on_limit(self, interaction: discord.Interaction) -> None:
        vc = await self._resolve_owner_vc(interaction)
        if vc:
            await interaction.response.send_modal(TempVCLimitModal(self.bot, vc))

    async def _on_claim(self, interaction: discord.Interaction) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return
        vc = interaction.channel if isinstance(interaction.channel, discord.VoiceChannel) else None
        if vc is None:
            return
        store = get_tempvc_store(self.bot)
        rec = store.get_channel(vc.id)
        if not rec:
            return await interaction.response.send_message(view=ui.err("Not a tracked Temp VC."), ephemeral=True)
        if interaction.user not in vc.members:
            return await interaction.response.send_message(
                view=ui.err("Join this voice channel first to claim it."),
                ephemeral=True,
            )
        if any(m.id == rec.owner_id for m in vc.members) and rec.owner_id != interaction.user.id:
            return await interaction.response.send_message(
                view=ui.warn(f"<@{rec.owner_id}> is still in this voice channel."),
                ephemeral=True,
            )
        store.set_owner(vc.id, interaction.user.id)
        await vc.set_permissions(interaction.user, connect=True, view_channel=True, manage_channels=True)
        await self.renew(interaction, channel_id=vc.id, guild_id=vc.guild.id)
