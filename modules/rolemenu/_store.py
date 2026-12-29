import json
import re
import sqlite3
from dataclasses import dataclass, field
from urllib.parse import urlparse

import discord

VALID_LAYOUTS = ("sections", "buttons", "dropdown")
VALID_MODES = ("toggle", "switch", "add_only", "remove_only")
VALID_STYLES = ("secondary", "primary", "success", "danger")

EXPORT_SCHEMA_VERSION = 1

MAX_TITLE_LENGTH = 120
MAX_DESCRIPTION_LENGTH = 1500
MAX_FOOTER_LENGTH = 180
MAX_URL_LENGTH = 300
MAX_PLACEHOLDER_LENGTH = 100
MAX_ENTRIES = 25
MAX_ENTRY_LABEL = 80
MAX_ENTRY_DESCRIPTION = 100
MAX_ENTRY_EMOJI = 64
MAX_COOLDOWN_SECONDS = 86400
MAX_EXCLUSIVE_GROUP = 40
MAX_IMPORT_BYTES = 65536

_CUSTOM_EMOJI_RE = re.compile(r"^<a?:[a-zA-Z0-9_]+:\d+>$")
_HEX_RE = re.compile(r"^(?:#|0x)?([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
_BMP_EMOJI = frozenset(
    "✨⭐❤️❤✅❌⚡☀️☀☁️☁❄️❄⚠️⚠♻️♻⏰⏱️⏳⌛⚙️⚙⚔️⚔️🛡️🛡✉️✉✏️✏✒️✒✂️✂✔️✔✖️✖➕➖➗♾️❗❓‼️⁉️☑️⭕⛔🚫🔴🟠🟡🟢🔵🟣⚫⚪🟤"
)


def parse_safe_emoji(raw: str | None) -> discord.PartialEmoji | str | None:
    """Validate a custom or Unicode emoji so Discord never rejects it with HTTP 400."""
    if not raw:
        return None
    s = raw.strip()
    if not s:
        return None
    if _CUSTOM_EMOJI_RE.match(s):
        return discord.PartialEmoji.from_str(s)
    if len(s) > 10 or any(c.isascii() and (c.isalnum() or c.isspace()) for c in s):
        return None
    if any(ord(c) >= 0x1F000 for c in s) or "\uFE0F" in s or any(c in _BMP_EMOJI for c in s):
        return s
    return None


def is_http_url(raw: str | None, *, max_length: int = MAX_URL_LENGTH) -> bool:
    """Return True iff raw is a well-formed http:// or https:// URL with a host."""
    if not raw or not isinstance(raw, str):
        return False
    s = raw.strip()
    if not s or len(s) > max_length or any(c.isspace() for c in s):
        return False
    parsed = urlparse(s)
    return parsed.scheme.lower() in ("http", "https") and bool(parsed.netloc)


def validate_http_url(raw: str | None, *, max_length: int = MAX_URL_LENGTH) -> str:
    """Validate and normalize an optional HTTP(S) URL. Blank clears it; invalid raises ValueError."""
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise ValueError("URL must be a string.")
    s = raw.strip()
    if not s:
        return ""
    if len(s) > max_length:
        raise ValueError(f"URL is too long (max {max_length} characters).")
    if any(c.isspace() for c in s):
        raise ValueError("URL cannot contain spaces or line breaks.")
    parsed = urlparse(s)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        raise ValueError("URL must start with `http://` or `https://` and include a valid domain.")
    return s


def _validate_int_range(raw, *, name: str, minimum: int, maximum: int, default: int = 0) -> int:
    if raw is None:
        return default
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ValueError(f"`{name}` must be an integer between {minimum} and {maximum}.")
    if raw < minimum or raw > maximum:
        raise ValueError(f"`{name}` must be between {minimum} and {maximum}.")
    return raw


def _validate_optional_id(raw, *, name: str) -> int | None:
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, int) or raw <= 0:
        raise ValueError(f"`{name}` must be a positive integer role ID or null.")
    return raw


