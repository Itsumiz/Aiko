from datetime import UTC, datetime

import discord

from core import emoji, ui
from modules.raffles._store import RaffleRecord, get_raffle_store


def evaluate_member(member: discord.Member, rec: RaffleRecord) -> tuple[bool, list[str], int, list[str]]:
    """Return (eligible, failure_reasons, ticket_weight, bonus_reasons)."""
    now = datetime.now(UTC)
    failures: list[str] = []

    if rec.required_role_id and not any(r.id == rec.required_role_id for r in member.roles):
        failures.append(f"Requires role <@&{rec.required_role_id}>")

    if rec.min_account_days > 0:
        acc_days = (now - member.created_at).days
        if acc_days < rec.min_account_days:
            failures.append(f"Account age `{acc_days}d` < `{rec.min_account_days}d` required")

    if rec.min_server_days > 0 and member.joined_at:
        srv_days = (now - member.joined_at).days
        if srv_days < rec.min_server_days:
            failures.append(f"Server tenure `{srv_days}d` < `{rec.min_server_days}d` required")

    weight = 1
    bonuses: list[str] = []
    if rec.bonus_role_id and any(r.id == rec.bonus_role_id for r in member.roles) and rec.bonus_multiplier > 1:
        weight = max(weight, rec.bonus_multiplier)
        bonuses.append(f"<@&{rec.bonus_role_id}> (`{rec.bonus_multiplier}x`)")
    if member.premium_since and rec.booster_multiplier > 1:
        if rec.bonus_role_id and bonuses:
            weight += rec.booster_multiplier - 1
        else:
            weight = max(weight, rec.booster_multiplier)
        bonuses.append(f"Server Booster (`+{rec.booster_multiplier - 1}` / `{rec.booster_multiplier}x`)")

    return not failures, failures, weight, bonuses


async def finalize_raffle(
    bot,
    message_id: int,
    *,
    announce: bool = True,
    reroll: bool = False,
) -> tuple[RaffleRecord | None, list[int]]:
    store = get_raffle_store(bot)
    rec, winners = store.finish(message_id)
    if not rec:
        return None, []

    ch = bot.get_channel(rec.channel_id)
    if isinstance(ch, (discord.TextChannel, discord.Thread)):
        view = RaffleCardView(bot, message_id=rec.message_id, guild_id=rec.guild_id)
        try:
            msg = await ch.fetch_message(rec.message_id)
            await msg.edit(view=view)
        except discord.HTTPException:
            pass

        if announce:
            if winners:
                mentions = ", ".join(f"<@{u}>" for u in winners)
                label = "Rerolled Raffle Winner" if reroll else "Raffle Ended"
                text = (
                    f"### {emoji.get('trophy')} {label}\n"
                    f"**Prize** {rec.prize}\n"
                    f"**Winner{'s' if len(winners) != 1 else ''}** {mentions}"
                )
                color = ui.GREEN
            else:
                text = f"### {emoji.get('giveaways')} Raffle Ended\n**Prize** {rec.prize}\nNo eligible entries."
                color = ui.YELLOW
            try:
                await ch.send(
                    view=discord.ui.DesignerView(discord.ui.Container(discord.ui.TextDisplay(text), color=color)),
                    allowed_mentions=discord.AllowedMentions(users=True),
                )
            except discord.HTTPException:
                pass

    return rec, winners


