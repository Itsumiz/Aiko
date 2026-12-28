import discord

from core import emoji, ui
from modules.giveaways._store import GiveawayRecord, get_giveaway_store


async def finalize_giveaway(
    bot,
    message_id: int,
    *,
    announce: bool = True,
    reroll: bool = False,
) -> tuple[GiveawayRecord | None, list[int]]:
    store = get_giveaway_store(bot)
    rec, winners = store.finish(message_id)
    if not rec:
        return None, []

    ch = bot.get_channel(rec.channel_id)
    if isinstance(ch, discord.TextChannel):
        view = GiveawayView(bot, message_id=rec.message_id, guild_id=rec.guild_id)
        try:
            msg = await ch.fetch_message(rec.message_id)
            await msg.edit(view=view)
        except discord.HTTPException:
            pass

        if announce:
            if winners:
                mentions = ", ".join(f"<@{uid}>" for uid in winners)
                label = "Rerolled Winner" if reroll else "Giveaway Ended"
                text = (
                    f"### {emoji.get('trophy')} {label}\n"
                    f"**Prize** {rec.prize}\n"
                    f"**Winner{'s' if len(winners) != 1 else ''}** {mentions}"
                )
                color = ui.GREEN
            else:
                text = (
                    f"### {emoji.get('giveaways')} Giveaway Ended\n"
                    f"**Prize** {rec.prize}\n"
                    f"No valid entries were submitted."
                )
                color = ui.YELLOW
            try:
                await ch.send(
                    view=discord.ui.DesignerView(
                        discord.ui.Container(discord.ui.TextDisplay(text), color=color)
                    ),
                    allowed_mentions=discord.AllowedMentions(users=True),
                )
            except discord.HTTPException:
                pass

    return rec, winners


class GiveawayView(ui.PersistentView):
    """Persistent Components V2 giveaway card with live entries and reroll."""

    def build(self) -> None:
        message_id = self.state.get("message_id")
        store = get_giveaway_store(self.bot)
        rec = store.get(message_id)
        count = store.entry_count(message_id)

        prize = rec.prize if rec else "Giveaway"
        host = f"<@{rec.host_id}>" if rec else "—"
        wc = rec.winner_count if rec else 1
        ended = bool(rec and rec.ended)

        if ended and rec:
            win_str = (
                ", ".join(f"<@{u}>" for u in rec.winners)
                if rec.winners
                else "*no valid entries*"
            )
            body = (
                f"### {emoji.get('trophy')} {prize}\n"
                f"**Ended** <t:{rec.ends_at}:R> · **Entries** `{count}`\n"
                f"**Winner{'s' if len(rec.winners) != 1 else ''}** {win_str}\n"
                f"-# Hosted by {host}"
            )
            reroll_btn = discord.ui.Button(
                label="Reroll",
                emoji=emoji.obj("refresh"),
                style=discord.ButtonStyle.secondary,
                custom_id="aiko:giveaway:reroll",
            )
            reroll_btn.callback = self._on_reroll
            row = discord.ui.ActionRow(reroll_btn)
            color = ui.YELLOW
        else:
            ends = f"<t:{rec.ends_at}:R> (<t:{rec.ends_at}:f>)" if rec else "—"
            body = (
                f"### {emoji.get('giveaways')} {prize}\n"
                f"**Ends** {ends}\n"
                f"**Winners** `{wc}` · **Entries** `{count}`\n"
                f"-# Hosted by {host}"
            )
            enter_btn = discord.ui.Button(
                label=f"Enter ({count})",
                emoji=emoji.obj("giveaways"),
                style=discord.ButtonStyle.success,
                custom_id="aiko:giveaway:enter",
            )
            enter_btn.callback = self._on_enter
            row = discord.ui.ActionRow(enter_btn)
            color = ui.ACCENT

        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(body),
                row,
                color=color,
            )
        )

    def _msg_id(self, interaction: discord.Interaction) -> int | None:
        return self.state.get("message_id") or (interaction.message.id if interaction.message else None)

    async def _on_enter(self, interaction: discord.Interaction) -> None:
        mid = self._msg_id(interaction)
        store = get_giveaway_store(self.bot)
        rec = store.get(mid)
        if not rec:
            return await interaction.response.send_message(
                view=ui.err("Giveaway not found."),
                ephemeral=True,
            )
        if rec.ended:
            return await interaction.response.send_message(
                view=ui.warn("This giveaway has already ended."),
                ephemeral=True,
            )

        entered, _ = store.toggle_entry(mid, interaction.user.id)
        fresh = GiveawayView(self.bot, message_id=mid, guild_id=interaction.guild_id)
        await interaction.response.edit_message(view=fresh)
        msg = "You entered the giveaway!" if entered else "You left the giveaway."
        await interaction.followup.send(
            view=ui.ok(msg) if entered else ui.warn(msg),
            ephemeral=True,
        )

    async def _on_reroll(self, interaction: discord.Interaction) -> None:
        mid = self._msg_id(interaction)
        store = get_giveaway_store(self.bot)
        rec = store.get(mid)
        if not rec:
            return await interaction.response.send_message(
                view=ui.err("Giveaway not found."),
                ephemeral=True,
            )
        is_allowed = interaction.user.id == rec.host_id or (
            isinstance(interaction.user, discord.Member)
            and interaction.user.guild_permissions.manage_guild
        )
        if not is_allowed:
            return await interaction.response.send_message(
                view=ui.err("Only the giveaway host or staff can reroll."),
                ephemeral=True,
            )

        await interaction.response.defer(ephemeral=True)
        _, winners = await finalize_giveaway(self.bot, mid, announce=True, reroll=True)
        if winners:
            mentions = ", ".join(f"<@{u}>" for u in winners)
            await interaction.followup.send(view=ui.ok(f"Rerolled: {mentions}"), ephemeral=True)
        else:
            await interaction.followup.send(view=ui.warn("No entries to pick from."), ephemeral=True)
