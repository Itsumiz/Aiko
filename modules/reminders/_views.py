import math

import discord

from core import emoji, ui
from modules.reminders._store import ReminderRecord, get_reminder_store

REMINDERS_PER_PAGE = 5


def build_due_card(rec: ReminderRecord) -> discord.ui.DesignerView:
    return discord.ui.DesignerView(
        discord.ui.Container(
            discord.ui.TextDisplay(
                f"### {emoji.get('reminders')} Reminder\n"
                f"{rec.note}\n"
                f"-# Set <t:{rec.created_at}:R> · ID #{rec.id}"
            ),
            color=ui.ACCENT,
        )
    )


class ReminderListView(ui.PersistentView):
    """Paginated Components V2 list of a user's reminders with inline Cancel buttons."""

    def build(self) -> None:
        user_id = self.state.get("user_id")
        items_data = get_reminder_store(self.bot).list_for_user(user_id)

        total_pages = max(1, math.ceil(len(items_data) / REMINDERS_PER_PAGE))
        idx = max(0, min(int(self.state.get("page_index") or 0), total_pages - 1))
        chunk = items_data[idx * REMINDERS_PER_PAGE : (idx + 1) * REMINDERS_PER_PAGE]

        items: list[discord.ui.ViewItem] = [
            discord.ui.TextDisplay(f"### {emoji.get('reminders')} Your Reminders ({len(items_data)})"),
            discord.ui.Separator(),
        ]

        if chunk:
            for slot, rec in enumerate(chunk):
                preview = rec.note if len(rec.note) <= 75 else rec.note[:72] + "..."
                btn = discord.ui.Button(
                    label="Cancel",
                    emoji=emoji.obj("close"),
                    style=discord.ButtonStyle.danger,
                    custom_id=f"aiko:remind:cancel:{slot}",
                )
                btn.callback = self._make_cancel(slot)
                items.append(
                    discord.ui.Section(
                        discord.ui.TextDisplay(
                            f"**#{rec.id}** · <t:{rec.due_at}:R> (<t:{rec.due_at}:f>)\n-# {preview}"
                        ),
                        accessory=btn,
                    )
                )
        else:
            items.append(discord.ui.TextDisplay("*No active reminders — create one with `/remind`.*"))
            if user_id is None:
                fb = []
                for slot in range(REMINDERS_PER_PAGE):
                    b = discord.ui.Button(
                        label="Cancel",
                        style=discord.ButtonStyle.danger,
                        custom_id=f"aiko:remind:cancel:{slot}",
                    )
                    b.callback = self._make_cancel(slot)
                    fb.append(b)
                items.append(discord.ui.ActionRow(*fb))

        prev_btn = discord.ui.Button(
            label="◀",
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:remind:prev",
            disabled=(idx <= 0),
        )
        page_btn = discord.ui.Button(
            label=f"{idx + 1} / {total_pages}",
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:remind:indicator",
            disabled=True,
        )
        next_btn = discord.ui.Button(
            label="▶",
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:remind:next",
            disabled=(idx >= total_pages - 1),
        )
        prev_btn.callback = self._on_prev
        next_btn.callback = self._on_next

        items.append(discord.ui.ActionRow(prev_btn, page_btn, next_btn))
        self.add_item(discord.ui.Container(*items, color=ui.ACCENT))

    def _current_page(self, interaction: discord.Interaction) -> int:
        if "page_index" in self.state:
            return int(self.state["page_index"] or 0)
        if interaction.message:
            stack = list(interaction.message.components or [])
            while stack:
                comp = stack.pop()
                if getattr(comp, "custom_id", None) == "aiko:remind:indicator":
                    label = getattr(comp, "label", "") or ""
                    if "/" in label:
                        left = label.split("/", 1)[0].strip()
                        if left.isdigit():
                            return max(0, int(left) - 1)
                for child in getattr(comp, "children", None) or getattr(comp, "items", None) or ():
                    stack.append(child)
        return 0

    def _make_cancel(self, slot: int):
        async def _cb(interaction: discord.Interaction) -> None:
            uid = interaction.user.id
            idx = self._current_page(interaction)
            store = get_reminder_store(self.bot)
            recs = store.list_for_user(uid)
            chunk = recs[idx * REMINDERS_PER_PAGE : (idx + 1) * REMINDERS_PER_PAGE]
            if slot < len(chunk):
                store.delete(chunk[slot].id, user_id=uid)
            await self.renew(interaction, user_id=uid, page_index=idx)

        return _cb

    async def _on_prev(self, interaction: discord.Interaction) -> None:
        await self.renew(
            interaction,
            user_id=interaction.user.id,
            page_index=max(0, self._current_page(interaction) - 1),
        )

    async def _on_next(self, interaction: discord.Interaction) -> None:
        await self.renew(
            interaction,
            user_id=interaction.user.id,
            page_index=self._current_page(interaction) + 1,
        )
