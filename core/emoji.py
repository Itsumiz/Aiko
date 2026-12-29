import discord

# Clean ASCII / minimal symbol fallbacks when a custom bot emoji isn't available
FALLBACKS: dict[str, str] = {
    "ok": "✓",
    "warn": "!",
    "err": "✗",
    "on": "[+]",
    "off": "[-]",
    "info": "•",
    "dot": "·",
    "star": "*",
    "sparkles": "*",
    "overview": "*",
    "loading": "...",
    "ping": "[PING]",
    "dev": "[DEV]",
    "help": "[HELP]",
    "logs": "[LOGS]",
    "mod": "[MOD]",
    "prefix": "[PREFIX]",
    "roles": "[ROLES]",
    "tags": "[TAGS]",
    "tickets": "[TICKET]",
    "utility": "[UTIL]",
    "ban": "[BAN]",
    "unban": "[UNBAN]",
    "kick": "[KICK]",
    "timeout": "[MUTE]",
    "untimeout": "[UNMUTE]",
    "purge": "[PURGE]",
    "slowmode": "[SLOW]",
    "lock": "[LOCK]",
    "unlock": "[UNLOCK]",
    "ticket": "[TICKET]",
    "tag": "[TAG]",
    "role": "[ROLE]",
    "log": "[LOG]",
    "proof": "[PROOF]",
    "snipe": "[SNIPE]",
    "user": "[USER]",
    "server": "[SERVER]",
    "settings": "[SETUP]",
    "message": "[MSG]",
    "edit": "[EDIT]",
    "join": "[+]",
    "leave": "[-]",
    "voice": "[VOICE]",
    "channel": "#",
    "quote": "\"",
    "banner": "[BANNER]",
    "clock": "[TIME]",
    "snowflake": "[ID]",
    "color": "[COLOR]",
    "dice": "[ROLL]",
    "bookmark": "[SAVE]",
    "media": "[MEDIA]",
    "code": "[RAW]",
    "welcome": "[WELCOME]",
    "suggestions": "[IDEA]",
    "giveaways": "[GIVEAWAY]",
    "starboard": "[STAR]",
    "automod": "[AUTOMOD]",
    "reminders": "[REMIND]",
    "tempvc": "[VC]",
    "sticky": "[PIN]",
    "afk": "[AFK]",
    "announce": "[ANNOUNCE]",
    "applications": "[APPLY]",
    "audit": "[AUDIT]",
    "boosts": "[BOOST]",
    "events": "[EVENT]",
    "modplus": "[MOD+]",
    "raffles": "[RAFFLE]",
    "schedules": "[SCHEDULE]",
    "servercfg": "[CONFIG]",
    "shield": "[SHIELD]",
    "todo": "[TODO]",
    "verify": "[VERIFY]",
    "rolemenu": "[ROLES]",
    "embed": "[EMBED]",
    "undo": "[UNDO]",
    "up": "▲",
    "down": "▼",
    "copy": "[COPY]",
    "export": "[EXPORT]",
    "import": "[IMPORT]",
    "upvote": "+",
    "downvote": "-",
    "trophy": "[WIN]",
    "bell": "[BELL]",
    "pin": "[PIN]",
    "branch_mid": "|-",
    "branch_end": "`-",
    "branch_line": "|",
    "prev": "◀",
    "next": "▶",
    "close": "✕",
}

