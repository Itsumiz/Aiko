import json
import sqlite3
from dataclasses import dataclass, field

VALID_LAYOUTS = ("sections", "buttons", "dropdown")
VALID_MODES = ("toggle", "switch", "add_only", "remove_only")
VALID_STYLES = ("secondary", "primary", "success", "danger")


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
            label=str(data.get("label", ""))[:80],
            description=str(data.get("description", ""))[:100],
            emoji=str(data.get("emoji", ""))[:64],
            style=style,
        )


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

    @property
    def role_ids(self) -> list[int]:
        return [e.role_id for e in self.entries]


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
                entries          TEXT NOT NULL DEFAULT '[]'
            );
            CREATE INDEX IF NOT EXISTS idx_rolemenu_guild
                ON rolemenu_panels (guild_id, panel_id DESC);
            CREATE INDEX IF NOT EXISTS idx_rolemenu_message
                ON rolemenu_panels (message_id);
            """
        )
        self.conn.commit()

    def _row(self, r: tuple) -> RolePanel:
        raw_entries = json.loads(r[17] or "[]")
        entries = [RoleEntry.from_dict(e) for e in raw_entries if isinstance(e, dict) and "role_id" in e][:25]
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
            thumbnail_url=r[11],
            banner_url=r[12],
            required_role_id=r[13],
            blocked_role_id=r[14],
            max_roles=int(r[15]),
            placeholder=r[16] or "Choose roles...",
            entries=entries,
        )

    def create(self, panel: RolePanel) -> RolePanel:
        layout = panel.layout if panel.layout in VALID_LAYOUTS else "sections"
        mode = panel.mode if panel.mode in VALID_MODES else "toggle"
        cur = self.conn.execute(
            """
            INSERT INTO rolemenu_panels
            (guild_id, channel_id, message_id, title, description, footer, color,
             layout, mode, show_counts, thumbnail_url, banner_url,
             required_role_id, blocked_role_id, max_roles, placeholder, entries)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                panel.guild_id,
                panel.channel_id,
                panel.message_id,
                (panel.title.strip() or "Pick Your Roles")[:120],
                panel.description.strip()[:1500],
                panel.footer.strip()[:180],
                int(panel.color),
                layout,
                mode,
                int(panel.show_counts),
                panel.thumbnail_url.strip()[:300],
                panel.banner_url.strip()[:300],
                panel.required_role_id,
                panel.blocked_role_id,
                max(0, min(25, panel.max_roles)),
                (panel.placeholder.strip() or "Choose roles...")[:100],
                json.dumps([e.to_dict() for e in panel.entries[:25]]),
            ),
        )
        self.conn.commit()
        return self.get(int(cur.lastrowid))  # type: ignore[return-value]

    def update(self, panel: RolePanel) -> RolePanel | None:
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
                entries = ?
            WHERE panel_id = ? AND guild_id = ?
            """,
            (
                panel.channel_id,
                panel.message_id,
                (panel.title.strip() or "Pick Your Roles")[:120],
                panel.description.strip()[:1500],
                panel.footer.strip()[:180],
                int(panel.color),
                layout,
                mode,
                int(panel.show_counts),
                panel.thumbnail_url.strip()[:300],
                panel.banner_url.strip()[:300],
                panel.required_role_id,
                panel.blocked_role_id,
                max(0, min(25, panel.max_roles)),
                (panel.placeholder.strip() or "Choose roles...")[:100],
                json.dumps([e.to_dict() for e in panel.entries[:25]]),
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
            "SELECT panel_id, guild_id, channel_id, message_id, title, description, footer, color, "
            "layout, mode, show_counts, thumbnail_url, banner_url, required_role_id, blocked_role_id, "
            "max_roles, placeholder, entries FROM rolemenu_panels WHERE panel_id = ?",
            (panel_id,),
        ).fetchone()
        return self._row(row) if row else None

    def get_by_message(self, message_id: int | None) -> RolePanel | None:
        if not message_id:
            return None
        row = self.conn.execute(
            "SELECT panel_id, guild_id, channel_id, message_id, title, description, footer, color, "
            "layout, mode, show_counts, thumbnail_url, banner_url, required_role_id, blocked_role_id, "
            "max_roles, placeholder, entries FROM rolemenu_panels WHERE message_id = ?",
            (message_id,),
        ).fetchone()
        return self._row(row) if row else None

    def list_guild(self, guild_id: int | None, *, limit: int = 25) -> list[RolePanel]:
        if not guild_id:
            return []
        rows = self.conn.execute(
            "SELECT panel_id, guild_id, channel_id, message_id, title, description, footer, color, "
            "layout, mode, show_counts, thumbnail_url, banner_url, required_role_id, blocked_role_id, "
            "max_roles, placeholder, entries FROM rolemenu_panels "
            "WHERE guild_id = ? ORDER BY panel_id DESC LIMIT ?",
            (guild_id, limit),
        ).fetchall()
        return [self._row(r) for r in rows]

    def delete(self, guild_id: int, panel_id: int) -> bool:
        cur = self.conn.execute(
            "DELETE FROM rolemenu_panels WHERE guild_id = ? AND panel_id = ?",
            (guild_id, panel_id),
        )
        self.conn.commit()
        return cur.rowcount > 0


def get_rolemenu_store(bot) -> RoleMenuStore:
    if not hasattr(bot, "_rolemenu_store"):
        bot._rolemenu_store = RoleMenuStore(bot.db.conn)
    return bot._rolemenu_store