class RaffleCardView(ui.PersistentView):
    """Multi-container persistent CV2 Raffle card with entry gates, bonus multipliers, and eligibility check."""

    def build(self) -> None:
        message_id = self.state.get("message_id")
        store = get_raffle_store(self.bot)
        rec = store.get(message_id)
        uniq, tickets = store.stats(message_id)

        prize = rec.prize if rec else "Raffle"
        host = f"<@{rec.host_id}>" if rec else "—"
        wc = rec.winner_count if rec else 1
        ended = bool(rec and rec.ended)

        reqs: list[str] = []
        perks: list[str] = []
        if rec:
            if rec.required_role_id:
                reqs.append(f"Role <@&{rec.required_role_id}>")
            if rec.min_account_days:
                reqs.append(f"Account `{rec.min_account_days}d+`")
            if rec.min_server_days:
                reqs.append(f"Member `{rec.min_server_days}d+`")
            if rec.booster_multiplier > 1:
                perks.append(f"Boosters `{rec.booster_multiplier}x`")
            if rec.bonus_role_id and rec.bonus_multiplier > 1:
                perks.append(f"<@&{rec.bonus_role_id}> `{rec.bonus_multiplier}x`")

        rules_lines: list[str] = []
        if reqs:
            rules_lines.append(f"**Requirements** {' · '.join(reqs)}")
        if perks:
            rules_lines.append(f"**Bonus Entries** {' · '.join(perks)}")

        if ended and rec:
            win_str = ", ".join(f"<@{u}>" for u in rec.winners) if rec.winners else "*no valid entries*"
            top_body = (
                f"### {emoji.get('trophy')} {prize}\n"
                f"**Ended** <t:{rec.ends_at}:R> · **Entrants** `{uniq}` (`{tickets}` tickets)\n"
                f"**Winner{'s' if len(rec.winners) != 1 else ''}** {win_str}\n"
                f"-# Hosted by {host}"
            )
            reroll_btn = discord.ui.Button(
                label="Reroll",
                emoji=emoji.obj("refresh"),
                style=discord.ButtonStyle.secondary,
                custom_id="aiko:raffle:reroll",
            )
            reroll_btn.callback = self._on_reroll
            row = discord.ui.ActionRow(reroll_btn)
            color = ui.YELLOW
        else:
            ends = f"<t:{rec.ends_at}:R> (<t:{rec.ends_at}:f>)" if rec else "—"
            top_body = (
                f"### {emoji.get('giveaways')} {prize}\n"
                f"**Ends** {ends}\n"
                f"**Winners** `{wc}` · **Entrants** `{uniq}` (`{tickets}` weighted tickets)\n"
                f"-# Hosted by {host}"
            )
            enter_btn = discord.ui.Button(
                label=f"Enter ({uniq})",
                emoji=emoji.obj("giveaways"),
                style=discord.ButtonStyle.success,
                custom_id="aiko:raffle:enter",
            )
            enter_btn.callback = self._on_enter

            check_btn = discord.ui.Button(
                label="Check My Odds",
                emoji=emoji.obj("info"),
                style=discord.ButtonStyle.secondary,
                custom_id="aiko:raffle:odds",
            )
            check_btn.callback = self._on_odds
            row = discord.ui.ActionRow(enter_btn, check_btn)
            color = ui.ACCENT

        items: list[discord.ui.ViewItem] = [discord.ui.TextDisplay(top_body)]
        if rules_lines:
            items.append(discord.ui.Separator())
            items.append(discord.ui.TextDisplay("\n".join(rules_lines)))
        items.append(row)
        self.add_item(discord.ui.Container(*items, color=color))

    def _msg_id(self, interaction: discord.Interaction) -> int | None:
        return self.state.get("message_id") or (interaction.message.id if interaction.message else None)

    async def _on_enter(self, interaction: discord.Interaction) -> None:
        mid = self._msg_id(interaction)
        store = get_raffle_store(self.bot)
        rec = store.get(mid)
        if not rec or not isinstance(interaction.user, discord.Member):
            return await interaction.response.send_message(view=ui.err("Raffle not found."), ephemeral=True)
        if rec.ended:
            return await interaction.response.send_message(view=ui.warn("This raffle already ended."), ephemeral=True)

        eligible, failures, weight, bonuses = evaluate_member(interaction.user, rec)
        if not eligible:
            return await interaction.response.send_message(
                view=ui.card(
                    f"{emoji.get('err')} Not Eligible",
                    "\n".join(f"• {f}" for f in failures),
                    color=ui.RED,
                ),
                ephemeral=True,
            )

        entered, _, _ = store.toggle_entry(mid, interaction.user.id, weight)
        fresh = RaffleCardView(self.bot, message_id=mid, guild_id=interaction.guild_id)
        await interaction.response.edit_message(view=fresh)
        if entered:
            perk_txt = f" ({', '.join(bonuses)})" if bonuses else ""
            await interaction.followup.send(
                view=ui.ok(f"Entered with **`{weight}`** {'ticket' if weight == 1 else 'tickets'}{perk_txt}!"),
                ephemeral=True,
            )
        else:
            await interaction.followup.send(view=ui.warn("Removed your entry."), ephemeral=True)

    async def _on_odds(self, interaction: discord.Interaction) -> None:
        mid = self._msg_id(interaction)
        store = get_raffle_store(self.bot)
        rec = store.get(mid)
        if not rec or not isinstance(interaction.user, discord.Member):
            return await interaction.response.send_message(view=ui.err("Raffle not found."), ephemeral=True)

        eligible, failures, weight, bonuses = evaluate_member(interaction.user, rec)
        uniq, total = store.stats(mid)
        if not eligible:
            body = "**Status** Ineligible\n" + "\n".join(f"• {f}" for f in failures)
            color = ui.RED
        else:
            denom = max(total, weight)
            pct = (weight / denom) * 100
            perk_line = ", ".join(bonuses) if bonuses else "Standard (`1x`)"
            body = (
                f"**Status** Eligible\n"
                f"**Your Weight** `{weight}` ticket(s) · {perk_line}\n"
                f"**Current Pool** `{uniq}` entrants (`{total}` total tickets) · ~`{pct:.1f}%` single-draw share"
            )
            color = ui.GREEN
        await interaction.response.send_message(
            view=ui.card(f"{emoji.get('giveaways')} Eligibility & Odds", body, color=color),
            ephemeral=True,
        )

    async def _on_reroll(self, interaction: discord.Interaction) -> None:
        mid = self._msg_id(interaction)
        rec = get_raffle_store(self.bot).get(mid)
        if not rec:
            return await interaction.response.send_message(view=ui.err("Raffle not found."), ephemeral=True)
        allowed = interaction.user.id == rec.host_id or (
            isinstance(interaction.user, discord.Member)
            and interaction.user.guild_permissions.manage_guild
        )
        if not allowed:
            return await interaction.response.send_message(view=ui.err("Only the host or staff can reroll."), ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        _, winners = await finalize_raffle(self.bot, mid, announce=True, reroll=True)
        if winners:
            await interaction.followup.send(
                view=ui.ok("Rerolled: " + ", ".join(f"<@{u}>" for u in winners)),
                ephemeral=True,
            )
        else:
            await interaction.followup.send(view=ui.warn("No entries to reroll."), ephemeral=True)