_ALIASES: dict[str, tuple[str, ...]] = {
    "ok": ("check", "circlecheck", "ok", "yes", "success"),
    "warn": ("warning", "warn", "alert"),
    "err": ("cross", "circlex", "x_", "err", "error", "fail"),
    "on": ("circlecheck", "check"),
    "off": ("circlex", "x_"),
    "overview": ("sparkles", "star", "layoutgrid"),
    "dev": ("terminal", "code"),
    "help": ("bookopen", "info"),
    "info": ("activity", "info"),
    "ping": ("zap", "activity"),
    "logs": ("scrolltext", "filetext"),
    "mod": ("shield", "gavel", "hammer"),
    "prefix": ("hash", "slash"),
    "roles": ("keyround", "users"),
    "tags": ("bookmark", "pin"),
    "tickets": ("ticket", "inbox"),
    "ticket": ("ticket", "inbox"),
    "utility": ("wrench", "settings"),
    "ban": ("ban", "gavel", "hammer"),
    "unban": ("dooropen", "circlecheck"),
    "kick": ("logout", "dooropen"),
    "timeout": ("hourglass", "timer", "clock"),
    "untimeout": ("volume2", "circlecheck"),
    "purge": ("archive", "x_"),
    "slowmode": ("timer", "clock"),
    "lock": ("lock",),
    "unlock": ("dooropen", "keyround"),
    "proof": ("image", "filetext"),
    "snipe": ("eyes", "eye"),
    "user": ("user", "users"),
    "server": ("server", "crown"),
    "settings": ("settings", "wrench"),
    "refresh": ("refreshcw",),
    "add": ("plus",),
    "edit": ("pencil", "squarepen"),
    "send": ("send", "forward"),
    "open": ("inbox", "ticket"),
    "reopen": ("dooropen", "refreshcw"),
    "transcript": ("filetext", "download"),
    "delete": ("archive", "x_"),
    "close": ("x_", "circlex"),
    "sync": ("upload", "refreshcw"),
    "message": ("messagesquare",),
    "join": ("dooropen",),
    "leave": ("logout",),
    "voice": ("volume2", "mic"),
    "channel": ("hash",),
    "loading": ("loading", "loadercircle"),
    "quote": ("quote", "messagesquare"),
    "banner": ("image", "sparkles"),
    "clock": ("clock", "timer", "hourglass"),
    "snowflake": ("hash", "code", "info"),
    "color": ("palette", "sparkles"),
    "dice": ("dices", "dice", "sparkles"),
    "bookmark": ("bookmark", "pin"),
    "media": ("image", "download"),
    "code": ("code", "terminal", "filetext"),
    "welcome": ("dooropen", "sparkles", "users"),
    "suggestions": ("lightbulb", "messagesquare", "sparkles"),
    "giveaways": ("gift", "trophy", "crown", "sparkles"),
    "starboard": ("star", "sparkles"),
    "automod": ("shield", "shieldalert", "lock"),
    "reminders": ("bell", "clock", "alarmclock"),
    "tempvc": ("volume2", "mic", "headphones"),
    "sticky": ("pin", "bookmark"),
    "upvote": ("thumbsup", "arrowup", "plus"),
    "downvote": ("thumbsdown", "arrowdown"),
    "trophy": ("trophy", "crown", "award", "star"),
    "bell": ("bell", "clock"),
    "pin": ("pin", "bookmark"),
    "afk": ("clock", "hourglass"),
    "announce": ("send", "messagesquare", "bell"),
    "applications": ("filetext", "inbox"),
    "audit": ("scrolltext", "search", "eye"),
    "boosts": ("sparkles", "partypopper", "heart"),
    "events": ("calendar", "partypopper"),
    "modplus": ("scale", "gavel", "hammer"),
    "raffles": ("trophy", "gift"),
    "schedules": ("clock", "calendar"),
    "servercfg": ("settings", "server"),
    "shield": ("shield", "shieldalert", "lock"),
    "todo": ("list", "circlecheck"),
    "verify": ("circlecheck", "shield", "keyround"),
    "rolemenu": ("layoutgrid", "keyround", "users"),
    "embed": ("squarepen", "layoutgrid", "filetext", "sparkles"),
    "undo": ("undo2", "refreshcw"),
    "up": ("arrowup",),
    "down": ("arrowdown",),
    "copy": ("copy", "filetext"),
    "export": ("download", "filetext"),
    "import": ("upload", "filetext"),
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
    for cand in (*extra, low, f"aiko_{low}", *(f"aiko_{a}" for a in extra)):
        if cand not in seen:
            seen.append(cand)
    return tuple(seen)


def obj(
    name: str,
    *,
    guild: discord.Guild | None = None,
    channel: discord.abc.GuildChannel | None = None,
) -> discord.AppEmoji | discord.Emoji | None:
    """Return the custom Emoji object if available & usable, else None (safe for Button/SelectOption)."""
    candidates = _lookup_candidates(name)

    for key in candidates:
        if key in _app_cache:
            return _app_cache[key]

    if guild is not None:
        by_name = {e.name.lower(): e for e in guild.emojis if e.available}
        for key in candidates:
            if key in by_name:
                return by_name[key]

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
    """Return '<:name:id>' / '<a:name:id>' if available, otherwise an ASCII/text fallback."""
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
