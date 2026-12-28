import discord

from core import ui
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
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:selfrole:setup:edit",
        )
        post_btn = discord.ui.Button(
            label="Post Panel Here",
            style=discord.ButtonStyle.primary,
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
                    f"### ✦ Self-Role Builder\n"
                    f"**Title** {draft.title}\n"
                    f"**Roles ({len(draft.role_ids)})** {roles_text}\n"
                    f"-# {draft.description}"
                ),
                discord.ui.ActionRow(role_select),
                discord.ui.ActionRow(post_btn, edit_btn, clear_btn),
                color=ui.ACCENT,
            )
        )

    async def _guard(self, interaction: discord.Interaction) -> bool:
        if (
            interaction.guild_id
            and isinstance(interaction.user, discord.Member)
            and interaction.user.guild_permissions.manage_roles
        ):
            return True
        await interaction.response.send_message(
            view=ui.err("Missing permissions: `manage_roles`."),
            ephemeral=True,
        )
        return False

    async def _on_roles(self, interaction: discord.Interaction) -> None:
        if not await self._guard(interaction) or not interaction.guild:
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
        if not await self._guard(interaction):
            return
        await interaction.response.send_modal(SelfRoleEditModal(self.bot, interaction.guild_id))

    async def _on_clear(self, interaction: discord.Interaction) -> None:
        if not await self._guard(interaction):
            return
        get_role_store(self.bot).save_draft(interaction.guild_id, role_ids=[])
        await self.renew(interaction, guild_id=interaction.guild_id)

    async def _on_post(self, interaction: discord.Interaction) -> None:
        if not await self._guard(interaction):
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
                discord.ui.TextDisplay(f"### ✦ {title}\n{description}"),
                discord.ui.ActionRow(select),
                color=ui.ACCENT,
            )
        )

    async def _on_pick(self, interaction: discord.Interaction) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return

        values = interaction.data.get("values", []) if interaction.data else []
        bot_top = interaction.guild.me.top_role

        added: list[str] = []
        removed: list[str] = []
        failed: list[str] = []

        for raw_id in values:
            if not raw_id.isdigit() or raw_id == "0":
                continue
            role = interaction.guild.get_role(int(raw_id))
            if not role or role.managed or role.is_default() or role >= bot_top:
                if role:
                    failed.append(role.name)
                continue

            try:
                if role in interaction.user.roles:
                    await interaction.user.remove_roles(role, reason="Self-role toggle")
                    removed.append(role.mention)
                else:
                    await interaction.user.add_roles(role, reason="Self-role toggle")
                    added.append(role.mention)
            except discord.Forbidden:
                failed.append(role.name)

        parts: list[str] = []
        if added:
            parts.append(f"**Added** {', '.join(added)}")
        if removed:
            parts.append(f"**Removed** {', '.join(removed)}")
        if failed:
            parts.append(f"**Failed** {', '.join(f'`@{n}`' for n in failed)}")

        text = "\n".join(parts) if parts else "No roles changed."
        view = ui.ok(text) if (added or removed) else ui.warn(text)
        await interaction.response.send_message(view=view, ephemeral=True)
