import discord

from core import emoji, ui
from modules.roles._store import get_role_store


class SelfRoleEditModal(discord.ui.DesignerModal):
    def __init__(self, bot, guild_id: int):
        super().__init__(title="Edit Self-Role Panel")
        self.bot = bot
        self.guild_id = guild_id
        draft = get_role_store(bot).get_draft(guild_id)

        self.title_input = discord.ui.InputText(
            value=draft.title,
            max_length=80,
            required=True,
        )
        self.desc_input = discord.ui.InputText(
            style=discord.InputTextStyle.paragraph,
            value=draft.description,
            max_length=300,
            required=False,
        )
        self.add_item(discord.ui.Label("Title", self.title_input))
        self.add_item(discord.ui.Label("Description", self.desc_input))

    async def callback(self, interaction: discord.Interaction) -> None:
        get_role_store(self.bot).save_draft(
            self.guild_id,
            title=self.title_input.value or "Self Roles",
            description=self.desc_input.value or "",
        )
        await interaction.response.edit_message(
            view=SelfRoleSetupView(self.bot, guild_id=self.guild_id)
        )


class SelfRoleSetupView(ui.PersistentView):
    """Interactive Components V2 builder for self-role panels."""

    def build(self) -> None:
        guild_id = self.state.get("guild_id")
        draft = get_role_store(self.bot).get_draft(guild_id)
        roles_text = (
            " ".join(f"<@&{rid}>" for rid in draft.role_ids)
            if draft.role_ids
            else "*none picked yet*"
        )

        role_select = discord.ui.Select(
            select_type=discord.ComponentType.role_select,
            placeholder="Pick roles for this panel (up to 15)...",
            min_values=1,
            max_values=15,
            custom_id="aiko:selfrole:setup:roles",
        )
        edit_btn = discord.ui.Button(
            label="Edit Text",
            emoji=emoji.obj("edit"),
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:selfrole:setup:edit",
        )
        post_btn = discord.ui.Button(
            label="Post Panel Here",
            emoji=emoji.obj("send"),
            style=discord.ButtonStyle.success,
            custom_id="aiko:selfrole:setup:post",
            disabled=not draft.role_ids,
        )
        clear_btn = discord.ui.Button(
            label="Clear",
            style=discord.ButtonStyle.danger,
            custom_id="aiko:selfrole:setup:clear",
            disabled=not draft.role_ids,
        )
        role_select.callback = self._on_roles
        edit_btn.callback = self._on_edit
        post_btn.callback = self._on_post
        clear_btn.callback = self._on_clear

        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(
                    f"### {emoji.get('roles')} Self-Role Builder\n"
                    f"**Title** {draft.title}\n"
                    f"**Roles ({len(draft.role_ids)})** {roles_text}\n"
                    f"-# {draft.description}"
                ),
                discord.ui.ActionRow(role_select),
                discord.ui.ActionRow(post_btn, edit_btn, clear_btn),
                color=ui.ACCENT,
            )
        )

    async def _on_roles(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_roles") or not interaction.guild:
            return
        values = interaction.data.get("values", []) if interaction.data else []
        bot_top = interaction.guild.me.top_role
        valid: list[int] = []
        skipped: list[str] = []

        for raw_id in values:
            role = interaction.guild.get_role(int(raw_id))
            if not role or role.is_default() or role.managed:
                if role:
                    skipped.append(role.name)
                continue
            if role >= bot_top:
                skipped.append(role.name)
                continue
            valid.append(role.id)

        get_role_store(self.bot).save_draft(interaction.guild_id, role_ids=valid)
        await self.renew(interaction, guild_id=interaction.guild_id)
        if skipped:
            names = ", ".join(f"`@{n}`" for n in skipped)
            await interaction.followup.send(
                view=ui.warn(f"Skipped unassignable roles (above bot or managed): {names}"),
                ephemeral=True,
            )

    async def _on_edit(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_roles"):
            return
        await interaction.response.send_modal(SelfRoleEditModal(self.bot, interaction.guild_id))

    async def _on_clear(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_roles"):
            return
        get_role_store(self.bot).save_draft(interaction.guild_id, role_ids=[])
        await self.renew(interaction, guild_id=interaction.guild_id)

    async def _on_post(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_roles"):
            return
        if not isinstance(interaction.channel, discord.TextChannel):
            return
        store = get_role_store(self.bot)
        draft = store.get_draft(interaction.guild_id)
        if not draft.role_ids:
            return await interaction.response.send_message(
                view=ui.warn("Pick at least one role first."),
                ephemeral=True,
            )

        panel = store.create_panel(
            interaction.guild_id,
            draft.title,
            draft.description,
            draft.role_ids,
        )
        view = SelfRolePanelView(
            self.bot,
            guild_id=interaction.guild_id,
            panel_id=panel.panel_id,
        )
        msg = await interaction.channel.send(view=view)
        store.bind_message(panel.panel_id, msg.id)
        view.track(msg)
        await interaction.response.send_message(
            view=ui.ok("Self-role panel posted."),
            ephemeral=True,
        )


class SelfRolePanelView(ui.PersistentView):
    """Persistent Components V2 role picker panel (toggles selected roles)."""

    def build(self) -> None:
        guild_id = self.state.get("guild_id")
        panel_id = self.state.get("panel_id")
        panel = get_role_store(self.bot).get_panel(panel_id)

        title = panel.title if panel else "Self Roles"
        description = (
            panel.description
            if panel
            else "Pick roles from the menu below\nto add or remove them."
        )

        guild = self.bot.get_guild(guild_id) if guild_id else None
        options: list[discord.SelectOption] = []

        if panel and guild:
            for rid in panel.role_ids[:25]:
                role = guild.get_role(rid)
                if role and not role.managed and not role.is_default():
                    options.append(
                        discord.SelectOption(
                            label=role.name[:100],
                            value=str(role.id),
                            description=f"Toggle @{role.name[:85]}",
                        )
                    )

        if not options:
            options = [discord.SelectOption(label="Role", value="0")]

        select = discord.ui.Select(
            placeholder="Toggle roles...",
            options=options,
            min_values=1,
            max_values=len(options),
            custom_id="aiko:selfrole:pick",
        )
        select.callback = self._on_pick

        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(f"### {emoji.get('roles')} {title}\n{description}"),
                discord.ui.ActionRow(select),
                color=ui.ACCENT,
            )
        )

    async def _on_pick(self, interaction: discord.Interaction) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return

        await interaction.response.defer(ephemeral=True)
        store = get_role_store(self.bot)
        panel = store.get_panel(self.state.get("panel_id"))
        if panel is None and interaction.message:
            panel = store.get_panel_by_message(interaction.message.id)
        if panel is None or panel.guild_id != interaction.guild_id:
            return await interaction.followup.send(
                view=ui.err("This self-role panel is no longer active."),
                ephemeral=True,
            )

        allowed_ids = set(panel.role_ids)
        values = interaction.data.get("values", []) if interaction.data else []
        bot_top = interaction.guild.me.top_role

        to_add: list[discord.Role] = []
        to_remove: list[discord.Role] = []
        failed: list[str] = []

        for raw_id in values:
            if not raw_id.isdigit() or raw_id == "0":
                continue
            rid = int(raw_id)
            if rid not in allowed_ids:
                continue
            role = interaction.guild.get_role(rid)
            if not role or role.managed or role.is_default() or role >= bot_top:
                if role:
                    failed.append(role.name)
                continue

            if role in interaction.user.roles:
                to_remove.append(role)
            else:
                to_add.append(role)

        added: list[str] = []
        removed: list[str] = []

        if to_add:
            try:
                await interaction.user.add_roles(*to_add, reason="Self-role toggle")
                added.extend(r.mention for r in to_add)
            except discord.Forbidden:
                for r in to_add:
                    try:
                        await interaction.user.add_roles(r, reason="Self-role toggle")
                        added.append(r.mention)
                    except discord.Forbidden:
                        failed.append(r.name)

        if to_remove:
            try:
                await interaction.user.remove_roles(*to_remove, reason="Self-role toggle")
                removed.extend(r.mention for r in to_remove)
            except discord.Forbidden:
                for r in to_remove:
                    try:
                        await interaction.user.remove_roles(r, reason="Self-role toggle")
                        removed.append(r.mention)
                    except discord.Forbidden:
                        failed.append(r.name)

        parts: list[str] = []
        if added:
            parts.append(f"**Added** {', '.join(added)}")
        if removed:
            parts.append(f"**Removed** {', '.join(removed)}")
        if failed:
            parts.append(f"**Failed** {', '.join(f'`@{n}`' for n in failed)}")

        text = "\n".join(parts) if parts else "No roles changed."
        view = ui.ok(text) if (added or removed) else ui.warn(text)
        await interaction.followup.send(view=view, ephemeral=True)
