import discord

from core import emoji, ui
from modules.starboard._store import get_starboard_store

_IMG_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".webp")


def build_starboard_card(
    message: discord.Message,
    *,
    star_emoji: str,
    count: int,
) -> discord.ui.DesignerView:
    text = (message.content or "").strip()
    if len(text) > 1500:
        text = text[:1497].rstrip() + "..."

    gallery = [
        discord.MediaGalleryItem(a.url)
        for a in message.attachments[:10]
        if a.filename.lower().endswith(_IMG_EXTS)
    ]
    other = [
        f"[{a.filename}]({a.url})"
        for a in message.attachments[:6]
        if not a.filename.lower().endswith(_IMG_EXTS)
    ]
    body = text or ("*(media)*" if gallery else "*(no text)*")
    if other:
        body += "\n" + " · ".join(other)

    items: list[discord.ui.ViewItem] = [
        discord.ui.Section(
            discord.ui.TextDisplay(
                f"### {star_emoji} **{count}** · {message.author.display_name}\n"
                f"{body}\n"
                f"-# In {message.channel.mention} · {discord.utils.format_dt(message.created_at, style='R')}"
            ),
            accessory=discord.ui.Thumbnail(message.author.display_avatar.url),
        )
    ]
    if gallery:
        items.append(discord.ui.MediaGallery(*gallery))

    items.append(
        discord.ui.ActionRow(
            discord.ui.Button(
                label="Jump to Message",
                style=discord.ButtonStyle.link,
                url=message.jump_url,
            )
        )
    )
    return discord.ui.DesignerView(discord.ui.Container(*items, color=ui.YELLOW))


class StarboardEmojiModal(discord.ui.DesignerModal):
    def __init__(self, bot, guild_id: int):
        super().__init__(title="Starboard Reaction Emoji")
        self.bot = bot
        self.guild_id = guild_id
        current = get_starboard_store(bot).get_config(guild_id).emoji
        self.emoji_input = discord.ui.InputText(
            style=discord.InputTextStyle.short,
            value=current,
            placeholder="e.g. ⭐ or 🔥 or <:star:123456>",
            max_length=64,
            required=True,
        )
        self.add_item(discord.ui.Label("Emoji", self.emoji_input))

    async def callback(self, interaction: discord.Interaction) -> None:
        get_starboard_store(self.bot).update_config(
            self.guild_id, emoji=self.emoji_input.value or "⭐"
        )
        await interaction.response.edit_message(
            view=StarboardSetupView(self.bot, guild_id=self.guild_id, status="emoji updated")
        )


class StarboardSetupView(ui.PersistentView):
    """Interactive Components V2 starboard configuration panel."""

    def build(self) -> None:
        guild_id = self.state.get("guild_id")
        cfg = get_starboard_store(self.bot).get_config(guild_id)
        status = self.state.get("status")

        ch = f"<#{cfg.channel_id}>" if cfg.channel_id else "*off*"
        self_st = f"{emoji.get('on')} Allowed" if cfg.self_star else f"{emoji.get('off')} Blocked"

        ch_select = discord.ui.Select(
            select_type=discord.ComponentType.channel_select,
            channel_types=[discord.ChannelType.text],
            placeholder="Select starboard channel",
            custom_id="aiko:starboard:channel",
        )
        thresh_btn = discord.ui.Button(
            label=f"Threshold: {cfg.threshold}",
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:starboard:threshold",
        )
        self_btn = discord.ui.Button(
            label=f"Self-Star: {'On' if cfg.self_star else 'Off'}",
            style=discord.ButtonStyle.success if cfg.self_star else discord.ButtonStyle.secondary,
            custom_id="aiko:starboard:selfstar",
        )
        emoji_btn = discord.ui.Button(
            label="Change Emoji",
            emoji=emoji.obj("edit"),
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:starboard:emoji",
        )
        ch_select.callback = self._on_channel
        thresh_btn.callback = self._on_threshold
        self_btn.callback = self._on_selfstar
        emoji_btn.callback = self._on_emoji

        footer = f"-# {status}" if status else "-# Use /starboard threshold <n> for custom thresholds"
        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(
                    f"### {emoji.get('starboard')} Starboard Setup\n"
                    f"**Channel** {ch} · **Emoji** {cfg.emoji}\n"
                    f"**Threshold** `{cfg.threshold}` · **Self-Star** {self_st}"
                ),
                discord.ui.ActionRow(ch_select),
                discord.ui.ActionRow(thresh_btn, self_btn, emoji_btn),
                discord.ui.TextDisplay(footer),
                color=ui.ACCENT,
            )
        )

    async def _on_channel(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        vals = interaction.data.get("values", []) if interaction.data else []
        cid = int(vals[0]) if vals else None
        get_starboard_store(self.bot).update_config(interaction.guild_id, channel_id=cid)
        await self.renew(interaction, guild_id=interaction.guild_id, status="channel updated")

    async def _on_threshold(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        store = get_starboard_store(self.bot)
        cfg = store.get_config(interaction.guild_id)
        steps = (2, 3, 4, 5, 7, 10)
        nxt = next((s for s in steps if s > cfg.threshold), steps[0])
        store.update_config(interaction.guild_id, threshold=nxt)
        await self.renew(interaction, guild_id=interaction.guild_id, status=f"threshold set to {nxt}")

    async def _on_selfstar(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        store = get_starboard_store(self.bot)
        cfg = store.get_config(interaction.guild_id)
        store.update_config(interaction.guild_id, self_star=not cfg.self_star)
        await self.renew(interaction, guild_id=interaction.guild_id, status="self-star toggled")

    async def _on_emoji(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        await interaction.response.send_modal(StarboardEmojiModal(self.bot, interaction.guild_id))
