import discord
from discord.ext import bridge, commands

from core import ui
from modules.todo._store import get_todo_store
from modules.todo._views import TodoBoardView


class Todo(commands.Cog):
    category = "Todo"

    def __init__(self, bot):
        self.bot = bot
        get_todo_store(bot)

    @bridge.bridge_command(
        name="todo",
        aliases=["tasks", "checklist"],
        description="Open your personal CV2 todo checklist (works in DMs and any server).",
        **ui.USER_INSTALL,
    )
    @bridge.bridge_option(
        "quick_add",
        str,
        description="Optional task to add immediately",
        required=False,
        default=None,
    )
    async def todo(self, ctx: bridge.BridgeContext, *, quick_add: str | None = None):
        if quick_add and quick_add.strip():
            get_todo_store(self.bot).add(ctx.author.id, quick_add.strip())
        await ctx.respond(
            view=TodoBoardView(self.bot, owner_id=ctx.author.id, mode="open", page=1),
            ephemeral=True,
        )

    @discord.message_command(name="Add to Todo", **ui.USER_INSTALL)
    async def ctx_add_todo(self, ctx: discord.ApplicationContext, message: discord.Message):
        snippet = (message.content or "").strip().splitlines()[0] if message.content else ""
        title = snippet[:120] if snippet else f"Message from {message.author.display_name}"
        note = f"From {message.author.display_name} · {message.jump_url}"
        item = get_todo_store(self.bot).add(ctx.author.id, title, note=note)
        await ctx.respond(
            view=ui.ok(f"Added **#{item.todo_id}** (`{item.title[:70]}`) to your `/todo` list."),
            ephemeral=True,
        )


def setup(bot):
    bot.add_cog(Todo(bot))
