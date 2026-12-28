import discord

# Clean ASCII / minimal symbol fallbacks when a custom bot emoji isn't available
FALLBACKS: dict[str, str] = {
    "ok": "✓",
    "warn": "○",
    "err": "✗",
    "info": "•",
    "dot": "·",
    "star": "✦",
    "loading": "...",
    "ban": "[BAN]",
    "kick": "[KICK]",
    "timeout": "[MUTE]",
    "lock": "[LOCK]",
    "unlock": "[UNLOCK]",
    "ticket": "[TICKET]",
    "tag": "[TAG]",
    "role": "[ROLE]",
    "log": "[LOG]",
    "mod": "[MOD]",
    "prev": "◀",
    "next": "▶",
    "close": "✕",
}

_ALIASES: dict[str, tuple[str, ...]] = {
    "ok": ("ok", "check", "yes", "success", "tick"),
    "warn": ("warn", "warning", "alert", "caution"),
    "err": ("err", "error", "cross", "no", "fail", "x"),
}

_app_cache: dict[str, discord.AppEmoji] = {}
_guild_cache: dict[str, discord.Emoji] = {}


def _keys_for(name: str) -> list[str]:
    low = name.strip().lower()
    keys = [low]
    if low.startswith("aiko_"):
        keys.append(low.removeprefix("aiko_"))
    return keys


async def sync(bot) -> int:
    """Fetch application emojis and index available guild emojis into memory."""
    _app_cache.clear()
    _guild_cache.clear()

    try:
        app_emojis = await bot.fetch_emojis()
    except discord.HTTPException:
        app_emojis = list(getattr(bot, "app_emojis", ()))

    for em in app_emojis:
        for key in _keys_for(em.name):
            _app_cache.setdefault(key, em)

    for em in getattr(bot, "guild_emojis", ()):
        if getattr(em, "available", True):
            for key in _keys_for(em.name):
                _guild_cache.setdefault(key, em)

    return len({e.id for e in _app_cache.values()})


def _lookup_candidates(name: str) -> tuple[str, ...]:
    low = name.strip().lower()
    extra = _ALIASES.get(low, ())
    seen: list[str] = []
    for cand in (low, f"aiko_{low}", *extra, *(f"aiko_{a}" for a in extra)):
        if cand not in seen:
            seen.append(cand)
    return tuple(seen)


def obj(
    name: str,
    *,
    guild: discord.Guild | None = None,
    channel: discord.abc.GuildChannel | None = None,
) -> discord.AppEmoji | discord.Emoji | None:
    """Return the custom Emoji object if available & usable, else None."""
    candidates = _lookup_candidates(name)

    # 1. Application emojis work everywhere (all servers & DMs, no external emoji perm needed)
    for key in candidates:
        if key in _app_cache:
            return _app_cache[key]

    # 2. Same-guild custom emojis (always usable in that guild)
    if guild is not None:
        by_name = {e.name.lower(): e for e in guild.emojis if e.available}
        for key in candidates:
            if key in by_name:
                return by_name[key]

    # 3. Other guilds' emojis (only if bot can use external emojis in the target channel)
    can_external = True
    if channel is not None and guild is not None and guild.me is not None:
        can_external = channel.permissions_for(guild.me).use_external_emojis

    if can_external:
        for key in candidates:
            em = _guild_cache.get(key)
            if em is not None and getattr(em, "available", True):
                return em

    return None


def get(
    name: str,
    fallback: str | None = None,
    *,
    guild: discord.Guild | None = None,
    channel: discord.abc.GuildChannel | None = None,
) -> str:
    """Return '<:name:id>' if the custom emoji is available, otherwise an ASCII/text fallback."""
    found = obj(name, guild=guild, channel=channel)
    if found is not None:
        return str(found)
    if fallback is not None:
        return fallback
    return FALLBACKS.get(name.strip().lower(), f"[{name}]")


def has(name: str, *, guild: discord.Guild | None = None) -> bool:
    return obj(name, guild=guild) is not None


def list_loaded() -> tuple[list[discord.AppEmoji], list[discord.Emoji]]:
    """Return unique loaded (app_emojis, guild_emojis) sorted by name."""
    apps = sorted({e.id: e for e in _app_cache.values()}.values(), key=lambda e: e.name)
    guilds = sorted({e.id: e for e in _guild_cache.values()}.values(), key=lambda e: e.name)
    return apps, guilds
