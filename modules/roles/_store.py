import json
import sqlite3
from dataclasses import dataclass, field


@dataclass(slots=True)
class RolePanelData:
    panel_id: int
    guild_id: int
    title: str = "Self Roles"
    description: str = "Pick roles from the menu below\nto add or remove them."
    role_ids: list[int] = field(default_factory=list)


class SelfRoleStore:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS selfrole_drafts (
                guild_id    INTEGER PRIMARY KEY,
                title       TEXT NOT NULL DEFAULT 'Self Roles',
                description TEXT NOT NULL DEFAULT 'Pick roles from the menu below\nto add or remove them.',
                role_ids    TEXT NOT NULL DEFAULT '[]'
            );
            CREATE TABLE IF NOT EXISTS selfrole_panels (
                panel_id    INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id    INTEGER NOT NULL,
                title       TEXT NOT NULL,
                description TEXT NOT NULL,
                role_ids    TEXT NOT NULL,
                message_id  INTEGER
            );
            """
        )
        cols = {
            row[1]
            for row in self.conn.execute("PRAGMA table_info(selfrole_panels)").fetchall()
        }
        if "message_id" not in cols:
            self.conn.execute("ALTER TABLE selfrole_panels ADD COLUMN message_id INTEGER")
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_selfrole_panels_message ON selfrole_panels (message_id)"
        )
        self.conn.commit()

    def get_draft(self, guild_id: int | None) -> RolePanelData:
        if guild_id is None:
            return RolePanelData(0, 0)
        row = self.conn.execute(
            "SELECT guild_id, title, description, role_ids FROM selfrole_drafts WHERE guild_id = ?",
            (guild_id,),
        ).fetchone()
        if not row:
            return RolePanelData(0, guild_id)
        return RolePanelData(0, row[0], row[1], row[2], json.loads(row[3]))

    def save_draft(
        self,
        guild_id: int,
        *,
        title: str | None = None,
        description: str | None = None,
        role_ids: list[int] | None = None,
    ) -> RolePanelData:
        draft = self.get_draft(guild_id)
        if title is not None:
            draft.title = title.strip() or "Self Roles"
        if description is not None:
            draft.description = (
                description.strip()
                or "Pick roles from the menu below\nto add or remove them."
            )
        if role_ids is not None:
            draft.role_ids = role_ids

        self.conn.execute(
            """
            INSERT INTO selfrole_drafts (guild_id, title, description, role_ids)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET
                title = excluded.title,
                description = excluded.description,
                role_ids = excluded.role_ids
            """,
            (guild_id, draft.title, draft.description, json.dumps(draft.role_ids)),
        )
        self.conn.commit()
        return draft

    def create_panel(
        self,
        guild_id: int,
        title: str,
        description: str,
        role_ids: list[int],
    ) -> RolePanelData:
        cur = self.conn.execute(
            "INSERT INTO selfrole_panels (guild_id, title, description, role_ids) "
            "VALUES (?, ?, ?, ?)",
            (guild_id, title, description, json.dumps(role_ids)),
        )
        self.conn.commit()
        return RolePanelData(cur.lastrowid, guild_id, title, description, list(role_ids))

    def get_panel(self, panel_id: int | None) -> RolePanelData | None:
        if not panel_id:
            return None
        row = self.conn.execute(
            "SELECT panel_id, guild_id, title, description, role_ids "
            "FROM selfrole_panels WHERE panel_id = ?",
            (panel_id,),
        ).fetchone()
        if not row:
            return None
        return RolePanelData(row[0], row[1], row[2], row[3], json.loads(row[4]))

    def bind_message(self, panel_id: int, message_id: int) -> None:
        self.conn.execute(
            "UPDATE selfrole_panels SET message_id = ? WHERE panel_id = ?",
            (message_id, panel_id),
        )
        self.conn.commit()

    def get_panel_by_message(self, message_id: int | None) -> RolePanelData | None:
        if not message_id:
            return None
        row = self.conn.execute(
            "SELECT panel_id, guild_id, title, description, role_ids "
            "FROM selfrole_panels WHERE message_id = ?",
            (message_id,),
        ).fetchone()
        if not row:
            return None
        return RolePanelData(row[0], row[1], row[2], row[3], json.loads(row[4]))


def get_role_store(bot) -> SelfRoleStore:
    if not hasattr(bot, "_selfrole_store"):
        bot._selfrole_store = SelfRoleStore(bot.db.conn)
    return bot._selfrole_store
