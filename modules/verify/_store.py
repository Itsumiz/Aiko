import json
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, datetime
from urllib.parse import urlparse

import discord

from core import ui

DEFAULT_ACCENT_COLOR = ui.GREEN
DEFAULT_BUTTON_LABEL = "Verify Me"
DEFAULT_BUTTON_STYLE = "success"
DEFAULT_LOCKDOWN_MESSAGE = (
    "Verification is temporarily locked by server staff. Please try again later."
)
VALID_MODES: tuple[str, ...] = ("button", "rules", "code", "question")

MAX_BUTTON_LABEL = 80
MAX_URL_LENGTH = 500
MAX_EMOJI_LENGTH = 64
MAX_ACCOUNT_AGE_DAYS = 3650
MAX_JOIN_AGE_MINUTES = 43200
MAX_COOLDOWN_SECONDS = 86400
MAX_QUESTION_PROMPT = 300
MAX_QUESTION_ANSWERS = 20
MAX_ANSWER_LENGTH = 100
MAX_LOCKDOWN_MESSAGE = 400

VALID_BUTTON_STYLES: dict[str, discord.ButtonStyle] = {
    "primary": discord.ButtonStyle.primary,
    "secondary": discord.ButtonStyle.secondary,
    "success": discord.ButtonStyle.success,
    "danger": discord.ButtonStyle.danger,
}

_STYLE_ENUM_TO_NAME: dict[discord.ButtonStyle, str] = {
    style: name for name, style in VALID_BUTTON_STYLES.items()
}

