import asyncio

import discord

ACCENT = 0x5865F2
GREEN = 0x57F287
YELLOW = 0xFEE75C
RED = 0xED4245

_REGISTRY: dict[str, type["PersistentView"]] = {}


class PersistentView(discord.ui.DesignerView):
    """Components V2 view that never expires and auto-registers across restarts."""

    auto_register: bool = True

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        if cls.auto_register:
            _REGISTRY[cls.view_key()] = cls

    @classmethod
    def view_key(cls) -> str:
        return f"{cls.__module__}.{cls.__qualname__}"

    def __init__(self, bot, **state):
        super().__init__(timeout=None)
        self.bot = bot
        self.state = state
        self.build()

    def build(self) -> None:
        """Populate this view with Components V2 items."""

    def track(self, message: discord.Message | None) -> None:
        """Persist this view's message ID and state so it auto-renews on startup."""
        if not (message and message.channel):
            return
        safe_state = {
            k: v
            for k, v in self.state.items()
            if isinstance(v, (str, int, float, bool)) or v is None
        }
        self.bot.db.track_view(message.id, message.channel.id, self.view_key(), safe_state)

    async def renew(self, interaction: discord.Interaction, **state) -> None:
        """Rebuild this view fresh and update the message in place."""
        merged = {**self.state, **state}
        fresh = type(self)(self.bot, **merged)
        if interaction.response.is_done():
            await interaction.edit_original_response(view=fresh)
        else:
            await interaction.response.edit_message(view=fresh)


def register_views(bot) -> int:
    """Attach all registered PersistentView handlers to the bot."""
    count = 0
    for cls in list(_REGISTRY.values()):
        view = cls(bot)
        if view.is_persistent():
            bot.add_view(view)
            count += 1
    return count


async def restore_views(bot) -> int:
    """Register view handlers, restore tracked live messages, and refresh their UI."""
    register_views(bot)

    restored = 0
    for message_id, channel_id, view_key, saved_state in bot.db.get_live_views():
        cls = _REGISTRY.get(view_key)
        channel = bot.get_channel(channel_id)
        if cls is None or not isinstance(channel, discord.TextChannel):
            bot.db.untrack_view(message_id)
            continue

        try:
            msg = await channel.fetch_message(message_id)
        except discord.NotFound:
            bot.db.untrack_view(message_id)
            continue
        except discord.HTTPException:
            continue

        state = {**saved_state, "channel_id": channel_id, "guild_id": channel.guild.id}
        view = cls(bot, **state)
        if not view.is_persistent():
            continue

        try:
            await msg.edit(view=view)
        except discord.HTTPException:
            pass

        bot.add_view(view, message_id=message_id)
        restored += 1

    return restored


def register_views_if_running(bot) -> int:
    """Register persistent views immediately if an asyncio loop is active."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return 0
    return register_views(bot)


def unregister_module_views(module_name: str) -> None:
    """Drop view classes from a module before reloading or unloading it."""
    prefix = f"{module_name}."
    for key in [k for k in _REGISTRY if k.startswith(prefix)]:
        _REGISTRY.pop(key, None)


def registered_view_count() -> int:
    return len(_REGISTRY)


def card(
    title: str,
    *sections: str,
    color: int = ACCENT,
    footer: str | None = None,
    actions: list[discord.ui.ViewItem] | None = None,
) -> discord.ui.DesignerView:
    """Build a compact Components V2 card."""
    body = "\n".join(b for b in sections if b)
    text = f"### {title}\n{body}" if body else f"### {title}"
    if footer:
        text += f"\n-# {footer}"

    items: list[discord.ui.ViewItem] = [discord.ui.TextDisplay(text)]
    if actions:
        items.append(discord.ui.ActionRow(*actions))

    return discord.ui.DesignerView(discord.ui.Container(*items, color=color))


def notice(text: str, *, color: int = ACCENT) -> discord.ui.DesignerView:
    """Build a compact single-line Components V2 notice."""
    return discord.ui.DesignerView(
        discord.ui.Container(discord.ui.TextDisplay(text), color=color)
    )


def ok(text: str) -> discord.ui.DesignerView:
    return notice(f"✓ {text}", color=GREEN)


def warn(text: str) -> discord.ui.DesignerView:
    return notice(f"○ {text}", color=YELLOW)


def err(text: str) -> discord.ui.DesignerView:
    return notice(f"✗ {text}", color=RED)
