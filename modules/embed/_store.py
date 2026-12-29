import copy
import json
import re
import sqlite3
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from urllib.parse import urlparse

SCHEMA_NAME = "aiko-embed-v1"
SCHEMA_VERSION = 1

VALID_RENDER_MODES: tuple[str, ...] = ("classic", "cv2")

# Discord API limits
MAX_CONTENT = 2000
MAX_TITLE = 256
MAX_DESCRIPTION = 4096
MAX_FIELDS = 25
MAX_FIELD_NAME = 256
MAX_FIELD_VALUE = 1024
MAX_FOOTER = 2048
MAX_AUTHOR = 256
MAX_TOTAL_EMBED_CHARS = 6000
MAX_URL_LENGTH = 2048
MAX_NAME_LENGTH = 48
MAX_IMPORT_BYTES = 131_072  # 128 KB

# Bounded in-memory studio session limits
MAX_STUDIO_SESSIONS = 256
MAX_UNDO_DEPTH = 25
SESSION_TTL_SECONDS = 3600

# Supported template variables (unknown variables remain literal)
VARIABLE_DOCS: tuple[tuple[str, str], ...] = (
    ("{user}", "Mentions the member (e.g. @Kaity)"),
    ("{username}", "Member's display name"),
    ("{server}", "Server name"),
    ("{membercount}", "Current server member count"),
    ("{channel}", "Mentions the destination channel"),
    ("{date}", "Current UTC date (e.g. Dec 30, 2026)"),
)

_VAR_RE = re.compile(r"\{([a-zA-Z0-9_]+)\}")
_HEX_RE = re.compile(r"^(?:#|0x)?([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
_RGB_RE = re.compile(r"^rgb\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*\)$", re.IGNORECASE)
_MSG_LINK_RE = re.compile(
    r"^https?://(?:(?:ptb|canary)\.)?discord(?:app)?\.com/channels/(\d+)/(\d+)/(\d+)/?$",
    re.IGNORECASE,
)


def is_http_url(raw: str | None, *, max_length: int = MAX_URL_LENGTH) -> bool:
    """Return True iff raw is a valid http:// or https:// URL with a network host."""
    if not raw or not isinstance(raw, str):
        return False
    s = raw.strip()
    if not s or len(s) > max_length or any(c.isspace() for c in s):
        return False
    parsed = urlparse(s)
    return parsed.scheme.lower() in ("http", "https") and bool(parsed.netloc)


def validate_http_url(
    raw: str | None,
    *,
    field_name: str = "URL",
    max_length: int = MAX_URL_LENGTH,
) -> str:
    """Validate and normalize an optional HTTP(S) URL. Blank clears it; invalid raises ValueError."""
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise ValueError(f"{field_name} must be a string.")
    s = raw.strip()
    if not s:
        return ""
    if len(s) > max_length:
        raise ValueError(f"{field_name} is too long (max {max_length} characters).")
    if any(c.isspace() for c in s):
        raise ValueError(f"{field_name} cannot contain spaces or line breaks.")
    parsed = urlparse(s)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"{field_name} must start with `http://` or `https://` and include a valid domain.")
    return s


def parse_color_value(raw, *, default: int = 0x5865F2) -> int:
    """Parse an integer (0..0xFFFFFF), hex string (#5865F2 / #F0A), or rgb(r,g,b) into an int."""
    if raw is None or raw == "":
        return default
    if isinstance(raw, bool):
        raise ValueError("Color must be a hex code like `#5865F2` or an integer between 0 and 16777215.")
    if isinstance(raw, int):
        if 0 <= raw <= 0xFFFFFF:
            return raw
        raise ValueError("Color integer must be between `0` and `16777215` (`#FFFFFF`).")
    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            return default
        m = _HEX_RE.match(s)
        if m:
            hx = m.group(1)
            if len(hx) == 3:
                hx = "".join(c * 2 for c in hx)
            return int(hx, 16)
        m_rgb = _RGB_RE.match(s)
        if m_rgb:
            r, g, b = (int(m_rgb.group(1)), int(m_rgb.group(2)), int(m_rgb.group(3)))
            if max(r, g, b) <= 255:
                return (r << 16) | (g << 8) | b
            raise ValueError("RGB color channels must each be between 0 and 255.")
        if s.isdigit():
            val = int(s)
            if 0 <= val <= 0xFFFFFF:
                return val
    raise ValueError(f"Invalid color `{raw}` — try `#5865F2` or `rgb(88, 101, 242)`.")


def validate_embed_name(raw: str) -> tuple[str, str]:
    """Validate a saved embed name, returning (normalized_key, display_name)."""
    if not isinstance(raw, str):
        raise ValueError("Embed name must be text.")
    display = " ".join(raw.strip().split())
    if not display:
        raise ValueError("Embed name cannot be empty.")
    if len(display) > MAX_NAME_LENGTH:
        raise ValueError(f"Embed name must be {MAX_NAME_LENGTH} characters or fewer.")
    return display.casefold(), display


def parse_message_link(raw: str) -> tuple[int, int, int] | None:
    """Parse a Discord message link into (guild_id, channel_id, message_id), or None."""
    if not isinstance(raw, str):
        return None
    m = _MSG_LINK_RE.match(raw.strip())
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


@dataclass(slots=True)
class EmbedField:
    name: str
    value: str
    inline: bool = False

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "value": self.value,
            "inline": bool(self.inline),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "EmbedField":
        return cls(
            name=str(data.get("name", "") or ""),
            value=str(data.get("value", "") or ""),
            inline=bool(data.get("inline", False)),
        )