def _validate_color(raw) -> int:
    if raw is None:
        return 0x5865F2
    if isinstance(raw, bool):
        raise ValueError("`color` must be an integer (0–16777215) or hex string.")
    if isinstance(raw, int):
        if 0 <= raw <= 0xFFFFFF:
            return raw
        raise ValueError("`color` must be between `0` and `0xFFFFFF`.")
    if isinstance(raw, str):
        m = _HEX_RE.match(raw.strip())
        if m:
            hx = m.group(1)
            if len(hx) == 3:
                hx = "".join(c * 2 for c in hx)
            return int(hx, 16)
    raise ValueError("`color` must be an integer (0–16777215) or valid hex color like `#5865F2`.")


@dataclass(slots=True)
class RoleEntry:
    role_id: int
    label: str = ""
    description: str = ""
    emoji: str = ""
    style: str = "secondary"

    def to_dict(self) -> dict:
        return {
            "role_id": self.role_id,
            "label": self.label,
            "description": self.description,
            "emoji": self.emoji,
            "style": self.style if self.style in VALID_STYLES else "secondary",
        }

    @classmethod
    def from_dict(cls, data: dict) -> "RoleEntry":
        style = str(data.get("style", "secondary"))
        if style not in VALID_STYLES:
            style = "secondary"
        return cls(
            role_id=int(data["role_id"]),
            label=str(data.get("label", ""))[:MAX_ENTRY_LABEL],
            description=str(data.get("description", ""))[:MAX_ENTRY_DESCRIPTION],
            emoji=str(data.get("emoji", ""))[:MAX_ENTRY_EMOJI],
            style=style,
        )


@dataclass(slots=True)
class PanelStats:
    panel_id: int
    clicks: int = 0
    grants: int = 0
    removals: int = 0
    denied: int = 0
    entry_grants: dict[int, int] = field(default_factory=dict)

    def top_entries(self, *, limit: int = 10) -> list[tuple[int, int]]:
        """Return (role_id, grant_count) sorted descending by grants, then role_id."""
        items = sorted(self.entry_grants.items(), key=lambda kv: (-kv[1], kv[0]))
        return items[:limit]


@dataclass(slots=True)
class RolePanel:
    panel_id: int
    guild_id: int
    channel_id: int | None = None
    message_id: int | None = None
    title: str = "Pick Your Roles"
    description: str = "Choose roles below to customize your profile."
    footer: str = ""
    color: int = 0x5865F2
    layout: str = "sections"  # sections | buttons | dropdown
    mode: str = "toggle"  # toggle | switch | add_only | remove_only
    show_counts: bool = False
    thumbnail_url: str = ""
    banner_url: str = ""
    required_role_id: int | None = None
    blocked_role_id: int | None = None
    max_roles: int = 0  # 0 = unlimited
    placeholder: str = "Choose roles..."
    entries: list[RoleEntry] = field(default_factory=list)
    log_channel_id: int | None = None
    cooldown_seconds: int = 0
    exclusive_group: str = ""
    clicks: int = 0
    grants: int = 0
    removals: int = 0
    denied: int = 0

    @property
    def role_ids(self) -> list[int]:
        return [e.role_id for e in self.entries]


_PANEL_COLUMNS = (
    "panel_id, guild_id, channel_id, message_id, title, description, footer, color, "
    "layout, mode, show_counts, thumbnail_url, banner_url, required_role_id, blocked_role_id, "
    "max_roles, placeholder, entries, log_channel_id, cooldown_seconds, exclusive_group, "
    "clicks, grants, removals, denied"
)


