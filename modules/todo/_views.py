import io
import math

import discord

from core import emoji, ui
from modules.todo._store import get_todo_store

_PER_PAGE = 5
_PRIO_BADGE = {"high": "[HIGH]", "normal": "[MED]", "low": "[LOW]"}


class TodoAddModal(discord.ui.DesignerModal):
    def __init__(self, bot, *, parent: "TodoBoardView"):
        self.bot = bot
        self.parent = parent

        self.title_in = discord.ui.InputText(placeholder="e.g. Review PR #42", max_length=150)
        self.note_in = discord.ui.InputText(
            style=discord.InputTextStyle.paragraph,
            placeholder="Optional notes or links...",
            max_length=280,
            required=False,
        )
        self.prio_in = discord.ui.RadioGroup(
            options=[
                discord.RadioGroupOption(label="High Priority", value="high"),
                discord.RadioGroupOption(label="Normal Priority", value="normal", default=True),
                discord.RadioGroupOption(label="Low Priority", value="low"),
            ]
        )
        self.pin_in = discord.ui.Checkbox(default=False)

        super().__init__(
            discord.ui.Label("Task", self.title_in),
            discord.ui.Label("Notes / Link", self.note_in),
            discord.ui.Label("Priority", self.prio_in),
            discord.ui.Label("Pin to Top", self.pin_in),
            title="New Todo Item",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        title = (self.title_in.value or "").strip()
        if not title:
            return await interaction.response.send_message(view=ui.err("Task title cannot be empty."), ephemeral=True)
        get_todo_store(self.bot).add(
            interaction.user.id,
            title,
            note=self.note_in.value or "",
            priority=self.prio_in.value or "normal",
            pinned=bool(self.pin_in.value),
        )
        await self.parent.refresh(interaction, mode="open", page=1)


class TodoBoardView(discord.ui.DesignerView):
    """User-installable multi-container CV2 personal checklist with inline check-off & Markdown export."""

    def __init__(self, bot, *, owner_id: int, mode: str = "open", page: int = 1):
        super().__init__(timeout=600)
        self.bot = bot
        self.owner_id = owner_id
        self.mode = mode
        self.page = max(1, page)
        self._build()

    def _build(self) -> None:
        self.clear_items()
        store = get_todo_store(self.bot)
        open_all = store.list_user(self.owner_id, mode="open")
        done_all = store.list_user(self.owner_id, mode="done")
        items = open_all if self.mode == "open" else (done_all if self.mode == "done" else open_all + done_all)

        total_pages = max(1, math.ceil(len(items) / _PER_PAGE))
        self.page = min(self.page, total_pages)
        chunk = items[(self.page - 1) * _PER_PAGE : self.page * _PER_PAGE]

        add_btn = discord.ui.Button(label="Add Task", emoji=emoji.obj("add"), style=discord.ButtonStyle.success)
        add_btn.callback = self._on_add

        rows: list[discord.ui.ViewItem] = [
            discord.ui.Section(
                discord.ui.TextDisplay(
                    f"### {emoji.get('bookmark')} Personal Todo List\n"
                    f"**Open** `{len(open_all)}` · **Done** `{len(done_all)}` · Page `{self.page}/{total_pages}`"
                ),
                accessory=add_btn,
            ),
            discord.ui.Separator(),
        ]

        if not chunk:
            empty_msg = (
                "*All caught up! Click **Add Task** to add something.*"
                if self.mode == "open"
                else "*No tasks in this view.*"
            )
            rows.append(discord.ui.TextDisplay(empty_msg))
        else:
            for item in chunk:
                pin_tag = f"{emoji.get('pin')} " if item.pinned else ""
                prio = _PRIO_BADGE.get(item.priority, "")
                title_md = f"~~{item.title}~~" if item.done else f"**{item.title}**"
                note_md = f"\n-# {item.note[:140]}" if item.note else ""
                btn = discord.ui.Button(
                    label="Undo" if item.done else "Done",
                    emoji=emoji.obj("refresh" if item.done else "ok"),
                    style=discord.ButtonStyle.secondary if item.done else discord.ButtonStyle.success,
                )
                btn.callback = self._make_toggle(item.todo_id)
                rows.append(
                    discord.ui.Section(
                        discord.ui.TextDisplay(f"{pin_tag}`{prio}` {title_md}{note_md}"),
                        accessory=btn,
                    )
                )

        # Filter + pagination row
        open_tab = discord.ui.Button(
            label=f"Open ({len(open_all)})",
            style=discord.ButtonStyle.success if self.mode == "open" else discord.ButtonStyle.secondary,
        )
        open_tab.callback = self._make_mode("open")

        done_tab = discord.ui.Button(
            label=f"Done ({len(done_all)})",
            style=discord.ButtonStyle.success if self.mode == "done" else discord.ButtonStyle.secondary,
        )
        done_tab.callback = self._make_mode("done")

        clear_btn = discord.ui.Button(
            label="Clear Done",
            emoji=emoji.obj("delete"),
            style=discord.ButtonStyle.danger,
            disabled=not done_all,
        )
        clear_btn.callback = self._on_clear_done

        export_btn = discord.ui.Button(
            label="Export .md",
            emoji=emoji.obj("transcript"),
            style=discord.ButtonStyle.secondary,
            disabled=not (open_all or done_all),
        )
        export_btn.callback = self._on_export

        rows.append(discord.ui.Separator())
        rows.append(discord.ui.ActionRow(open_tab, done_tab, clear_btn, export_btn))

        if total_pages > 1:
            prev_btn = discord.ui.Button(label="Prev", emoji=emoji.obj("prev"), style=discord.ButtonStyle.secondary, disabled=self.page <= 1)
            prev_btn.callback = self._on_prev
            next_btn = discord.ui.Button(label="Next", emoji=emoji.obj("next"), style=discord.ButtonStyle.secondary, disabled=self.page >= total_pages)
            next_btn.callback = self._on_next
            rows.append(discord.ui.ActionRow(prev_btn, next_btn))

        self.add_item(discord.ui.Container(*rows, color=ui.ACCENT))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(view=ui.err("This is someone else's todo list."), ephemeral=True)
            return False
        return True

    async def refresh(self, interaction: discord.Interaction, *, mode: str | None = None, page: int | None = None) -> None:
        if mode is not None:
            self.mode = mode
        if page is not None:
            self.page = max(1, page)
        self._build()
        await interaction.response.edit_message(view=self)

    def _make_toggle(self, todo_id: int):
        async def _cb(interaction: discord.Interaction) -> None:
            get_todo_store(self.bot).toggle_done(self.owner_id, todo_id)
            await self.refresh(interaction)

        return _cb

    def _make_mode(self, mode: str):
        async def _cb(interaction: discord.Interaction) -> None:
            await self.refresh(interaction, mode=mode, page=1)

        return _cb

    async def _on_add(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(TodoAddModal(self.bot, parent=self))

    async def _on_clear_done(self, interaction: discord.Interaction) -> None:
        get_todo_store(self.bot).clear_done(self.owner_id)
        await self.refresh(interaction, mode="open", page=1)

    async def _on_export(self, interaction: discord.Interaction) -> None:
        all_items = get_todo_store(self.bot).list_user(self.owner_id, mode="all")
        lines = ["# Personal Todo List\n"]
        for it in all_items:
            box = "x" if it.done else " "
            pin = " (pinned)" if it.pinned else ""
            lines.append(f"- [{box}] [{it.priority.upper()}]{pin} {it.title}")
            if it.note:
                lines.append(f"  - {it.note}")
        data = ("\n".join(lines) + "\n").encode("utf-8")
        file = discord.File(io.BytesIO(data), filename="todo.md")
        view = discord.ui.DesignerView(
            discord.ui.Container(
                discord.ui.TextDisplay(f"### {emoji.get('transcript')} Exported Todo List ({len(all_items)} items)"),
                discord.ui.File("attachment://todo.md"),
                color=ui.GREEN,
            )
        )
        await interaction.response.send_message(view=view, file=file, ephemeral=True)

    async def _on_prev(self, interaction: discord.Interaction) -> None:
        await self.refresh(interaction, page=max(1, self.page - 1))

    async def _on_next(self, interaction: discord.Interaction) -> None:
        await self.refresh(interaction, page=self.page + 1)
