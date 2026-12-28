import discord

from core import emoji, ui
from modules.tempvc._store import TempVCRecord, get_tempvc_store


async def permit_member(
    bot,
    vc: discord.VoiceChannel,
    rec: TempVCRecord,
    target: discord.Member,
) -> bool:
    """Toggle trusted access for a member. Returns True if now permitted, False if removed."""
    store = get_tempvc_store(bot)
    trusted = list(rec.trusted)
    blocked = [u for u in rec.blocked if u != target.id]

    if target.id in trusted:
        trusted.remove(target.id)
        await vc.set_permissions(target, overwrite=None)
        store.set_lists(vc.id, trusted=trusted, blocked=blocked)
        return False

    trusted.append(target.id)
    await vc.set_permissions(target, view_channel=True, connect=True, speak=True)
    store.set_lists(vc.id, trusted=trusted, blocked=blocked)
    return True


async def block_member(
    bot,
    vc: discord.VoiceChannel,
    rec: TempVCRecord,
    target: discord.Member,
) -> bool:
    """Toggle block for a member (also kicks them out of the VC). Returns True if now blocked."""
    store = get_tempvc_store(bot)
    blocked = list(rec.blocked)
    trusted = [u for u in rec.trusted if u != target.id]

    if target.id in blocked:
        blocked.remove(target.id)
        await vc.set_permissions(target, overwrite=None)
        store.set_lists(vc.id, trusted=trusted, blocked=blocked)
        return False

    blocked.append(target.id)
    await vc.set_permissions(target, connect=False, view_channel=False)
    if target in vc.members:
        try:
            await target.move_to(None, reason="Blocked from Temp VC")
        except discord.HTTPException:
            pass
    store.set_lists(vc.id, trusted=trusted, blocked=blocked)
    return True


async def transfer_owner(
    bot,
    vc: discord.VoiceChannel,
    old_owner_id: int,
    new_owner: discord.Member,
) -> None:
    store = get_tempvc_store(bot)
    old = vc.guild.get_member(old_owner_id)
    if old and old.id != new_owner.id:
        try:
            await vc.set_permissions(old, overwrite=None)
        except discord.HTTPException:
            pass
    await vc.set_permissions(
        new_owner, view_channel=True, connect=True, speak=True, manage_channels=True
    )
    store.set_owner(vc.id, new_owner.id)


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
            return await interaction.response.send_message(
                view=ui.err("Name cannot be empty."), ephemeral=True
            )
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


