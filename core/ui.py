import asyncio

import discord

from core import emoji

ACCENT = 0x5865F2
GREEN = 0x57F287
YELLOW = 0xFEE75C
RED = 0xED4245

USER_INSTALL: dict = {
    "integration_types": {
        discord.IntegrationType.guild_install,
        discord.IntegrationType.user_install,
    },
    "contexts": {
        discord.InteractionContextType.guild,
        discord.InteractionContextType.bot_dm,
        discord.InteractionContextType.private_channel,
    },
}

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

    async def require_perm(self, interaction: discord.Interaction, perm: str) -> bool:
        """Check a guild permission on the interacting member, sending an ephemeral error if missing."""
        if (
            interaction.guild_id
            and isinstance(interaction.user, discord.Member)
            and getattr(interaction.user.guild_permissions, perm, False)
        ):
            return True
        await interaction.response.send_message(
            view=err(f"Missing permissions: `{perm}`."),
            ephemeral=True,
        )
        return False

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
    """Register view handlers, restore tracked live messages concurrently, and refresh their UI."""
    register_views(bot)

    rows = bot.db.get_live_views()
    if not rows:
        return 0

    sem = asyncio.Semaphore(5)

    async def _restore_one(
        message_id: int,
        channel_id: int,
        view_key: str,
        saved_state: dict,
    ) -> int:
        cls = _REGISTRY.get(view_key)
        if cls is None:
            bot.db.untrack_view(message_id)
            return 0
        channel = bot.get_channel(channel_id)
        if channel is None:
            try:
                channel = await bot.fetch_channel(channel_id)
            except discord.NotFound:
                bot.db.untrack_view(message_id)
                return 0
            except discord.HTTPException:
                return 0
        if not isinstance(
            channel, (discord.TextChannel, discord.VoiceChannel, discord.Thread)
        ):
            bot.db.untrack_view(message_id)
            return 0

        async with sem:
            try:
                msg = await channel.fetch_message(message_id)
            except discord.NotFound:
                bot.db.untrack_view(message_id)
                return 0
            except discord.HTTPException:
                return 0

            state = {**saved_state, "channel_id": channel_id, "guild_id": channel.guild.id}
            view = cls(bot, **state)
            if not view.is_persistent():
                return 0

            try:
                await msg.edit(view=view)
            except discord.HTTPException:
                pass

            bot.add_view(view, message_id=message_id)
            return 1

    results = await asyncio.gather(*(_restore_one(*row) for row in rows))
    return sum(results)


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
    return notice(f"{emoji.get('ok')} {text}", color=GREEN)


def warn(text: str) -> discord.ui.DesignerView:
    return notice(f"{emoji.get('warn')} {text}", color=YELLOW)


def err(text: str) -> discord.ui.DesignerView:
    return notice(f"{emoji.get('err')} {text}", color=RED)