class RoleMenuStore:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS rolemenu_panels (
                panel_id         INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id         INTEGER NOT NULL,
                channel_id       INTEGER,
                message_id       INTEGER,
                title            TEXT NOT NULL DEFAULT 'Pick Your Roles',
                description      TEXT NOT NULL DEFAULT 'Choose roles below to customize your profile.',
                footer           TEXT NOT NULL DEFAULT '',
                color            INTEGER NOT NULL DEFAULT 5793266,
                layout           TEXT NOT NULL DEFAULT 'sections',
                mode             TEXT NOT NULL DEFAULT 'toggle',
                show_counts      INTEGER NOT NULL DEFAULT 0,
                thumbnail_url    TEXT NOT NULL DEFAULT '',
                banner_url       TEXT NOT NULL DEFAULT '',
                required_role_id INTEGER,
                blocked_role_id  INTEGER,
                max_roles        INTEGER NOT NULL DEFAULT 0,
                placeholder      TEXT NOT NULL DEFAULT 'Choose roles...',
                entries          TEXT NOT NULL DEFAULT '[]',
                log_channel_id   INTEGER,
                cooldown_seconds INTEGER NOT NULL DEFAULT 0,
                exclusive_group  TEXT NOT NULL DEFAULT '',
                clicks           INTEGER NOT NULL DEFAULT 0,
                grants           INTEGER NOT NULL DEFAULT 0,
                removals         INTEGER NOT NULL DEFAULT 0,
                denied           INTEGER NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS idx_rolemenu_guild
                ON rolemenu_panels (guild_id, panel_id DESC);
            CREATE INDEX IF NOT EXISTS idx_rolemenu_message
                ON rolemenu_panels (message_id);
            CREATE TABLE IF NOT EXISTS rolemenu_entry_stats (
                panel_id INTEGER NOT NULL,
                role_id  INTEGER NOT NULL,
                grants   INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (panel_id, role_id)
            );
            """
        )

        # Idempotent migration for existing databases created prior to advanced layer
        cols = {
            r[1] for r in self.conn.execute("PRAGMA table_info(rolemenu_panels)").fetchall()
        }
        migrations = (
            ("log_channel_id", "INTEGER"),
            ("cooldown_seconds", "INTEGER NOT NULL DEFAULT 0"),
            ("exclusive_group", "TEXT NOT NULL DEFAULT ''"),
            ("clicks", "INTEGER NOT NULL DEFAULT 0"),
            ("grants", "INTEGER NOT NULL DEFAULT 0"),
            ("removals", "INTEGER NOT NULL DEFAULT 0"),
            ("denied", "INTEGER NOT NULL DEFAULT 0"),
        )
        for col, col_def in migrations:
            if col not in cols:
                self.conn.execute(f"ALTER TABLE rolemenu_panels ADD COLUMN {col} {col_def}")

        self.conn.commit()

    def _row(self, r: tuple) -> RolePanel:
        raw_entries = json.loads(r[17] or "[]")
        entries = [
            RoleEntry.from_dict(e)
            for e in raw_entries
            if isinstance(e, dict) and "role_id" in e
        ][:MAX_ENTRIES]
        layout = r[8] if r[8] in VALID_LAYOUTS else "sections"
        mode = r[9] if r[9] in VALID_MODES else "toggle"
        return RolePanel(
            panel_id=int(r[0]),
            guild_id=int(r[1]),
            channel_id=r[2],
            message_id=r[3],
            title=r[4],
            description=r[5],
            footer=r[6],
            color=int(r[7]),
            layout=layout,
            mode=mode,
            show_counts=bool(r[10]),
            thumbnail_url=r[11] or "",
            banner_url=r[12] or "",
            required_role_id=r[13],
            blocked_role_id=r[14],
            max_roles=max(0, min(MAX_ENTRIES, int(r[15] or 0))),
            placeholder=r[16] or "Choose roles...",
            entries=entries,
            log_channel_id=r[18],
            cooldown_seconds=max(0, min(MAX_COOLDOWN_SECONDS, int(r[19] or 0))),
            exclusive_group=(r[20] or "").strip()[:MAX_EXCLUSIVE_GROUP],
            clicks=max(0, int(r[21] or 0)),
            grants=max(0, int(r[22] or 0)),
            removals=max(0, int(r[23] or 0)),
            denied=max(0, int(r[24] or 0)),
        )

    def create(self, panel: RolePanel) -> RolePanel:
        layout = panel.layout if panel.layout in VALID_LAYOUTS else "sections"
        mode = panel.mode if panel.mode in VALID_MODES else "toggle"
        cur = self.conn.execute(
            """
            INSERT INTO rolemenu_panels
            (guild_id, channel_id, message_id, title, description, footer, color,
             layout, mode, show_counts, thumbnail_url, banner_url,
             required_role_id, blocked_role_id, max_roles, placeholder, entries,
             log_channel_id, cooldown_seconds, exclusive_group)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                panel.guild_id,
                panel.channel_id,
                panel.message_id,
                (panel.title.strip() or "Pick Your Roles")[:MAX_TITLE_LENGTH],
                panel.description.strip()[:MAX_DESCRIPTION_LENGTH],
                panel.footer.strip()[:MAX_FOOTER_LENGTH],
                int(panel.color) & 0xFFFFFF,
                layout,
                mode,
                int(panel.show_counts),
                panel.thumbnail_url.strip()[:MAX_URL_LENGTH],
                panel.banner_url.strip()[:MAX_URL_LENGTH],
                panel.required_role_id,
                panel.blocked_role_id,
                max(0, min(MAX_ENTRIES, int(panel.max_roles))),
                (panel.placeholder.strip() or "Choose roles...")[:MAX_PLACEHOLDER_LENGTH],
                json.dumps([e.to_dict() for e in panel.entries[:MAX_ENTRIES]]),
                panel.log_channel_id,
                max(0, min(MAX_COOLDOWN_SECONDS, int(panel.cooldown_seconds))),
                panel.exclusive_group.strip()[:MAX_EXCLUSIVE_GROUP],
            ),
        )
        self.conn.commit()
        return self.get(int(cur.lastrowid))  # type: ignore[return-value]

    def update(self, panel: RolePanel) -> RolePanel | None:
        """Update panel configuration without clobbering live analytics counters."""
        layout = panel.layout if panel.layout in VALID_LAYOUTS else "sections"
        mode = panel.mode if panel.mode in VALID_MODES else "toggle"
        self.conn.execute(
            """
            UPDATE rolemenu_panels SET
                channel_id = ?,
                message_id = ?,
                title = ?,
                description = ?,
                footer = ?,
                color = ?,
                layout = ?,
                mode = ?,
                show_counts = ?,
                thumbnail_url = ?,
                banner_url = ?,
                required_role_id = ?,
                blocked_role_id = ?,
                max_roles = ?,
                placeholder = ?,
                entries = ?,
                log_channel_id = ?,
                cooldown_seconds = ?,
                exclusive_group = ?
            WHERE panel_id = ? AND guild_id = ?
            """,
            (
                panel.channel_id,
                panel.message_id,
                (panel.title.strip() or "Pick Your Roles")[:MAX_TITLE_LENGTH],
                panel.description.strip()[:MAX_DESCRIPTION_LENGTH],
                panel.footer.strip()[:MAX_FOOTER_LENGTH],
                int(panel.color) & 0xFFFFFF,
                layout,
                mode,
                int(panel.show_counts),
                panel.thumbnail_url.strip()[:MAX_URL_LENGTH],
                panel.banner_url.strip()[:MAX_URL_LENGTH],
                panel.required_role_id,
                panel.blocked_role_id,
                max(0, min(MAX_ENTRIES, int(panel.max_roles))),
                (panel.placeholder.strip() or "Choose roles...")[:MAX_PLACEHOLDER_LENGTH],
                json.dumps([e.to_dict() for e in panel.entries[:MAX_ENTRIES]]),
                panel.log_channel_id,
                max(0, min(MAX_COOLDOWN_SECONDS, int(panel.cooldown_seconds))),
                panel.exclusive_group.strip()[:MAX_EXCLUSIVE_GROUP],
                panel.panel_id,
                panel.guild_id,
            ),
        )
        self.conn.commit()
        return self.get(panel.panel_id)

    def bind_message(self, panel_id: int, channel_id: int, message_id: int) -> None:
        self.conn.execute(
            "UPDATE rolemenu_panels SET channel_id = ?, message_id = ? WHERE panel_id = ?",
            (channel_id, message_id, panel_id),
        )
        self.conn.commit()

    def get(self, panel_id: int | None) -> RolePanel | None:
        if not panel_id:
            return None
        row = self.conn.execute(
            f"SELECT {_PANEL_COLUMNS} FROM rolemenu_panels WHERE panel_id = ?",
            (panel_id,),
        ).fetchone()
        return self._row(row) if row else None

    def get_by_message(self, message_id: int | None) -> RolePanel | None:
        if not message_id:
            return None
        row = self.conn.execute(
            f"SELECT {_PANEL_COLUMNS} FROM rolemenu_panels WHERE message_id = ?",
            (message_id,),
        ).fetchone()
        return self._row(row) if row else None

    def list_guild(self, guild_id: int | None, *, limit: int = 25) -> list[RolePanel]:
        if not guild_id:
            return []
        rows = self.conn.execute(
            f"SELECT {_PANEL_COLUMNS} FROM rolemenu_panels "
            "WHERE guild_id = ? ORDER BY panel_id DESC LIMIT ?",
            (guild_id, limit),
        ).fetchall()
        return [self._row(r) for r in rows]

    def list_group_peers(
        self,
        guild_id: int,
        exclusive_group: str,
        *,
        exclude_panel_id: int,
    ) -> list[RolePanel]:
        """Return other panels in the same guild sharing the same exclusive_group (case-insensitive)."""
        group_key = exclusive_group.strip().casefold()
        if not guild_id or not group_key:
            return []
        rows = self.conn.execute(
            f"SELECT {_PANEL_COLUMNS} FROM rolemenu_panels "
            "WHERE guild_id = ? AND panel_id != ? AND LOWER(TRIM(exclusive_group)) = ?",
            (guild_id, exclude_panel_id, group_key),
        ).fetchall()
        return [self._row(r) for r in rows]

    def delete(self, guild_id: int, panel_id: int) -> bool:
        cur = self.conn.execute(
            "DELETE FROM rolemenu_panels WHERE guild_id = ? AND panel_id = ?",
            (guild_id, panel_id),
        )
        if cur.rowcount > 0:
            self.conn.execute(
                "DELETE FROM rolemenu_entry_stats WHERE panel_id = ?",
                (panel_id,),
            )
        self.conn.commit()
        return cur.rowcount > 0

    def record_interaction(
        self,
        panel_id: int,
        *,
        clicks: int = 0,
        grants: int = 0,
        removals: int = 0,
        denied: int = 0,
        granted_role_ids: list[int] | tuple[int, ...] = (),
    ) -> None:
        """Atomically increment per-panel counters and per-entry grant counts."""
        if not panel_id or panel_id <= 0:
            return
        if clicks or grants or removals or denied:
            self.conn.execute(
                """
                UPDATE rolemenu_panels SET
                    clicks   = clicks   + ?,
                    grants   = grants   + ?,
                    removals = removals + ?,
                    denied   = denied   + ?
                WHERE panel_id = ?
                """,
                (max(0, int(clicks)), max(0, int(grants)), max(0, int(removals)), max(0, int(denied)), panel_id),
            )
        for rid in granted_role_ids:
            self.conn.execute(
                """
                INSERT INTO rolemenu_entry_stats (panel_id, role_id, grants)
                VALUES (?, ?, 1)
                ON CONFLICT(panel_id, role_id) DO UPDATE SET grants = grants + 1
                """,
                (panel_id, int(rid)),
            )
        self.conn.commit()

    def get_stats(self, panel_id: int | None) -> PanelStats:
        """Fetch per-panel counters and per-entry grant counts."""
        if not panel_id:
            return PanelStats(panel_id=0)
        row = self.conn.execute(
            "SELECT clicks, grants, removals, denied FROM rolemenu_panels WHERE panel_id = ?",
            (panel_id,),
        ).fetchone()
        if not row:
            return PanelStats(panel_id=panel_id)
        entry_rows = self.conn.execute(
            "SELECT role_id, grants FROM rolemenu_entry_stats WHERE panel_id = ? ORDER BY grants DESC, role_id ASC",
            (panel_id,),
        ).fetchall()
        return PanelStats(
            panel_id=panel_id,
            clicks=max(0, int(row[0] or 0)),
            grants=max(0, int(row[1] or 0)),
            removals=max(0, int(row[2] or 0)),
            denied=max(0, int(row[3] or 0)),
            entry_grants={int(r[0]): max(0, int(r[1] or 0)) for r in entry_rows},
        )


