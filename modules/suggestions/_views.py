import discord

from core import emoji, ui
from modules.suggestions._store import get_suggestion_store

_STATUS_STYLE: dict[str, tuple[str, int]] = {
    "open": ("Open", ui.ACCENT),
    "approved": ("Approved", ui.GREEN),
    "denied": ("Denied", ui.RED),
}


class SuggestionDecisionModal(discord.ui.DesignerModal):
    def __init__(self, bot, message_id: int, decision: str):
        super().__init__(title=f"{decision.title()} Suggestion")
        self.bot = bot
        self.message_id = message_id
        self.decision = decision
        self.note_input = discord.ui.InputText(
            style=discord.InputTextStyle.paragraph,
            placeholder="Optional staff note explaining the decision...",
            max_length=300,
            required=False,
        )
        self.add_item(discord.ui.Label("Staff Note", self.note_input))

    async def callback(self, interaction: discord.Interaction) -> None:
        store = get_suggestion_store(self.bot)
        rec = store.set_decision(
            self.message_id,
            self.decision,
            staff_id=interaction.user.id,
            note=self.note_input.value or "",
        )
        if not rec:
            return await interaction.response.send_message(
                view=ui.err("Suggestion record not found."),
                ephemeral=True,
            )
        view = SuggestionView(self.bot, message_id=self.message_id, guild_id=interaction.guild_id)
        await interaction.response.edit_message(view=view)


class SuggestionView(ui.PersistentView):
    """Persistent Components V2 suggestion card with live vote tallies and staff approval."""

    def build(self) -> None:
        message_id = self.state.get("message_id")
        guild_id = self.state.get("guild_id")
        store = get_suggestion_store(self.bot)
        rec = store.get(message_id)
        ups, downs = store.vote_counts(message_id)

        num = f"#{rec.number}" if rec else ""
        status_key = rec.status if rec else "open"
        status_label, color = _STATUS_STYLE.get(status_key, ("Open", ui.ACCENT))
        author_line = f"<@{rec.author_id}>" if rec else "—"
        when = f" · <t:{rec.created_at}:R>" if (rec and rec.created_at) else ""
        body = rec.content if rec else "*suggestion*"

        guild = self.bot.get_guild(rec.guild_id if rec else guild_id) if (rec or guild_id) else None
        author = (guild.get_member(rec.author_id) if (guild and rec) else None) or (
            self.bot.get_user(rec.author_id) if rec else None
        )

        locked = status_key != "open"
        up_btn = discord.ui.Button(
            label=str(ups),
            emoji=emoji.obj("upvote"),
            style=discord.ButtonStyle.success if not locked else discord.ButtonStyle.secondary,
            custom_id="aiko:suggest:up",
            disabled=locked,
        )
        down_btn = discord.ui.Button(
            label=str(downs),
            emoji=emoji.obj("downvote"),
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:suggest:down",
            disabled=locked,
        )
        approve_btn = discord.ui.Button(
            label="Approve",
            emoji=emoji.obj("ok"),
            style=discord.ButtonStyle.success,
            custom_id="aiko:suggest:approve",
            disabled=(status_key == "approved"),
        )
        deny_btn = discord.ui.Button(
            label="Deny",
            emoji=emoji.obj("err"),
            style=discord.ButtonStyle.danger,
            custom_id="aiko:suggest:deny",
            disabled=(status_key == "denied"),
        )
        up_btn.callback = self._on_up
        down_btn.callback = self._on_down
        approve_btn.callback = self._on_approve
        deny_btn.callback = self._on_deny

        header = discord.ui.TextDisplay(
            f"### {emoji.get('suggestions')} Suggestion {num} · `{status_label}`\n"
            f"-# By {author_line}{when}"
        )
        top: discord.ui.ViewItem = (
            discord.ui.Section(header, accessory=discord.ui.Thumbnail(author.display_avatar.url))
            if author
            else header
        )

        items: list[discord.ui.ViewItem] = [
            top,
            discord.ui.Separator(),
            discord.ui.TextDisplay(body),
        ]
        if rec and rec.status != "open":
            staff_ref = f"<@{rec.staff_id}>" if rec.staff_id else "Staff"
            note = f"\n{rec.staff_note}" if rec.staff_note else ""
            items.append(discord.ui.Separator())
            items.append(discord.ui.TextDisplay(f"**{status_label}** by {staff_ref}{note}"))

        items.append(discord.ui.ActionRow(up_btn, down_btn, approve_btn, deny_btn))
        self.add_item(discord.ui.Container(*items, color=color))

    def _msg_id(self, interaction: discord.Interaction) -> int | None:
        return self.state.get("message_id") or (interaction.message.id if interaction.message else None)

    async def _vote(self, interaction: discord.Interaction, vote: int) -> None:
        mid = self._msg_id(interaction)
        store = get_suggestion_store(self.bot)
        rec = store.get(mid)
        if not rec:
            return await interaction.response.send_message(
                view=ui.err("Suggestion not found."),
                ephemeral=True,
            )
        if rec.status != "open":
            return await interaction.response.send_message(
                view=ui.warn("Voting is closed on this suggestion."),
                ephemeral=True,
            )
        store.toggle_vote(mid, interaction.user.id, vote)
        await self.renew(interaction, message_id=mid, guild_id=interaction.guild_id)

    async def _on_up(self, interaction: discord.Interaction) -> None:
        await self._vote(interaction, 1)

    async def _on_down(self, interaction: discord.Interaction) -> None:
        await self._vote(interaction, -1)

    async def _on_approve(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        mid = self._msg_id(interaction)
        if mid:
            await interaction.response.send_modal(SuggestionDecisionModal(self.bot, mid, "approved"))

    async def _on_deny(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        mid = self._msg_id(interaction)
        if mid:
            await interaction.response.send_modal(SuggestionDecisionModal(self.bot, mid, "denied"))