@dataclass(slots=True)
class EmbedDraft:
    content: str = ""
    title: str = "Untitled Panel"
    description: str = "Use the buttons below to edit text, add fields, pick a color, or load a starter template."
    color: int = 0x5865F2
    author_name: str = ""
    author_icon_url: str = ""
    footer_text: str = ""
    footer_icon_url: str = ""
    thumbnail_url: str = ""
    image_url: str = ""
    timestamp: bool = False
    fields: list[EmbedField] = field(default_factory=list)
    render_mode: str = "classic"  # "classic" | "cv2"
    # Reserved for next round's interaction builder (buttons/actions attached to saved embeds)
    components: list[dict] = field(default_factory=list)

    def clone(self) -> "EmbedDraft":
        return EmbedDraft(
            content=self.content,
            title=self.title,
            description=self.description,
            color=self.color,
            author_name=self.author_name,
            author_icon_url=self.author_icon_url,
            footer_text=self.footer_text,
            footer_icon_url=self.footer_icon_url,
            thumbnail_url=self.thumbnail_url,
            image_url=self.image_url,
            timestamp=self.timestamp,
            fields=[EmbedField(f.name, f.value, f.inline) for f in self.fields],
            render_mode=self.render_mode,
            components=copy.deepcopy(self.components),
        )

    def has_embed_body(self) -> bool:
        return bool(
            self.title.strip()
            or self.description.strip()
            or self.author_name.strip()
            or self.footer_text.strip()
            or self.thumbnail_url.strip()
            or self.image_url.strip()
            or self.fields
            or self.timestamp
        )

    def embed_char_total(self) -> int:
        total = (
            len(self.title)
            + len(self.description)
            + len(self.author_name)
            + len(self.footer_text)
        )
        for f in self.fields:
            total += len(f.name) + len(f.value)
        return total

    def to_payload_dict(self) -> dict:
        return {
            "content": self.content,
            "title": self.title,
            "description": self.description,
            "color": int(self.color) & 0xFFFFFF,
            "author_name": self.author_name,
            "author_icon_url": self.author_icon_url,
            "footer_text": self.footer_text,
            "footer_icon_url": self.footer_icon_url,
            "thumbnail_url": self.thumbnail_url,
            "image_url": self.image_url,
            "timestamp": bool(self.timestamp),
            "fields": [f.to_dict() for f in self.fields],
            "render_mode": self.render_mode if self.render_mode in VALID_RENDER_MODES else "classic",
            "components": copy.deepcopy(self.components),
        }

    @classmethod
    def from_payload_dict(cls, data: dict) -> "EmbedDraft":
        raw_fields = data.get("fields") or []
        fields = [
            EmbedField.from_dict(f)
            for f in raw_fields
            if isinstance(f, dict)
        ][:MAX_FIELDS]
        render_mode = str(data.get("render_mode", "classic") or "classic").lower()
        if render_mode not in VALID_RENDER_MODES:
            render_mode = "classic"
        raw_components = data.get("components")
        components = [c for c in raw_components if isinstance(c, dict)] if isinstance(raw_components, list) else []
        try:
            color = parse_color_value(data.get("color", 0x5865F2))
        except ValueError:
            color = 0x5865F2
        return cls(
            content=str(data.get("content", "") or ""),
            title=str(data.get("title", "") or ""),
            description=str(data.get("description", "") or ""),
            color=color,
            author_name=str(data.get("author_name", "") or ""),
            author_icon_url=str(data.get("author_icon_url", "") or ""),
            footer_text=str(data.get("footer_text", "") or ""),
            footer_icon_url=str(data.get("footer_icon_url", "") or ""),
            thumbnail_url=str(data.get("thumbnail_url", "") or ""),
            image_url=str(data.get("image_url", "") or ""),
            timestamp=bool(data.get("timestamp", False)),
            fields=fields,
            render_mode=render_mode,
            components=components,
        )