# ── Versioned JSON Export / Import ───────────────────────────────────────────


def export_panel_config(panel: RolePanel) -> dict:
    """Serialize a RolePanel configuration into a portable, versioned dict (no message/guild IDs)."""
    return {
        "schema_version": EXPORT_SCHEMA_VERSION,
        "title": panel.title,
        "description": panel.description,
        "footer": panel.footer,
        "color": int(panel.color) & 0xFFFFFF,
        "layout": panel.layout if panel.layout in VALID_LAYOUTS else "sections",
        "mode": panel.mode if panel.mode in VALID_MODES else "toggle",
        "show_counts": bool(panel.show_counts),
        "thumbnail_url": panel.thumbnail_url,
        "banner_url": panel.banner_url,
        "required_role_id": panel.required_role_id,
        "blocked_role_id": panel.blocked_role_id,
        "max_roles": max(0, min(MAX_ENTRIES, int(panel.max_roles))),
        "cooldown_seconds": max(0, min(MAX_COOLDOWN_SECONDS, int(panel.cooldown_seconds))),
        "exclusive_group": panel.exclusive_group.strip()[:MAX_EXCLUSIVE_GROUP],
        "placeholder": panel.placeholder,
        "entries": [e.to_dict() for e in panel.entries[:MAX_ENTRIES]],
    }