class TransferOwnerView(discord.ui.DesignerView):
    """Short-lived ephemeral picker to transfer Temp VC ownership."""

    def __init__(self, bot, vc: discord.VoiceChannel, control_message: discord.Message | None):
        super().__init__(timeout=120)
        self.bot = bot
        self.vc = vc
        self.control_message = control_message

        picker = discord.ui.Select(
            select_type=discord.ComponentType.user_select,
            placeholder="Select the new VC owner...",
        )
        picker.callback = self._on_pick
        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(
                    f"### {emoji.get('user')} Transfer Ownership\n"
                    f"Choose who should own **{vc.name}**."
                ),
                discord.ui.ActionRow(picker),
                color=ui.ACCENT,
            )
        )

    async def _on_pick(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return
        vals = interaction.data.get("values", []) if interaction.data else []
        uid = int(vals[0]) if vals and vals[0].isdigit() else None
        member = interaction.guild.get_member(uid) if uid else None
        if not member or member.bot:
            return await interaction.response.send_message(
                view=ui.err("Pick a valid human server member."), ephemeral=True
            )

        rec = get_tempvc_store(self.bot).get_channel(self.vc.id)
        if not rec:
            return await interaction.response.send_message(
                view=ui.err("This Temp VC no longer exists."), ephemeral=True
            )

        await transfer_owner(self.bot, self.vc, rec.owner_id, member)
        if self.control_message:
            try:
                await self.control_message.edit(
                    view=TempVCControlView(self.bot, channel_id=self.vc.id, guild_id=self.vc.guild.id)
                )
            except discord.HTTPException:
                pass
        await interaction.response.edit_message(
            view=ui.ok(f"Transferred ownership of **{self.vc.name}** to {member.mention}.")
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
    """Full Components V2 control dashboard posted inside every Temp VC."""

    def build(self) -> None:
        channel_id = self.state.get("channel_id")
        guild_id = self.state.get("guild_id")
        rec = get_tempvc_store(self.bot).get_channel(channel_id)
        guild = self.bot.get_guild(rec.guild_id if rec else guild_id) if (rec or guild_id) else None
        vc = guild.get_channel(channel_id) if (guild and channel_id) else None

        is_locked = False
        is_hidden = False
        limit_str = "∞"
        bitrate_kbps = 64
        vc_name = "Temp VC"
        if isinstance(vc, discord.VoiceChannel):
            ow = vc.overwrites_for(guild.default_role)
            is_locked = ow.connect is False
            is_hidden = ow.view_channel is False
            limit_str = f"{len(vc.members)}/{vc.user_limit}" if vc.user_limit else f"{len(vc.members)}/∞"
            bitrate_kbps = vc.bitrate // 1000
            vc_name = vc.name

        owner = f"<@{rec.owner_id}>" if rec else "—"
        status_bits = []
        if is_locked:
            status_bits.append("Locked")
        if is_hidden:
            status_bits.append("Hidden")
        status_label = " · ".join(status_bits) if status_bits else "Open"

        access_lines: list[str] = []
        if rec and rec.trusted:
            t_str = " ".join(f"<@{u}>" for u in rec.trusted[:6])
            if len(rec.trusted) > 6:
                t_str += f" +{len(rec.trusted) - 6}"
            access_lines.append(f"**Trusted** {t_str}")
        if rec and rec.blocked:
            b_str = " ".join(f"<@{u}>" for u in rec.blocked[:6])
            if len(rec.blocked) > 6:
                b_str += f" +{len(rec.blocked) - 6}"
            access_lines.append(f"**Blocked** {b_str}")
        access_block = ("\n" + "\n".join(access_lines)) if access_lines else ""

        # Row 1: Core controls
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

        # Row 2 & 3: Permit / Block user selects
        permit_select = discord.ui.Select(
            select_type=discord.ComponentType.user_select,
            placeholder="Add / remove trusted user (bypass lock & hide)...",
            custom_id="aiko:tempvc:ctrl:permit",
        )
        block_select = discord.ui.Select(
            select_type=discord.ComponentType.user_select,
            placeholder="Kick & block / unblock user...",
            custom_id="aiko:tempvc:ctrl:block",
        )

        # Row 4: Quick adjustments, transfer & delete
        dec_btn = discord.ui.Button(
            label="-1",
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:tempvc:ctrl:dec",
        )
        inc_btn = discord.ui.Button(
            label="+1",
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:tempvc:ctrl:inc",
        )
        bitrate_btn = discord.ui.Button(
            label=f"{bitrate_kbps}kbps",
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:tempvc:ctrl:bitrate",
        )
        transfer_btn = discord.ui.Button(
            label="Transfer",
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:tempvc:ctrl:transfer",
        )
        delete_btn = discord.ui.Button(
            label="Delete",
            emoji=emoji.obj("delete"),
            style=discord.ButtonStyle.danger,
            custom_id="aiko:tempvc:ctrl:delete",
        )

        lock_btn.callback = self._on_lock
        hide_btn.callback = self._on_hide
        rename_btn.callback = self._on_rename
        limit_btn.callback = self._on_limit
        claim_btn.callback = self._on_claim
        permit_select.callback = self._on_permit
        block_select.callback = self._on_block
        dec_btn.callback = self._on_dec
        inc_btn.callback = self._on_inc
        bitrate_btn.callback = self._on_bitrate
        transfer_btn.callback = self._on_transfer
        delete_btn.callback = self._on_delete

        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(
                    f"### {emoji.get('tempvc')} {vc_name}\n"
                    f"**Owner** {owner} · **Status** `{status_label}` · **Limit** `{limit_str}` · `{bitrate_kbps}kbps`"
                    f"{access_block}\n"
                    f"-# Auto-deletes when empty · `/vc` commands also work"
                ),
                discord.ui.Separator(),
                discord.ui.ActionRow(lock_btn, hide_btn, rename_btn, limit_btn, claim_btn),
                discord.ui.ActionRow(permit_select),
                discord.ui.ActionRow(block_select),
                discord.ui.ActionRow(dec_btn, inc_btn, bitrate_btn, transfer_btn, delete_btn),
                color=ui.YELLOW if is_locked else ui.ACCENT,
            )
        )

    async def _resolve_owner_vc(
        self, interaction: discord.Interaction
    ) -> tuple[discord.VoiceChannel, TempVCRecord] | None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return None
        vc = interaction.channel if isinstance(interaction.channel, discord.VoiceChannel) else None
        if vc is None:
            await interaction.response.send_message(view=ui.err("Voice channel not found."), ephemeral=True)
            return None
        rec = get_tempvc_store(self.bot).get_channel(vc.id)
        if not rec:
            await interaction.response.send_message(
                view=ui.err("This is not a tracked Temp VC."), ephemeral=True
            )
            return None
        if interaction.user.id != rec.owner_id and not interaction.user.guild_permissions.manage_channels:
            await interaction.response.send_message(
                view=ui.err("Only the VC owner (or staff) can use these controls."),
                ephemeral=True,
            )
            return None
        return vc, rec

    async def _on_lock(self, interaction: discord.Interaction) -> None:
        res = await self._resolve_owner_vc(interaction)
        if not res:
            return
        vc, _ = res
        ow = vc.overwrites_for(vc.guild.default_role)
        ow.connect = None if ow.connect is False else False
        await vc.set_permissions(vc.guild.default_role, overwrite=ow)
        await self.renew(interaction, channel_id=vc.id, guild_id=vc.guild.id)

    async def _on_hide(self, interaction: discord.Interaction) -> None:
        res = await self._resolve_owner_vc(interaction)
        if not res:
            return
        vc, _ = res
        ow = vc.overwrites_for(vc.guild.default_role)
        ow.view_channel = None if ow.view_channel is False else False
        await vc.set_permissions(vc.guild.default_role, overwrite=ow)
        await self.renew(interaction, channel_id=vc.id, guild_id=vc.guild.id)

    async def _on_rename(self, interaction: discord.Interaction) -> None:
        res = await self._resolve_owner_vc(interaction)
        if res:
            await interaction.response.send_modal(TempVCRenameModal(self.bot, res[0]))

    async def _on_limit(self, interaction: discord.Interaction) -> None:
        res = await self._resolve_owner_vc(interaction)
        if res:
            await interaction.response.send_modal(TempVCLimitModal(self.bot, res[0]))

    async def _on_dec(self, interaction: discord.Interaction) -> None:
        res = await self._resolve_owner_vc(interaction)
        if not res:
            return
        vc, _ = res
        cur = vc.user_limit
        nxt = max(0, (len(vc.members) - 1) if cur == 0 else cur - 1)
        await vc.edit(user_limit=nxt)
        await self.renew(interaction, channel_id=vc.id, guild_id=vc.guild.id)

    async def _on_inc(self, interaction: discord.Interaction) -> None:
        res = await self._resolve_owner_vc(interaction)
        if not res:
            return
        vc, _ = res
        cur = vc.user_limit
        nxt = min(99, (len(vc.members) + 1) if cur == 0 else cur + 1)
        await vc.edit(user_limit=nxt)
        await self.renew(interaction, channel_id=vc.id, guild_id=vc.guild.id)

    async def _on_bitrate(self, interaction: discord.Interaction) -> None:
        res = await self._resolve_owner_vc(interaction)
        if not res:
            return
        vc, _ = res
        max_br = int(vc.guild.bitrate_limit)
        steps = [b for b in (64000, 96000, 128000, 256000, 384000) if b <= max_br] or [64000]
        nxt = next((b for b in steps if b > vc.bitrate), steps[0])
        await vc.edit(bitrate=nxt)
        await self.renew(interaction, channel_id=vc.id, guild_id=vc.guild.id)

    async def _on_permit(self, interaction: discord.Interaction) -> None:
        res = await self._resolve_owner_vc(interaction)
        if not res:
            return
        vc, rec = res
        vals = interaction.data.get("values", []) if interaction.data else []
        uid = int(vals[0]) if vals and vals[0].isdigit() else None
        target = vc.guild.get_member(uid) if uid else None
        if not target or target.id == rec.owner_id:
            return await interaction.response.send_message(
                view=ui.warn("Select another server member."), ephemeral=True
            )
        added = await permit_member(self.bot, vc, rec, target)
        await self.renew(interaction, channel_id=vc.id, guild_id=vc.guild.id)
        note = f"Permitted {target.mention} in **{vc.name}**." if added else f"Removed trust for {target.mention}."
        await interaction.followup.send(view=ui.ok(note) if added else ui.warn(note), ephemeral=True)

    async def _on_block(self, interaction: discord.Interaction) -> None:
        res = await self._resolve_owner_vc(interaction)
        if not res:
            return
        vc, rec = res
        vals = interaction.data.get("values", []) if interaction.data else []
        uid = int(vals[0]) if vals and vals[0].isdigit() else None
        target = vc.guild.get_member(uid) if uid else None
        if not target or target.id == rec.owner_id or target.id == self.bot.user.id:
            return await interaction.response.send_message(
                view=ui.warn("Select another member to block/unblock."), ephemeral=True
            )
        now_blocked = await block_member(self.bot, vc, rec, target)
        await self.renew(interaction, channel_id=vc.id, guild_id=vc.guild.id)
        note = (
            f"Blocked & disconnected {target.mention}."
            if now_blocked
            else f"Unblocked {target.mention}."
        )
        await interaction.followup.send(view=ui.warn(note) if now_blocked else ui.ok(note), ephemeral=True)

    async def _on_transfer(self, interaction: discord.Interaction) -> None:
        res = await self._resolve_owner_vc(interaction)
        if not res:
            return
        vc, _ = res
        await interaction.response.send_message(
            view=TransferOwnerView(self.bot, vc, interaction.message),
            ephemeral=True,
        )

    async def _on_delete(self, interaction: discord.Interaction) -> None:
        res = await self._resolve_owner_vc(interaction)
        if not res:
            return
        vc, _ = res
        await interaction.response.send_message(view=ui.warn("Closing voice channel..."), ephemeral=True)
        get_tempvc_store(self.bot).delete_channel(vc.id)
        self.bot.db.untrack_channel(vc.id)
        try:
            await vc.delete(reason=f"Temp VC closed by {interaction.user}")
        except discord.HTTPException:
            pass

    async def _on_claim(self, interaction: discord.Interaction) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return
        vc = interaction.channel if isinstance(interaction.channel, discord.VoiceChannel) else None
        if vc is None:
            return
        store = get_tempvc_store(self.bot)
        rec = store.get_channel(vc.id)
        if not rec:
            return await interaction.response.send_message(
                view=ui.err("Not a tracked Temp VC."), ephemeral=True
            )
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
        await transfer_owner(self.bot, vc, rec.owner_id, interaction.user)
        await self.renew(interaction, channel_id=vc.id, guild_id=vc.guild.id)