def validate_components_reserved(raw) -> list[dict]:
    """Validate the reserved `components` list (for next round's interaction builder)."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError("`components` must be a JSON array.")
    if len(raw) > 25:
        raise ValueError("`components` can contain at most 25 entries.")
    out: list[dict] = []
    for idx, item in enumerate(raw, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"`components[{idx - 1}]` must be a JSON object.")
        out.append(copy.deepcopy(item))
    return out


def validate_embed_draft(draft: EmbedDraft) -> list[str]:
    """Return a list of validation error messages (empty list == valid)."""
    errors: list[str] = []

    if draft.render_mode not in VALID_RENDER_MODES:
        errors.append(f"Render mode must be one of: {', '.join(VALID_RENDER_MODES)}.")

    if isinstance(draft.color, bool) or not isinstance(draft.color, int) or not (0 <= draft.color <= 0xFFFFFF):
        errors.append("Color must be an integer between 0 and 16777215 (`#FFFFFF`).")

    if len(draft.content) > MAX_CONTENT:
        errors.append(f"Plain content exceeds {MAX_CONTENT} characters ({len(draft.content)}).")
    if len(draft.title) > MAX_TITLE:
        errors.append(f"Title exceeds {MAX_TITLE} characters ({len(draft.title)}).")
    if len(draft.description) > MAX_DESCRIPTION:
        errors.append(f"Description exceeds {MAX_DESCRIPTION} characters ({len(draft.description)}).")
    if len(draft.author_name) > MAX_AUTHOR:
        errors.append(f"Author name exceeds {MAX_AUTHOR} characters ({len(draft.author_name)}).")
    if len(draft.footer_text) > MAX_FOOTER:
        errors.append(f"Footer text exceeds {MAX_FOOTER} characters ({len(draft.footer_text)}).")

    for url_val, label in (
        (draft.author_icon_url, "Author icon URL"),
        (draft.footer_icon_url, "Footer icon URL"),
        (draft.thumbnail_url, "Thumbnail URL"),
        (draft.image_url, "Image URL"),
    ):
        if url_val:
            try:
                validate_http_url(url_val, field_name=label)
            except ValueError as exc:
                errors.append(str(exc))

    if len(draft.fields) > MAX_FIELDS:
        errors.append(f"Embed can have at most {MAX_FIELDS} fields (got {len(draft.fields)}).")

    for idx, f in enumerate(draft.fields[:MAX_FIELDS], start=1):
        if not f.name.strip():
            errors.append(f"Field #{idx} name cannot be empty.")
        elif len(f.name) > MAX_FIELD_NAME:
            errors.append(f"Field #{idx} name exceeds {MAX_FIELD_NAME} characters ({len(f.name)}).")
        if not f.value.strip():
            errors.append(f"Field #{idx} value cannot be empty.")
        elif len(f.value) > MAX_FIELD_VALUE:
            errors.append(f"Field #{idx} value exceeds {MAX_FIELD_VALUE} characters ({len(f.value)}).")

    total_chars = draft.embed_char_total()
    if total_chars > MAX_TOTAL_EMBED_CHARS:
        errors.append(
            f"Total embed text exceeds Discord's {MAX_TOTAL_EMBED_CHARS}-character limit ({total_chars})."
        )

    if not draft.content.strip() and not draft.has_embed_body():
        errors.append("Add plain content, a title, a description, media, or at least one field before sending.")

    try:
        validate_components_reserved(draft.components)
    except ValueError as exc:
        errors.append(str(exc))

    return errors


# ── Variable Substitution ────────────────────────────────────────────────────


def build_variable_context(
    *,
    user=None,
    guild=None,
    channel=None,
    now: datetime | None = None,
) -> dict[str, str]:
    """Build the safe variable substitution map for a given Discord context."""
    ts = now or datetime.now(UTC)
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=UTC)
    date_str = f"{ts.strftime('%b')} {ts.day}, {ts.year}"

    user_mention = getattr(user, "mention", None) or (f"<@{user.id}>" if getattr(user, "id", None) else "@Member")
    username = (
        getattr(user, "display_name", None)
        or getattr(user, "name", None)
        or "Member"
    )
    server_name = getattr(guild, "name", None) or "This Server"
    raw_count = getattr(guild, "member_count", None)
    if raw_count is None and guild is not None:
        members = getattr(guild, "members", None)
        if members is not None:
            raw_count = len(members)
    member_count = str(raw_count) if raw_count is not None else "0"
    channel_mention = (
        getattr(channel, "mention", None)
        or (f"<#{channel.id}>" if getattr(channel, "id", None) else "#channel")
    )

    return {
        "user": str(user_mention),
        "username": str(username),
        "server": str(server_name),
        "membercount": member_count,
        "channel": str(channel_mention),
        "date": date_str,
    }


def substitute_variables(
    text: str,
    *,
    user=None,
    guild=None,
    channel=None,
    now: datetime | None = None,
    variables: dict[str, str] | None = None,
) -> str:
    """Substitute known {variables} into text; unknown {vars} stay literal verbatim."""
    if not text or "{" not in text:
        return text
    mapping = (
        variables
        if variables is not None
        else build_variable_context(user=user, guild=guild, channel=channel, now=now)
    )

    def _replace(match: re.Match) -> str:
        key = match.group(1)
        if key in mapping:
            return mapping[key]
        return match.group(0)

    return _VAR_RE.sub(_replace, text)


def apply_variables_to_draft(
    draft: EmbedDraft,
    *,
    user=None,
    guild=None,
    channel=None,
    now: datetime | None = None,
) -> EmbedDraft:
    """Return a cloned EmbedDraft with known variables substituted and Discord limits preserved."""
    mapping = build_variable_context(user=user, guild=guild, channel=channel, now=now)
    sub = lambda s, cap: substitute_variables(s, variables=mapping)[:cap]

    fields: list[EmbedField] = []
    for f in draft.fields[:MAX_FIELDS]:
        fields.append(
            EmbedField(
                name=sub(f.name, MAX_FIELD_NAME) or "\u200b",
                value=sub(f.value, MAX_FIELD_VALUE) or "\u200b",
                inline=f.inline,
            )
        )

    out = EmbedDraft(
        content=sub(draft.content, MAX_CONTENT),
        title=sub(draft.title, MAX_TITLE),
        description=sub(draft.description, MAX_DESCRIPTION),
        color=draft.color,
        author_name=sub(draft.author_name, MAX_AUTHOR),
        author_icon_url=draft.author_icon_url,
        footer_text=sub(draft.footer_text, MAX_FOOTER),
        footer_icon_url=draft.footer_icon_url,
        thumbnail_url=draft.thumbnail_url,
        image_url=draft.image_url,
        timestamp=draft.timestamp,
        fields=fields,
        render_mode=draft.render_mode,
        components=copy.deepcopy(draft.components),
    )

    # Trim description if substitution pushed total embed length over 6,000
    overflow = out.embed_char_total() - MAX_TOTAL_EMBED_CHARS
    if overflow > 0 and out.description:
        keep = max(0, len(out.description) - overflow - 1)
        out.description = (out.description[:keep] + "…") if keep > 0 else ""

    return out


# ── Built-In Starter Templates ───────────────────────────────────────────────


@dataclass(slots=True, frozen=True)
class StarterTemplate:
    key: str
    label: str
    summary: str
    draft: EmbedDraft


STARTER_TEMPLATES: dict[str, StarterTemplate] = {
    "rules": StarterTemplate(
        key="rules",
        label="Server Rules",
        summary="Clean numbered rules panel ready to customize",
        draft=EmbedDraft(
            title="Server Rules",
            description="Welcome to **{server}**! Please read and follow these guidelines to keep our community friendly and safe.",
            color=0x5865F2,
            footer_text="{server} · Last updated {date}",
            fields=[
                EmbedField("1. Be Respectful", "Treat everyone with kindness. Harassment, hate speech, and personal attacks are not allowed.", False),
                EmbedField("2. Keep Chat Clean", "No spam, unsolicited promotions, or NSFW content outside designated channels.", False),
                EmbedField("3. Follow Discord ToS", "All members must follow Discord's Terms of Service and Community Guidelines.", False),
                EmbedField("4. Listen to Staff", "Moderators keep things running smoothly. Open a ticket if you have a question.", False),
            ],
            timestamp=False,
        ),
    ),
    "announcement": StarterTemplate(
        key="announcement",
        label="Announcement",
        summary="News & update banner with highlights and timestamp",
        draft=EmbedDraft(
            title="Server Announcement",
            description="Hey everyone — we have an exciting update to share in {channel}!",
            color=0xFEE75C,
            author_name="{server} Staff",
            footer_text="Posted by {username} · {date}",
            fields=[
                EmbedField("What's New", "• Highlight one\n• Highlight two\n• Highlight three", False),
                EmbedField("When", "Effective immediately", True),
                EmbedField("Feedback", "Let us know what you think!", True),
            ],
            timestamp=True,
        ),
    ),
    "verify": StarterTemplate(
        key="verify",
        label="Verification Panel",
        summary="Friendly member gate explaining how to unlock the server",
        draft=EmbedDraft(
            title="Verify to Access {server}",
            description="Welcome! To unlock all channels and join the conversation, complete the quick verification step below.",
            color=0x57F287,
            footer_text="Having trouble? Message a staff member.",
            fields=[
                EmbedField("Step 1", "Read the server rules carefully.", True),
                EmbedField("Step 2", "Click the Verify button to unlock channels.", True),
            ],
            timestamp=False,
        ),
    ),
    "self-roles": StarterTemplate(
        key="self-roles",
        label="Self-Roles Panel",
        summary="Customizable role directory with inline categories",
        draft=EmbedDraft(
            title="Pick Your Roles",
            description="Customize your profile and choose which notifications you want to receive in **{server}**.",
            color=0xF47FFF,
            footer_text="You can change your roles anytime.",
            fields=[
                EmbedField("Notifications", "Announcements, Events, Giveaways", True),
                EmbedField("Profile", "Colors, Pronouns, Region", True),
                EmbedField("Interests", "Gaming, Art, Music, Tech", True),
            ],
            timestamp=False,
        ),
    ),
    "ticket": StarterTemplate(
        key="ticket",
        label="Ticket Panel",
        summary="Support desk card listing help categories and hours",
        draft=EmbedDraft(
            title="Need Help? Open a Ticket",
            description="Select a topic below to open a private support channel with the **{server}** staff team.",
            color=0x38BDF8,
            footer_text="{server} Support Desk",
            fields=[
                EmbedField("General Support", "Questions about the server, roles, or perks.", True),
                EmbedField("Player / Member Reports", "Report rule breaks with screenshots or message links.", True),
                EmbedField("Appeals & Partnerships", "Moderation appeals or community collaboration requests.", False),
            ],
            timestamp=False,
        ),
    ),
    "welcome": StarterTemplate(
        key="welcome",
        label="Welcome Card",
        summary="Warm greeting using {user}, {server}, and {membercount}",
        draft=EmbedDraft(
            content="Welcome to **{server}**, {user}!",
            title="Glad You're Here!",
            description="You're member **#{membercount}** in **{server}**. Take a look around and say hello in {channel}!",
            color=0x57F287,
            footer_text="Joined on {date}",
            fields=[
                EmbedField("Start Here", "Check the rules and grab your self-roles.", True),
                EmbedField("Say Hi", "Introduce yourself so everyone can meet you!", True),
            ],
            timestamp=True,
        ),
    ),
}


def get_starter_template(key: str) -> StarterTemplate | None:
    if not key:
        return None
    low = key.strip().lower().replace("_", "-").replace(" ", "-")
    aliases = {
        "rule": "rules",
        "announce": "announcement",
        "verification": "verify",
        "roles": "self-roles",
        "selfroles": "self-roles",
        "tickets": "ticket",
        "ticket-panel": "ticket",
    }
    resolved = aliases.get(low, low)
    return STARTER_TEMPLATES.get(resolved)


# ── JSON Export & Import (Aiko + Discohook Compatible) ───────────────────────


def export_embed_dict(draft: EmbedDraft, *, name: str = "") -> dict:
    """Export an EmbedDraft into a Discohook-compatible JSON dict with Aiko metadata."""
    embed_obj: dict = {}
    if draft.title:
        embed_obj["title"] = draft.title
    if draft.description:
        embed_obj["description"] = draft.description
    if draft.has_embed_body():
        embed_obj["color"] = int(draft.color) & 0xFFFFFF
    if draft.author_name:
        author: dict = {"name": draft.author_name}
        if draft.author_icon_url:
            author["icon_url"] = draft.author_icon_url
        embed_obj["author"] = author
    if draft.footer_text:
        footer: dict = {"text": draft.footer_text}
        if draft.footer_icon_url:
            footer["icon_url"] = draft.footer_icon_url
        embed_obj["footer"] = footer
    if draft.thumbnail_url:
        embed_obj["thumbnail"] = {"url": draft.thumbnail_url}
    if draft.image_url:
        embed_obj["image"] = {"url": draft.image_url}
    if draft.timestamp:
        embed_obj["timestamp"] = datetime.now(UTC).isoformat()
    if draft.fields:
        embed_obj["fields"] = [f.to_dict() for f in draft.fields]

    payload: dict = {
        "schema": SCHEMA_NAME,
        "schema_version": SCHEMA_VERSION,
        "render_mode": draft.render_mode if draft.render_mode in VALID_RENDER_MODES else "classic",
        "content": draft.content or None,
        "embeds": [embed_obj] if embed_obj else [],
        "components": copy.deepcopy(draft.components),
    }
    if name:
        payload["name"] = name
    return payload


def export_embed_json(draft: EmbedDraft, *, name: str = "") -> str:
    return json.dumps(export_embed_dict(draft, name=name), indent=2, ensure_ascii=False)


def _str_or_empty(val, *, field_name: str) -> str:
    if val is None:
        return ""
    if not isinstance(val, str):
        raise ValueError(f"`{field_name}` must be a string.")
    return val


def _extract_nested_url(val, *, field_name: str) -> str:
    if val is None:
        return ""
    if isinstance(val, str):
        return validate_http_url(val, field_name=field_name)
    if isinstance(val, dict):
        url = val.get("url")
        if url is None:
            return ""
        return validate_http_url(url, field_name=field_name)
    raise ValueError(f"`{field_name}` must be a URL string or `{{\"url\": \"...\"}}` object.")


def import_embed_json(raw: str | bytes | dict) -> tuple[EmbedDraft, str | None]:
    """Parse and strictly validate Aiko JSON, Discohook JSON ({content, embeds:[...]}), or a single embed object.

    Returns (EmbedDraft, optional_name). Raises ValueError on invalid format or Discord limit violations.
    """
    if isinstance(raw, bytes):
        if len(raw) > MAX_IMPORT_BYTES:
            raise ValueError(f"Import payload is too large (max {MAX_IMPORT_BYTES // 1024} KB).")
        try:
            raw = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError("Import file must be valid UTF-8 JSON.") from exc

    if isinstance(raw, str):
        if len(raw.encode("utf-8")) > MAX_IMPORT_BYTES:
            raise ValueError(f"Import payload is too large (max {MAX_IMPORT_BYTES // 1024} KB).")
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON: {exc.msg} (line {exc.lineno}, col {exc.colno}).") from exc
    elif isinstance(raw, dict):
        data = raw
    else:
        raise ValueError("Import payload must be a JSON object.")

    if not isinstance(data, dict):
        raise ValueError("Import payload must be a JSON object (e.g. `{\"embeds\": [...]}`).")

    # Validate optional schema_version if present
    if "schema_version" in data and data["schema_version"] is not None:
        sv = data["schema_version"]
        if isinstance(sv, bool) or sv != SCHEMA_VERSION:
            raise ValueError(f"Unsupported `schema_version`: `{sv}` (expected `{SCHEMA_VERSION}`).")

    # Optional saved name
    imported_name: str | None = None
    if data.get("name"):
        _, imported_name = validate_embed_name(str(data["name"]))

    # Optional render mode
    raw_mode = data.get("render_mode", "classic")
    if raw_mode is None:
        render_mode = "classic"
    elif isinstance(raw_mode, str) and raw_mode.strip().lower() in VALID_RENDER_MODES:
        render_mode = raw_mode.strip().lower()
    else:
        raise ValueError(f"`render_mode` must be one of: {', '.join(VALID_RENDER_MODES)}.")

    # Reserved components array (validated, preserved for next round)
    components = validate_components_reserved(data.get("components"))

    # Determine whether this is Discohook/Aiko wrapper ({content, embeds:[...]}) or flat embed dict
    content = _str_or_empty(data.get("content"), field_name="content")
    embed_obj: dict = {}

    if "embeds" in data:
        raw_embeds = data["embeds"]
        if raw_embeds is None:
            raw_embeds = []
        if not isinstance(raw_embeds, list):
            raise ValueError("`embeds` must be a JSON array.")
        if len(raw_embeds) > 10:
            raise ValueError("`embeds` array cannot exceed 10 embeds.")
        if raw_embeds:
            if not isinstance(raw_embeds[0], dict):
                raise ValueError("`embeds[0]` must be a JSON object.")
            embed_obj = raw_embeds[0]
    elif "embed" in data and isinstance(data["embed"], dict):
        embed_obj = data["embed"]
    else:
        # Flat embed dict (e.g. direct Discord embed or Aiko draft dict)
        embed_obj = data

    title = _str_or_empty(embed_obj.get("title"), field_name="title")
    description = _str_or_empty(embed_obj.get("description"), field_name="description")
    color = parse_color_value(embed_obj.get("color", 0x5865F2))

    # Author: supports Discohook {"author": {"name", "icon_url"}} or flat author_name/author_icon_url
    author_name = ""
    author_icon_url = ""
    if "author" in embed_obj and embed_obj["author"] is not None:
        auth = embed_obj["author"]
        if not isinstance(auth, dict):
            raise ValueError("`author` must be a JSON object.")
        author_name = _str_or_empty(auth.get("name"), field_name="author.name")
        author_icon_url = validate_http_url(auth.get("icon_url"), field_name="Author icon URL")
    else:
        author_name = _str_or_empty(embed_obj.get("author_name"), field_name="author_name")
        author_icon_url = validate_http_url(embed_obj.get("author_icon_url"), field_name="Author icon URL")

    # Footer: supports Discohook {"footer": {"text", "icon_url"}} or flat footer_text/footer_icon_url
    footer_text = ""
    footer_icon_url = ""
    if "footer" in embed_obj and embed_obj["footer"] is not None:
        ft = embed_obj["footer"]
        if not isinstance(ft, dict):
            raise ValueError("`footer` must be a JSON object.")
        footer_text = _str_or_empty(ft.get("text"), field_name="footer.text")
        footer_icon_url = validate_http_url(ft.get("icon_url"), field_name="Footer icon URL")
    else:
        footer_text = _str_or_empty(embed_obj.get("footer_text"), field_name="footer_text")
        footer_icon_url = validate_http_url(embed_obj.get("footer_icon_url"), field_name="Footer icon URL")

    # Thumbnail & Image: supports Discohook {"url": "..."} or flat thumbnail_url / image_url
    thumbnail_url = (
        _extract_nested_url(embed_obj.get("thumbnail"), field_name="Thumbnail URL")
        if "thumbnail" in embed_obj
        else validate_http_url(embed_obj.get("thumbnail_url"), field_name="Thumbnail URL")
    )
    image_url = (
        _extract_nested_url(embed_obj.get("image"), field_name="Image URL")
        if "image" in embed_obj
        else validate_http_url(embed_obj.get("image_url"), field_name="Image URL")
    )

    # Timestamp: accepts bool or ISO timestamp string (Discohook sets ISO string)
    raw_ts = embed_obj.get("timestamp")
    if raw_ts is None or raw_ts is False or raw_ts == "":
        timestamp = False
    elif raw_ts is True or isinstance(raw_ts, str):
        timestamp = True
    else:
        raise ValueError("`timestamp` must be a boolean or ISO timestamp string.")

    # Fields
    raw_fields = embed_obj.get("fields")
    fields: list[EmbedField] = []
    if raw_fields is not None:
        if not isinstance(raw_fields, list):
            raise ValueError("`fields` must be a JSON array.")
        if len(raw_fields) > MAX_FIELDS:
            raise ValueError(f"Embed can have at most {MAX_FIELDS} fields (got {len(raw_fields)}).")
        for idx, rf in enumerate(raw_fields, start=1):
            if not isinstance(rf, dict):
                raise ValueError(f"`fields[{idx - 1}]` must be a JSON object.")
            fname = _str_or_empty(rf.get("name"), field_name=f"fields[{idx - 1}].name")
            fval = _str_or_empty(rf.get("value"), field_name=f"fields[{idx - 1}].value")
            finline = rf.get("inline", False)
            if not isinstance(finline, bool):
                raise ValueError(f"`fields[{idx - 1}].inline` must be true or false.")
            fields.append(EmbedField(name=fname, value=fval, inline=finline))

    draft = EmbedDraft(
        content=content,
        title=title,
        description=description,
        color=color,
        author_name=author_name,
        author_icon_url=author_icon_url,
        footer_text=footer_text,
        footer_icon_url=footer_icon_url,
        thumbnail_url=thumbnail_url,
        image_url=image_url,
        timestamp=timestamp,
        fields=fields,
        render_mode=render_mode,
        components=components,
    )

    errors = validate_embed_draft(draft)
    if errors:
        raise ValueError(" ".join(errors))

    return draft, imported_name


# ── SQLite Persistence ───────────────────────────────────────────────────────


@dataclass(slots=True)
class SavedEmbed:
    guild_id: int
    name: str
    display_name: str
    draft: EmbedDraft
    created_by: int = 0
    updated_by: int = 0
    created_at: int = 0
    updated_at: int = 0


@dataclass(slots=True)
class SentEmbedRecord:
    message_id: int
    guild_id: int
    channel_id: int
    template_name: str
    title: str
    render_mode: str
    draft: EmbedDraft
    sent_by: int = 0
    sent_at: int = 0
    updated_at: int = 0


class EmbedStore:
    """SQLite persistence for per-guild saved embeds and bot-sent embed registry."""

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS embed_templates (
                guild_id     INTEGER NOT NULL,
                name         TEXT NOT NULL,
                display_name TEXT NOT NULL DEFAULT '',
                payload      TEXT NOT NULL,
                render_mode  TEXT NOT NULL DEFAULT 'classic',
                components   TEXT NOT NULL DEFAULT '[]',
                created_by   INTEGER NOT NULL DEFAULT 0,
                updated_by   INTEGER NOT NULL DEFAULT 0,
                created_at   INTEGER NOT NULL DEFAULT 0,
                updated_at   INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (guild_id, name)
            );

            CREATE TABLE IF NOT EXISTS embed_sent_messages (
                message_id    INTEGER PRIMARY KEY,
                guild_id      INTEGER NOT NULL,
                channel_id    INTEGER NOT NULL,
                template_name TEXT NOT NULL DEFAULT '',
                title         TEXT NOT NULL DEFAULT '',
                render_mode   TEXT NOT NULL DEFAULT 'classic',
                payload       TEXT NOT NULL DEFAULT '{}',
                sent_by       INTEGER NOT NULL DEFAULT 0,
                sent_at       INTEGER NOT NULL DEFAULT 0,
                updated_at    INTEGER NOT NULL DEFAULT 0
            );
            """
        )

        # Idempotent migrations for any legacy/partial tables BEFORE creating indexes
        tpl_cols = {
            r[1] for r in self.conn.execute("PRAGMA table_info(embed_templates)").fetchall()
        }
        tpl_migrations = (
            ("display_name", "TEXT NOT NULL DEFAULT ''"),
            ("render_mode", "TEXT NOT NULL DEFAULT 'classic'"),
            ("components", "TEXT NOT NULL DEFAULT '[]'"),
            ("created_by", "INTEGER NOT NULL DEFAULT 0"),
            ("updated_by", "INTEGER NOT NULL DEFAULT 0"),
            ("created_at", "INTEGER NOT NULL DEFAULT 0"),
            ("updated_at", "INTEGER NOT NULL DEFAULT 0"),
        )
        for col, col_def in tpl_migrations:
            if col not in tpl_cols:
                self.conn.execute(f"ALTER TABLE embed_templates ADD COLUMN {col} {col_def}")

        sent_cols = {
            r[1] for r in self.conn.execute("PRAGMA table_info(embed_sent_messages)").fetchall()
        }
        sent_migrations = (
            ("template_name", "TEXT NOT NULL DEFAULT ''"),
            ("title", "TEXT NOT NULL DEFAULT ''"),
            ("render_mode", "TEXT NOT NULL DEFAULT 'classic'"),
            ("payload", "TEXT NOT NULL DEFAULT '{}'"),
            ("sent_by", "INTEGER NOT NULL DEFAULT 0"),
            ("sent_at", "INTEGER NOT NULL DEFAULT 0"),
            ("updated_at", "INTEGER NOT NULL DEFAULT 0"),
        )
        for col, col_def in sent_migrations:
            if col not in sent_cols:
                self.conn.execute(f"ALTER TABLE embed_sent_messages ADD COLUMN {col} {col_def}")

        self.conn.executescript(
            """
            CREATE INDEX IF NOT EXISTS idx_embed_templates_guild
                ON embed_templates (guild_id, updated_at DESC);
            CREATE INDEX IF NOT EXISTS idx_embed_sent_guild
                ON embed_sent_messages (guild_id, updated_at DESC);
            """
        )
        self.conn.commit()

    def _row_to_saved(self, row: tuple) -> SavedEmbed:
        raw_payload = json.loads(row[3] or "{}")
        draft = EmbedDraft.from_payload_dict(raw_payload)
        if row[4] in VALID_RENDER_MODES:
            draft.render_mode = row[4]
        if not draft.components and row[5]:
            try:
                comps = json.loads(row[5])
                if isinstance(comps, list):
                    draft.components = [c for c in comps if isinstance(c, dict)]
            except json.JSONDecodeError:
                pass
        display = row[2] or row[1]
        return SavedEmbed(
            guild_id=int(row[0]),
            name=str(row[1]),
            display_name=str(display),
            draft=draft,
            created_by=int(row[6] or 0),
            updated_by=int(row[7] or 0),
            created_at=int(row[8] or 0),
            updated_at=int(row[9] or 0),
        )

    def _row_to_sent(self, row: tuple) -> SentEmbedRecord:
        raw_payload = json.loads(row[6] or "{}")
        draft = EmbedDraft.from_payload_dict(raw_payload)
        mode = row[5] if row[5] in VALID_RENDER_MODES else draft.render_mode
        draft.render_mode = mode
        return SentEmbedRecord(
            message_id=int(row[0]),
            guild_id=int(row[1]),
            channel_id=int(row[2]),
            template_name=str(row[3] or ""),
            title=str(row[4] or ""),
            render_mode=mode,
            draft=draft,
            sent_by=int(row[7] or 0),
            sent_at=int(row[8] or 0),
            updated_at=int(row[9] or 0),
        )

    # ── Saved Embeds CRUD ────────────────────────────────────────────────────

    def save(
        self,
        guild_id: int,
        name: str,
        draft: EmbedDraft,
        *,
        user_id: int = 0,
        now: int | None = None,
    ) -> SavedEmbed:
        key, display = validate_embed_name(name)
        errors = validate_embed_draft(draft)
        if errors:
            raise ValueError(" ".join(errors))
        ts = int(time.time()) if now is None else int(now)
        payload_json = json.dumps(draft.to_payload_dict(), ensure_ascii=False)
        comps_json = json.dumps(draft.components, ensure_ascii=False)
        mode = draft.render_mode if draft.render_mode in VALID_RENDER_MODES else "classic"

        self.conn.execute(
            """
            INSERT INTO embed_templates
                (guild_id, name, display_name, payload, render_mode, components,
                 created_by, updated_by, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, name) DO UPDATE SET
                display_name = excluded.display_name,
                payload      = excluded.payload,
                render_mode  = excluded.render_mode,
                components   = excluded.components,
                updated_by   = excluded.updated_by,
                updated_at   = excluded.updated_at
            """,
            (
                int(guild_id),
                key,
                display,
                payload_json,
                mode,
                comps_json,
                int(user_id),
                int(user_id),
                ts,
                ts,
            ),
        )
        self.conn.commit()
        return self.get(guild_id, key)  # type: ignore[return-value]

    def get(self, guild_id: int, name: str) -> SavedEmbed | None:
        if not name or not name.strip():
            return None
        key = " ".join(name.strip().split()).casefold()
        row = self.conn.execute(
            """
            SELECT guild_id, name, display_name, payload, render_mode, components,
                   created_by, updated_by, created_at, updated_at
            FROM embed_templates
            WHERE guild_id = ? AND name = ?
            """,
            (int(guild_id), key),
        ).fetchone()
        return self._row_to_saved(row) if row else None

    def list_saved(self, guild_id: int, *, limit: int = 25) -> list[SavedEmbed]:
        rows = self.conn.execute(
            """
            SELECT guild_id, name, display_name, payload, render_mode, components,
                   created_by, updated_by, created_at, updated_at
            FROM embed_templates
            WHERE guild_id = ?
            ORDER BY updated_at DESC, name ASC
            LIMIT ?
            """,
            (int(guild_id), max(1, int(limit))),
        ).fetchall()
        return [self._row_to_saved(r) for r in rows]

    def rename(
        self,
        guild_id: int,
        old_name: str,
        new_name: str,
        *,
        user_id: int = 0,
        now: int | None = None,
    ) -> SavedEmbed:
        existing = self.get(guild_id, old_name)
        if not existing:
            raise ValueError(f"Saved embed `{old_name}` not found.")
        new_key, new_display = validate_embed_name(new_name)
        if new_key != existing.name and self.get(guild_id, new_key) is not None:
            raise ValueError(f"A saved embed named `{new_display}` already exists.")
        ts = int(time.time()) if now is None else int(now)
        self.conn.execute(
            """
            UPDATE embed_templates
            SET name = ?, display_name = ?, updated_by = ?, updated_at = ?
            WHERE guild_id = ? AND name = ?
            """,
            (new_key, new_display, int(user_id), ts, int(guild_id), existing.name),
        )
        self.conn.commit()
        return self.get(guild_id, new_key)  # type: ignore[return-value]

    def duplicate(
        self,
        guild_id: int,
        source_name: str,
        new_name: str,
        *,
        user_id: int = 0,
        now: int | None = None,
    ) -> SavedEmbed:
        existing = self.get(guild_id, source_name)
        if not existing:
            raise ValueError(f"Saved embed `{source_name}` not found.")
        new_key, new_display = validate_embed_name(new_name)
        if self.get(guild_id, new_key) is not None:
            raise ValueError(f"A saved embed named `{new_display}` already exists.")
        return self.save(
            guild_id,
            new_display,
            existing.draft.clone(),
            user_id=user_id,
            now=now,
        )

    def delete(self, guild_id: int, name: str) -> bool:
        if not name or not name.strip():
            return False
        key = " ".join(name.strip().split()).casefold()
        cur = self.conn.execute(
            "DELETE FROM embed_templates WHERE guild_id = ? AND name = ?",
            (int(guild_id), key),
        )
        self.conn.commit()
        return cur.rowcount > 0

    # ── Sent Messages Registry ───────────────────────────────────────────────

    def record_sent(
        self,
        guild_id: int,
        channel_id: int,
        message_id: int,
        draft: EmbedDraft,
        *,
        template_name: str = "",
        user_id: int = 0,
        now: int | None = None,
    ) -> SentEmbedRecord:
        ts = int(time.time()) if now is None else int(now)
        title = (draft.title.strip() or draft.content.strip() or "(Untitled)")[:80]
        mode = draft.render_mode if draft.render_mode in VALID_RENDER_MODES else "classic"
        payload_json = json.dumps(draft.to_payload_dict(), ensure_ascii=False)
        self.conn.execute(
            """
            INSERT INTO embed_sent_messages
                (message_id, guild_id, channel_id, template_name, title, render_mode,
                 payload, sent_by, sent_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(message_id) DO UPDATE SET
                channel_id    = excluded.channel_id,
                template_name = excluded.template_name,
                title         = excluded.title,
                render_mode   = excluded.render_mode,
                payload       = excluded.payload,
                updated_at    = excluded.updated_at
            """,
            (
                int(message_id),
                int(guild_id),
                int(channel_id),
                (template_name or "")[:MAX_NAME_LENGTH],
                title,
                mode,
                payload_json,
                int(user_id),
                ts,
                ts,
            ),
        )
        self.conn.commit()
        return self.get_sent(guild_id, message_id)  # type: ignore[return-value]

    def get_sent(self, guild_id: int, message_id: int) -> SentEmbedRecord | None:
        row = self.conn.execute(
            """
            SELECT message_id, guild_id, channel_id, template_name, title, render_mode,
                   payload, sent_by, sent_at, updated_at
            FROM embed_sent_messages
            WHERE guild_id = ? AND message_id = ?
            """,
            (int(guild_id), int(message_id)),
        ).fetchone()
        return self._row_to_sent(row) if row else None

    def list_sent(self, guild_id: int, *, limit: int = 20) -> list[SentEmbedRecord]:
        rows = self.conn.execute(
            """
            SELECT message_id, guild_id, channel_id, template_name, title, render_mode,
                   payload, sent_by, sent_at, updated_at
            FROM embed_sent_messages
            WHERE guild_id = ?
            ORDER BY updated_at DESC, message_id DESC
            LIMIT ?
            """,
            (int(guild_id), max(1, int(limit))),
        ).fetchall()
        return [self._row_to_sent(r) for r in rows]

    def update_sent(
        self,
        guild_id: int,
        message_id: int,
        draft: EmbedDraft,
        *,
        user_id: int = 0,
        now: int | None = None,
    ) -> SentEmbedRecord | None:
        existing = self.get_sent(guild_id, message_id)
        if not existing:
            return None
        ts = int(time.time()) if now is None else int(now)
        title = (draft.title.strip() or draft.content.strip() or "(Untitled)")[:80]
        payload_json = json.dumps(draft.to_payload_dict(), ensure_ascii=False)
        self.conn.execute(
            """
            UPDATE embed_sent_messages
            SET title = ?, payload = ?, updated_at = ?
            WHERE guild_id = ? AND message_id = ?
            """,
            (title, payload_json, ts, int(guild_id), int(message_id)),
        )
        self.conn.commit()
        return self.get_sent(guild_id, message_id)

    def delete_sent(self, guild_id: int, message_id: int) -> bool:
        cur = self.conn.execute(
            "DELETE FROM embed_sent_messages WHERE guild_id = ? AND message_id = ?",
            (int(guild_id), int(message_id)),
        )
        self.conn.commit()
        return cur.rowcount > 0