def export_panel_json(panel: RolePanel) -> str:
    """Serialize a RolePanel configuration to pretty-printed UTF-8 JSON."""
    return json.dumps(export_panel_config(panel), indent=2, ensure_ascii=False)


def validate_panel_import(
    raw: str | bytes | dict,
    *,
    guild: discord.Guild | None = None,
) -> RolePanel:
    """Strictly validate an exported panel JSON payload and return a new unsaved RolePanel."""
    if isinstance(raw, bytes):
        if len(raw) > MAX_IMPORT_BYTES:
            raise ValueError(f"Import file is too large (max {MAX_IMPORT_BYTES // 1024} KB).")
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError("Import file must be valid UTF-8 JSON.") from exc
        raw = text

    if isinstance(raw, str):
        if len(raw.encode("utf-8")) > MAX_IMPORT_BYTES:
            raise ValueError(f"Import JSON is too large (max {MAX_IMPORT_BYTES // 1024} KB).")
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON: {exc.msg} (line {exc.lineno}, col {exc.colno}).") from exc
    elif isinstance(raw, dict):
        data = raw
    else:
        raise ValueError("Import payload must be a JSON object.")

    if not isinstance(data, dict):
        raise ValueError("Import payload must be a JSON object at top level.")

    version = data.get("schema_version")
    if isinstance(version, bool) or version != EXPORT_SCHEMA_VERSION:
        raise ValueError(
            f"Unsupported or missing `schema_version` (expected `{EXPORT_SCHEMA_VERSION}`)."
        )

    # Strings & length bounds
    raw_title = data.get("title")
    if not isinstance(raw_title, str) or not raw_title.strip():
        raise ValueError("`title` must be a non-empty string.")
    title = raw_title.strip()
    if len(title) > MAX_TITLE_LENGTH:
        raise ValueError(f"`title` exceeds max length of {MAX_TITLE_LENGTH} characters.")

    raw_desc = data.get("description", "")
    if not isinstance(raw_desc, str):
        raise ValueError("`description` must be a string.")
    description = raw_desc.strip()
    if len(description) > MAX_DESCRIPTION_LENGTH:
        raise ValueError(f"`description` exceeds max length of {MAX_DESCRIPTION_LENGTH} characters.")

    raw_footer = data.get("footer", "")
    if not isinstance(raw_footer, str):
        raise ValueError("`footer` must be a string.")
    footer = raw_footer.strip()
    if len(footer) > MAX_FOOTER_LENGTH:
        raise ValueError(f"`footer` exceeds max length of {MAX_FOOTER_LENGTH} characters.")

    raw_placeholder = data.get("placeholder", "Choose roles...")
    if not isinstance(raw_placeholder, str):
        raise ValueError("`placeholder` must be a string.")
    placeholder = raw_placeholder.strip() or "Choose roles..."
    if len(placeholder) > MAX_PLACEHOLDER_LENGTH:
        raise ValueError(f"`placeholder` exceeds max length of {MAX_PLACEHOLDER_LENGTH} characters.")

    raw_group = data.get("exclusive_group", "")
    if not isinstance(raw_group, str):
        raise ValueError("`exclusive_group` must be a string.")
    exclusive_group = raw_group.strip()
    if len(exclusive_group) > MAX_EXCLUSIVE_GROUP:
        raise ValueError(f"`exclusive_group` exceeds max length of {MAX_EXCLUSIVE_GROUP} characters.")

    # Enums & primitives
    color = _validate_color(data.get("color", 0x5865F2))

    layout = data.get("layout", "sections")
    if not isinstance(layout, str) or layout not in VALID_LAYOUTS:
        raise ValueError(f"Invalid `layout` `{layout}` — expected one of: {', '.join(VALID_LAYOUTS)}.")

    mode = data.get("mode", "toggle")
    if not isinstance(mode, str) or mode not in VALID_MODES:
        raise ValueError(f"Invalid `mode` `{mode}` — expected one of: {', '.join(VALID_MODES)}.")

    show_counts = data.get("show_counts", False)
    if not isinstance(show_counts, bool):
        raise ValueError("`show_counts` must be a boolean (`true` or `false`).")

    try:
        thumbnail_url = validate_http_url(data.get("thumbnail_url", ""), max_length=MAX_URL_LENGTH)
    except ValueError as exc:
        raise ValueError(f"Invalid `thumbnail_url`: {exc}") from exc

    try:
        banner_url = validate_http_url(data.get("banner_url", ""), max_length=MAX_URL_LENGTH)
    except ValueError as exc:
        raise ValueError(f"Invalid `banner_url`: {exc}") from exc

    required_role_id = _validate_optional_id(data.get("required_role_id"), name="required_role_id")
    blocked_role_id = _validate_optional_id(data.get("blocked_role_id"), name="blocked_role_id")
    max_roles = _validate_int_range(data.get("max_roles", 0), name="max_roles", minimum=0, maximum=MAX_ENTRIES)
    cooldown_seconds = _validate_int_range(
        data.get("cooldown_seconds", 0),
        name="cooldown_seconds",
        minimum=0,
        maximum=MAX_COOLDOWN_SECONDS,
    )

    # Entries
    raw_entries = data.get("entries")
    if not isinstance(raw_entries, list):
        raise ValueError("`entries` must be a list of role objects.")
    if not (1 <= len(raw_entries) <= MAX_ENTRIES):
        raise ValueError(f"`entries` must contain between 1 and {MAX_ENTRIES} role entries.")

    entries: list[RoleEntry] = []
    seen_role_ids: set[int] = set()
    for idx, item in enumerate(raw_entries, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"`entries[{idx}]` must be a JSON object.")
        rid = _validate_optional_id(item.get("role_id"), name=f"entries[{idx}].role_id")
        if rid is None:
            raise ValueError(f"`entries[{idx}].role_id` is required.")
        if rid in seen_role_ids:
            raise ValueError(f"Duplicate `role_id` `{rid}` in `entries`.")
        seen_role_ids.add(rid)

        lbl = item.get("label", "")
        if not isinstance(lbl, str):
            raise ValueError(f"`entries[{idx}].label` must be a string.")
        lbl = lbl.strip()
        if len(lbl) > MAX_ENTRY_LABEL:
            raise ValueError(f"`entries[{idx}].label` exceeds max length of {MAX_ENTRY_LABEL} characters.")

        desc = item.get("description", "")
        if not isinstance(desc, str):
            raise ValueError(f"`entries[{idx}].description` must be a string.")
        desc = desc.strip()
        if len(desc) > MAX_ENTRY_DESCRIPTION:
            raise ValueError(
                f"`entries[{idx}].description` exceeds max length of {MAX_ENTRY_DESCRIPTION} characters."
            )

        em = item.get("emoji", "")
        if not isinstance(em, str):
            raise ValueError(f"`entries[{idx}].emoji` must be a string.")
        em = em.strip()
        if len(em) > MAX_ENTRY_EMOJI:
            raise ValueError(f"`entries[{idx}].emoji` exceeds max length of {MAX_ENTRY_EMOJI} characters.")
        if em and parse_safe_emoji(em) is None:
            raise ValueError(
                f"`entries[{idx}].emoji` (`{em}`) is not a valid Unicode or custom `<:name:id>` emoji."
            )

        style = item.get("style", "secondary")
        if not isinstance(style, str) or style not in VALID_STYLES:
            raise ValueError(
                f"`entries[{idx}].style` (`{style}`) must be one of: {', '.join(VALID_STYLES)}."
            )

        entries.append(
            RoleEntry(
                role_id=rid,
                label=lbl,
                description=desc,
                emoji=em,
                style=style,
            )
        )

    # Role existence check against target guild
    if guild is not None:
        missing: list[str] = []
        unassignable: list[str] = []
        checked: set[int] = set()
        for entry in entries:
            checked.add(entry.role_id)
            role = guild.get_role(entry.role_id)
            if role is None:
                missing.append(str(entry.role_id))
            elif role.managed or role.is_default():
                unassignable.append(f"{role.name} ({entry.role_id})")

        for gate_name, gate_rid in (
            ("required_role_id", required_role_id),
            ("blocked_role_id", blocked_role_id),
        ):
            if gate_rid is not None and gate_rid not in checked:
                if guild.get_role(gate_rid) is None:
                    missing.append(f"{gate_rid} ({gate_name})")
                checked.add(gate_rid)

        if missing:
            raise ValueError(
                "Missing role(s) in this server: " + ", ".join(missing) + "."
            )
        if unassignable:
            raise ValueError(
                "Unassignable role(s) (managed or @everyone): " + ", ".join(unassignable) + "."
            )

    return RolePanel(
        panel_id=0,
        guild_id=guild.id if guild is not None else 0,
        channel_id=None,
        message_id=None,
        title=title,
        description=description,
        footer=footer,
        color=color,
        layout=layout,
        mode=mode,
        show_counts=show_counts,
        thumbnail_url=thumbnail_url,
        banner_url=banner_url,
        required_role_id=required_role_id,
        blocked_role_id=blocked_role_id,
        max_roles=max_roles,
        placeholder=placeholder,
        entries=entries,
        log_channel_id=None,
        cooldown_seconds=cooldown_seconds,
        exclusive_group=exclusive_group,
    )


def import_panel_config(
    store: RoleMenuStore,
    guild: discord.Guild,
    raw: str | bytes | dict,
    *,
    channel_id: int | None = None,
) -> RolePanel:
    """Validate an exported JSON config against guild and create a NEW RolePanel."""
    panel = validate_panel_import(raw, guild=guild)
    panel.guild_id = guild.id
    panel.channel_id = channel_id
    panel.message_id = None
    return store.create(panel)


def get_rolemenu_store(bot) -> RoleMenuStore:
    if not hasattr(bot, "_rolemenu_store"):
        bot._rolemenu_store = RoleMenuStore(bot.db.conn)
    return bot._rolemenu_store