_HEX_RE = re.compile(r"^(?:#|0x)?([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
_RGB_RE = re.compile(r"^rgb\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*\)$", re.I)
_ANSWER_SPLIT_RE = re.compile(r"[\r\n,]+")


def is_http_url(raw: str | None) -> bool:
    """Return True iff raw is a well-formed http:// or https:// URL with a host."""
    if not raw or not isinstance(raw, str):
        return False
    s = raw.strip()
    if not s or len(s) > MAX_URL_LENGTH or any(c.isspace() for c in s):
        return False
    parsed = urlparse(s)
    return parsed.scheme.lower() in ("http", "https") and bool(parsed.netloc)


def validate_http_url(raw: str | None) -> str:
    """Validate and normalize an optional HTTP(S) URL. Blank clears it; invalid raises ValueError."""
    if raw is None:
        return ""
    s = raw.strip()
    if not s:
        return ""
    if len(s) > MAX_URL_LENGTH:
        raise ValueError(f"URL is too long (max {MAX_URL_LENGTH} characters).")
    if any(c.isspace() for c in s):
        raise ValueError("URL cannot contain spaces or line breaks.")
    parsed = urlparse(s)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        raise ValueError("URL must start with `http://` or `https://` and include a valid domain.")
    return s


def clamp_button_label(raw: str | None) -> str:
    """Trim and clamp button label to Discord's 80-char limit, falling back to default."""
    s = (raw or "").strip()
    if not s:
        return DEFAULT_BUTTON_LABEL
    return s[:MAX_BUTTON_LABEL]


def validate_button_style(raw: str | discord.ButtonStyle | None) -> str:
    """Validate button style against interactive ButtonStyle values (primary/secondary/success/danger)."""
    if raw is None:
        return DEFAULT_BUTTON_STYLE
    if isinstance(raw, discord.ButtonStyle):
        if raw in _STYLE_ENUM_TO_NAME:
            return _STYLE_ENUM_TO_NAME[raw]
        raise ValueError(
            f"Unsupported button style `{raw.name}`. Choose one of: {', '.join(VALID_BUTTON_STYLES)}."
        )
    s = str(raw).strip().lower()
    if not s:
        return DEFAULT_BUTTON_STYLE
    if s in VALID_BUTTON_STYLES:
        return s
    raise ValueError(
        f"Invalid button style `{raw}`. Choose one of: {', '.join(VALID_BUTTON_STYLES)}."
    )


def validate_mode(raw: str | None) -> str:
    """Validate verification mode among button, rules, code, and question."""
    if raw is None:
        return "button"
    s = str(raw).strip().lower()
    if not s:
        return "button"
    if s in VALID_MODES:
        return s
    raise ValueError(f"Invalid verification mode `{raw}`. Choose one of: {', '.join(VALID_MODES)}.")


def validate_non_negative_int(
    raw: int | str | None,
    *,
    name: str,
    maximum: int,
) -> int:
    """Parse and bound a non-negative integer setting (blank/None -> 0)."""
    if raw is None:
        return 0
    if isinstance(raw, bool):
        raise ValueError(f"{name} must be a whole number between 0 and {maximum}.")
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return 0
        try:
            value = int(text)
        except ValueError as exc:
            raise ValueError(f"{name} must be a whole number between 0 and {maximum}.") from exc
    elif isinstance(raw, int):
        value = raw
    else:
        raise ValueError(f"{name} must be a whole number between 0 and {maximum}.")
    if value < 0 or value > maximum:
        raise ValueError(f"{name} must be between 0 and {maximum}.")
    return value


def normalize_question_answers(raw: str | list[str] | tuple[str, ...] | None) -> list[str]:
    """Split, trim, and deduplicate accepted answers (case-insensitive) without logging them."""
    if raw is None:
        return []
    if isinstance(raw, str):
        parts = _ANSWER_SPLIT_RE.split(raw)
    else:
        parts = [str(item) for item in raw]

    cleaned: list[str] = []
    seen: set[str] = set()
    for part in parts:
        ans = part.strip()[:MAX_ANSWER_LENGTH]
        if not ans:
            continue
        key = ans.casefold()
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(ans)
        if len(cleaned) >= MAX_QUESTION_ANSWERS:
            break
    return cleaned


def clamp_lockdown_message(raw: str | None) -> str:
    """Trim and clamp the configurable lockdown message, falling back to default if blank."""
    s = (raw or "").strip()
    if not s:
        return DEFAULT_LOCKDOWN_MESSAGE
    return s[:MAX_LOCKDOWN_MESSAGE]


def parse_accent_color(raw: int | str | None) -> int | None:
    """Parse an optional accent color (int 0..0xFFFFFF, hex string, or rgb(...)). Blank/None clears it."""
    if raw is None:
        return None
    if isinstance(raw, bool):
        raise ValueError("Accent color must be a hex color or integer between 0x000000 and 0xFFFFFF.")
    if isinstance(raw, int):
        if 0 <= raw <= 0xFFFFFF:
            return raw
        raise ValueError("Accent color must be between `0x000000` and `0xFFFFFF`.")
    text = str(raw).strip()
    if not text or text.lower() in ("clear", "reset", "default", "none"):
        return None
    m = _HEX_RE.match(text)
    if m:
        hx = m.group(1)
        if len(hx) == 3:
            hx = "".join(c * 2 for c in hx)
        return int(hx, 16)
    m = _RGB_RE.match(text)
    if m:
        r, g, b = (int(m.group(i)) for i in (1, 2, 3))
        if all(0 <= c <= 255 for c in (r, g, b)):
            return (r << 16) | (g << 8) | b
    raise ValueError(f"Invalid accent color `{raw}` (use `#5865F2`, `5865F2`, or `rgb(88, 101, 242)`).")


def _parse_answers_json(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return []
    if not isinstance(parsed, list):
        return []
    return normalize_question_answers(parsed)


@dataclass(slots=True)
class VerifyConfig:
    guild_id: int
    verified_role_id: int | None = None
    unverified_role_id: int | None = None
    log_channel_id: int | None = None
    mode: str = "button"  # button | rules | code | question
    title: str = "Server Verification"
    description: str = "Verify below to unlock full access to the server."
    verified_count: int = 0
    banner_url: str = ""
    thumbnail_url: str = ""
    accent_color: int | None = None
    button_label: str = DEFAULT_BUTTON_LABEL
    button_emoji: str = ""
    button_style: str = DEFAULT_BUTTON_STYLE
    min_account_age_days: int = 0
    min_join_age_minutes: int = 0
    verify_cooldown_seconds: int = 0
    question_prompt: str = ""
    question_answers: list[str] = field(default_factory=list)
    lockdown: bool = False
    lockdown_message: str = DEFAULT_LOCKDOWN_MESSAGE
    attempts: int = 0
    failures: int = 0
    successes: int = 0

    def resolved_accent(self) -> int:
        """Return configured accent color or the single canonical default accent."""
        return self.accent_color if self.accent_color is not None else DEFAULT_ACCENT_COLOR

    def has_question(self) -> bool:
        """Return True iff question mode has both a prompt and at least one accepted answer."""
        return bool(self.question_prompt.strip() and any(a.strip() for a in self.question_answers))

    def check_answer(self, attempt: str | None) -> bool:
        """Return True iff attempt matches any configured answer (trimmed, case-insensitive)."""
        if not attempt:
            return False
        needle = attempt.strip().casefold()
        if not needle:
            return False
        return any(ans.strip().casefold() == needle for ans in self.question_answers if ans.strip())


class VerifyStore:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.executescript(
            f"""
            CREATE TABLE IF NOT EXISTS verify_config (
                guild_id                INTEGER PRIMARY KEY,
                verified_role_id        INTEGER,
                unverified_role_id      INTEGER,
                log_channel_id          INTEGER,
                mode                    TEXT NOT NULL DEFAULT 'button',
                title                   TEXT NOT NULL DEFAULT 'Server Verification',
                description             TEXT NOT NULL DEFAULT 'Verify below to unlock full access to the server.',
                verified_count          INTEGER NOT NULL DEFAULT 0,
                banner_url              TEXT NOT NULL DEFAULT '',
                thumbnail_url           TEXT NOT NULL DEFAULT '',
                accent_color            INTEGER,
                button_label            TEXT NOT NULL DEFAULT 'Verify Me',
                button_emoji            TEXT NOT NULL DEFAULT '',
                button_style            TEXT NOT NULL DEFAULT 'success',
                min_account_age_days    INTEGER NOT NULL DEFAULT 0,
                min_join_age_minutes    INTEGER NOT NULL DEFAULT 0,
                verify_cooldown_seconds INTEGER NOT NULL DEFAULT 0,
                question_prompt         TEXT NOT NULL DEFAULT '',
                question_answers        TEXT NOT NULL DEFAULT '[]',
                lockdown                INTEGER NOT NULL DEFAULT 0,
                lockdown_message        TEXT NOT NULL DEFAULT '{DEFAULT_LOCKDOWN_MESSAGE}',
                attempts                INTEGER NOT NULL DEFAULT 0,
                failures                INTEGER NOT NULL DEFAULT 0,
                successes               INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS verify_logs (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id    INTEGER NOT NULL,
                user_id     INTEGER NOT NULL,
                verified_at INTEGER NOT NULL
            );
            """
        )

        # Auto-migrate existing databases safely
        cols = {
            r[1] for r in self.conn.execute("PRAGMA table_info(verify_config)").fetchall()
        }
        migrations = (
            ("banner_url", "TEXT NOT NULL DEFAULT ''"),
            ("thumbnail_url", "TEXT NOT NULL DEFAULT ''"),
            ("accent_color", "INTEGER"),
            ("button_label", "TEXT NOT NULL DEFAULT 'Verify Me'"),
            ("button_emoji", "TEXT NOT NULL DEFAULT ''"),
            ("button_style", "TEXT NOT NULL DEFAULT 'success'"),
            ("min_account_age_days", "INTEGER NOT NULL DEFAULT 0"),
            ("min_join_age_minutes", "INTEGER NOT NULL DEFAULT 0"),
            ("verify_cooldown_seconds", "INTEGER NOT NULL DEFAULT 0"),
            ("question_prompt", "TEXT NOT NULL DEFAULT ''"),
            ("question_answers", "TEXT NOT NULL DEFAULT '[]'"),
            ("lockdown", "INTEGER NOT NULL DEFAULT 0"),
            ("lockdown_message", f"TEXT NOT NULL DEFAULT '{DEFAULT_LOCKDOWN_MESSAGE}'"),
            ("attempts", "INTEGER NOT NULL DEFAULT 0"),
            ("failures", "INTEGER NOT NULL DEFAULT 0"),
            ("successes", "INTEGER NOT NULL DEFAULT 0"),
        )
        for col, col_def in migrations:
            if col not in cols:
                self.conn.execute(f"ALTER TABLE verify_config ADD COLUMN {col} {col_def}")

        self.conn.commit()

    def get(self, guild_id: int | None) -> VerifyConfig:
        if not guild_id:
            return VerifyConfig(0)
        row = self.conn.execute(
            "SELECT guild_id, verified_role_id, unverified_role_id, log_channel_id, "
            "mode, title, description, verified_count, "
            "banner_url, thumbnail_url, accent_color, button_label, button_emoji, button_style, "
            "min_account_age_days, min_join_age_minutes, verify_cooldown_seconds, "
            "question_prompt, question_answers, lockdown, lockdown_message, "
            "attempts, failures, successes "
            "FROM verify_config WHERE guild_id = ?",
            (guild_id,),
        ).fetchone()
        if not row:
            return VerifyConfig(guild_id)
        mode = row[4] if row[4] in VALID_MODES else "button"
        style = row[13] if row[13] in VALID_BUTTON_STYLES else DEFAULT_BUTTON_STYLE
        accent = int(row[10]) if row[10] is not None else None
        if accent is not None and not (0 <= accent <= 0xFFFFFF):
            accent = None
        return VerifyConfig(
            guild_id=int(row[0]),
            verified_role_id=row[1],
            unverified_role_id=row[2],
            log_channel_id=row[3],
            mode=mode,
            title=row[5],
            description=row[6],
            verified_count=int(row[7]),
            banner_url=row[8] or "",
            thumbnail_url=row[9] or "",
            accent_color=accent,
            button_label=clamp_button_label(row[11]),
            button_emoji=(row[12] or "")[:MAX_EMOJI_LENGTH],
            button_style=style,
            min_account_age_days=max(0, min(MAX_ACCOUNT_AGE_DAYS, int(row[14] or 0))),
            min_join_age_minutes=max(0, min(MAX_JOIN_AGE_MINUTES, int(row[15] or 0))),
            verify_cooldown_seconds=max(0, min(MAX_COOLDOWN_SECONDS, int(row[16] or 0))),
            question_prompt=(row[17] or "")[:MAX_QUESTION_PROMPT],
            question_answers=_parse_answers_json(row[18]),
            lockdown=bool(row[19]),
            lockdown_message=clamp_lockdown_message(row[20]),
            attempts=max(0, int(row[21] or 0)),
            failures=max(0, int(row[22] or 0)),
            successes=max(0, int(row[23] or 0)),
        )

    def update(self, guild_id: int, **kwargs) -> VerifyConfig:
        cfg = self.get(guild_id)
        if "mode" in kwargs:
            kwargs["mode"] = validate_mode(kwargs["mode"])
        if "banner_url" in kwargs:
            kwargs["banner_url"] = validate_http_url(kwargs["banner_url"])
        if "thumbnail_url" in kwargs:
            kwargs["thumbnail_url"] = validate_http_url(kwargs["thumbnail_url"])
        if "accent_color" in kwargs:
            kwargs["accent_color"] = parse_accent_color(kwargs["accent_color"])
        if "button_label" in kwargs:
            kwargs["button_label"] = clamp_button_label(kwargs["button_label"])
        if "button_emoji" in kwargs:
            kwargs["button_emoji"] = (kwargs["button_emoji"] or "").strip()[:MAX_EMOJI_LENGTH]
        if "button_style" in kwargs:
            kwargs["button_style"] = validate_button_style(kwargs["button_style"])
        if "min_account_age_days" in kwargs:
            kwargs["min_account_age_days"] = validate_non_negative_int(
                kwargs["min_account_age_days"],
                name="Minimum account age (days)",
                maximum=MAX_ACCOUNT_AGE_DAYS,
            )
        if "min_join_age_minutes" in kwargs:
            kwargs["min_join_age_minutes"] = validate_non_negative_int(
                kwargs["min_join_age_minutes"],
                name="Minimum join age (minutes)",
                maximum=MAX_JOIN_AGE_MINUTES,
            )
        if "verify_cooldown_seconds" in kwargs:
            kwargs["verify_cooldown_seconds"] = validate_non_negative_int(
                kwargs["verify_cooldown_seconds"],
                name="Cooldown (seconds)",
                maximum=MAX_COOLDOWN_SECONDS,
            )
        if "question_prompt" in kwargs:
            kwargs["question_prompt"] = (kwargs["question_prompt"] or "").strip()[:MAX_QUESTION_PROMPT]
        if "question_answers" in kwargs:
            kwargs["question_answers"] = normalize_question_answers(kwargs["question_answers"])
        if "lockdown" in kwargs:
            kwargs["lockdown"] = bool(kwargs["lockdown"])
        if "lockdown_message" in kwargs:
            kwargs["lockdown_message"] = clamp_lockdown_message(kwargs["lockdown_message"])

        for k, v in kwargs.items():
            if hasattr(cfg, k):
                setattr(cfg, k, v)

        cfg.mode = validate_mode(cfg.mode)
        cfg.title = (cfg.title or "Server Verification").strip()[:100]
        cfg.description = (cfg.description or "").strip()[:1200]
        cfg.button_label = clamp_button_label(cfg.button_label)
        cfg.button_emoji = (cfg.button_emoji or "").strip()[:MAX_EMOJI_LENGTH]
        cfg.button_style = validate_button_style(cfg.button_style)
        cfg.question_prompt = (cfg.question_prompt or "").strip()[:MAX_QUESTION_PROMPT]
        cfg.question_answers = normalize_question_answers(cfg.question_answers)
        cfg.lockdown_message = clamp_lockdown_message(cfg.lockdown_message)
        cfg.attempts = max(0, int(cfg.attempts))
        cfg.failures = max(0, int(cfg.failures))
        cfg.successes = max(0, int(cfg.successes))

        self.conn.execute(
            """
            INSERT INTO verify_config
            (guild_id, verified_role_id, unverified_role_id, log_channel_id,
             mode, title, description, verified_count,
             banner_url, thumbnail_url, accent_color, button_label, button_emoji, button_style,
             min_account_age_days, min_join_age_minutes, verify_cooldown_seconds,
             question_prompt, question_answers, lockdown, lockdown_message,
             attempts, failures, successes)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET
                verified_role_id = excluded.verified_role_id,
                unverified_role_id = excluded.unverified_role_id,
                log_channel_id = excluded.log_channel_id,
                mode = excluded.mode,
                title = excluded.title,
                description = excluded.description,
                verified_count = excluded.verified_count,
                banner_url = excluded.banner_url,
                thumbnail_url = excluded.thumbnail_url,
                accent_color = excluded.accent_color,
                button_label = excluded.button_label,
                button_emoji = excluded.button_emoji,
                button_style = excluded.button_style,
                min_account_age_days = excluded.min_account_age_days,
                min_join_age_minutes = excluded.min_join_age_minutes,
                verify_cooldown_seconds = excluded.verify_cooldown_seconds,
                question_prompt = excluded.question_prompt,
                question_answers = excluded.question_answers,
                lockdown = excluded.lockdown,
                lockdown_message = excluded.lockdown_message,
                attempts = excluded.attempts,
                failures = excluded.failures,
                successes = excluded.successes
            """,
            (
                guild_id,
                cfg.verified_role_id,
                cfg.unverified_role_id,
                cfg.log_channel_id,
                cfg.mode,
                cfg.title,
                cfg.description,
                cfg.verified_count,
                cfg.banner_url,
                cfg.thumbnail_url,
                cfg.accent_color,
                cfg.button_label,
                cfg.button_emoji,
                cfg.button_style,
                cfg.min_account_age_days,
                cfg.min_join_age_minutes,
                cfg.verify_cooldown_seconds,
                cfg.question_prompt,
                json.dumps(cfg.question_answers),
                int(cfg.lockdown),
                cfg.lockdown_message,
                cfg.attempts,
                cfg.failures,
                cfg.successes,
            ),
        )
        self.conn.commit()
        return cfg

    def record_verified(self, guild_id: int, user_id: int) -> int:
        now = int(datetime.now(UTC).timestamp())
        cfg = self.get(guild_id)
        new_count = cfg.verified_count + 1
        self.update(
            guild_id,
            verified_count=new_count,
            attempts=cfg.attempts + 1,
            successes=cfg.successes + 1,
        )
        self.conn.execute(
            "INSERT INTO verify_logs (guild_id, user_id, verified_at) VALUES (?, ?, ?)",
            (guild_id, user_id, now),
        )
        self.conn.commit()
        return new_count

    def record_failure(self, guild_id: int) -> VerifyConfig:
        cfg = self.get(guild_id)
        return self.update(
            guild_id,
            attempts=cfg.attempts + 1,
            failures=cfg.failures + 1,
        )


def get_verify_store(bot) -> VerifyStore:
    if not hasattr(bot, "_verify_store"):
        bot._verify_store = VerifyStore(bot.db.conn)
    return bot._verify_store