def get_embed_store(bot) -> EmbedStore:
    if not hasattr(bot, "_embed_store"):
        bot._embed_store = EmbedStore(bot.db.conn)
    return bot._embed_store


# ── Bounded In-Memory Studio Sessions (with Undo Stack) ──────────────────────


@dataclass(slots=True)
class StudioSession:
    session_id: str
    guild_id: int
    owner_id: int
    channel_id: int
    draft: EmbedDraft = field(default_factory=EmbedDraft)
    tab: str = "main"  # "main" | "fields" | "manage"
    selected_field_idx: int = 0
    selected_saved_name: str = ""
    editing_channel_id: int | None = None
    editing_message_id: int | None = None
    active_template_name: str = ""
    status_note: str = ""
    undo_stack: list[EmbedDraft] = field(default_factory=list)
    last_touched: float = field(default_factory=time.monotonic)

    @property
    def is_editing_existing(self) -> bool:
        return bool(self.editing_channel_id and self.editing_message_id)

    def push_undo(self) -> None:
        self.undo_stack.append(self.draft.clone())
        if len(self.undo_stack) > MAX_UNDO_DEPTH:
            del self.undo_stack[: len(self.undo_stack) - MAX_UNDO_DEPTH]
        self.last_touched = time.monotonic()

    def can_undo(self) -> bool:
        return bool(self.undo_stack)

    def undo(self) -> bool:
        if not self.undo_stack:
            return False
        prev = self.undo_stack.pop()
        # Preserve render mode if locked to an existing sent message
        if self.is_editing_existing:
            prev.render_mode = self.draft.render_mode
        self.draft = prev
        if self.draft.fields:
            self.selected_field_idx = min(self.selected_field_idx, len(self.draft.fields) - 1)
        else:
            self.selected_field_idx = 0
        self.last_touched = time.monotonic()
        return True

    def clear_editing_target(self) -> None:
        self.editing_channel_id = None
        self.editing_message_id = None


