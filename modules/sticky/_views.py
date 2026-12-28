import discord

from core import emoji, ui
from modules.sticky._store import StickyRecord, get_sticky_store


def build_sticky_view(rec: StickyRecord) -> discord.ui.DesignerView:
    return discord.ui.DesignerView(
        discord.ui.Container(
            discord.ui.TextDisplay(
                f"### {emoji.get('sticky')} {rec.title}\n"
                f"{rec.content}\n"
                f"-# Sticky message"
            ),
            color=ui.ACCENT,
        )
    )


class StickyEditModal(discord.ui.DesignerModal):
    def __init__(self, bot, channel: discord.TextChannel, *, initial_title: str = ""):
        super().__init__(title="Set Sticky Message")
        self.bot = bot
        self.channel = channel
        existing = get_sticky_store(bot).get(channel.id)

        self.title_input = discord.ui.InputText(
            style=discord.InputTextStyle.short,
            value=initial_title or (existing.title if existing else "Notice"),
            placeholder="Channel Notice",
            max_length=80,
            required=False,
        )
        self.content_input = discord.ui.InputText(
            style=discord.InputTextStyle.paragraph,
            value=existing.content if existing else "",
            placeholder="Message that stays pinned to the bottom of this channel...",
            max_length=1500,
            required=True,
        )
        self.add_item(discord.ui.Label("Title", self.title_input))
        self.add_item(discord.ui.Label("Content", self.content_input))

    async def callback(self, interaction: discord.Interaction) -> None:
        store = get_sticky_store(self.bot)
        old = store.get(self.channel.id)
        try:
            rec = store.set_sticky(
                channel_id=self.channel.id,
                guild_id=self.channel.guild.id,
                title=self.title_input.value or "Notice",
                content=self.content_input.value or "",
            )
        except ValueError as err:
            return await interaction.response.send_message(view=ui.err(str(err)), ephemeral=True)

        await interaction.response.defer(ephemeral=True)
        if old and old.last_message_id:
            try:
                old_msg = await self.channel.fetch_message(old.last_message_id)
                await old_msg.delete()
            except discord.HTTPException:
                pass

        sent = await self.channel.send(view=build_sticky_view(rec))
        store.set_last_message(self.channel.id, sent.id)
        await interaction.followup.send(view=ui.ok(f"Sticky message active in {self.channel.mention}."), ephemeral=True)