class StudioSessionStore:
    """Bounded LRU in-memory registry for active embed builder studio sessions."""

    def __init__(
        self,
        *,
        max_sessions: int = MAX_STUDIO_SESSIONS,
        ttl_seconds: int = SESSION_TTL_SECONDS,
    ):
        self._max_sessions = max(1, int(max_sessions))
        self._ttl_seconds = max(60, int(ttl_seconds))
        self._sessions: OrderedDict[str, StudioSession] = OrderedDict()

    def create(
        self,
        *,
        guild_id: int,
        owner_id: int,
        channel_id: int,
        draft: EmbedDraft | None = None,
        editing_channel_id: int | None = None,
        editing_message_id: int | None = None,
        active_template_name: str = "",
        status_note: str = "",
        now: float | None = None,
    ) -> StudioSession:
        cur = time.monotonic() if now is None else now
        self.prune(now=cur)
        sid = f"{guild_id}:{owner_id}:{int(cur * 1000) % 10_000_000}"
        # Ensure uniqueness even on rapid creation in tests
        while sid in self._sessions:
            sid += "_"
        sess = StudioSession(
            session_id=sid,
            guild_id=int(guild_id),
            owner_id=int(owner_id),
            channel_id=int(channel_id),
            draft=draft.clone() if draft is not None else EmbedDraft(),
            editing_channel_id=editing_channel_id,
            editing_message_id=editing_message_id,
            active_template_name=active_template_name,
            status_note=status_note,
            last_touched=cur,
        )
        self._sessions[sid] = sess
        self._sessions.move_to_end(sid)
        while len(self._sessions) > self._max_sessions:
            self._sessions.popitem(last=False)
        return sess

    def get(self, session_id: str, *, now: float | None = None) -> StudioSession | None:
        cur = time.monotonic() if now is None else now
        sess = self._sessions.get(session_id)
        if sess is None:
            return None
        if cur - sess.last_touched > self._ttl_seconds:
            self._sessions.pop(session_id, None)
            return None
        sess.last_touched = cur
        self._sessions.move_to_end(session_id)
        return sess

    def remove(self, session_id: str) -> bool:
        return self._sessions.pop(session_id, None) is not None

    def prune(self, *, now: float | None = None) -> int:
        cur = time.monotonic() if now is None else now
        removed = 0
        for sid, sess in list(self._sessions.items()):
            if cur - sess.last_touched > self._ttl_seconds:
                self._sessions.pop(sid, None)
                removed += 1
        return removed

    def __len__(self) -> int:
        return len(self._sessions)


def get_embed_sessions(bot) -> StudioSessionStore:
    if not hasattr(bot, "_embed_sessions"):
        bot._embed_sessions = StudioSessionStore()
    return bot._embed_sessions
