import json
import sqlite3
from dataclasses import dataclass, field

DEFAULT_NAME_TEMPLATE = "{user}'s VC"


@dataclass(slots=True)
class TempVCConfig:
    guild_id: int
    lobby_channel_id: int | None = None
    category_id: int | None = None
    default_limit: int = 0
    name_template: str = DEFAULT_NAME_TEMPLATE


@dataclass(slots=True)
class TempVCRecord:
    channel_id: int
    guild_id: int
    owner_id: int
    trusted: list[int] = field(default_factory=list)
    blocked: list[int] = field(default_factory=list)


class TempVCStore:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS tempvc_config (
                guild_id         INTEGER PRIMARY KEY,
                lobby_channel_id INTEGER,
                category_id      INTEGER,
                default_limit    INTEGER NOT NULL DEFAULT 0,
                name_template    TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS tempvc_channels (
                channel_id INTEGER PRIMARY KEY,
                guild_id   INTEGER NOT NULL,
                owner_id   INTEGER NOT NULL,
                trusted    TEXT NOT NULL DEFAULT '[]',
                blocked    TEXT NOT NULL DEFAULT '[]'
            );
            CREATE INDEX IF NOT EXISTS idx_tempvc_guild ON tempvc_channels (guild_id);
            """
        )
        cols = {
            r[1] for r in self.conn.execute("PRAGMA table_info(tempvc_channels)").fetchall()
        }
        if "trusted" not in cols:
            self.conn.execute("ALTER TABLE tempvc_channels ADD COLUMN trusted TEXT NOT NULL DEFAULT '[]'")
        if "blocked" not in cols:
            self.conn.execute("ALTER TABLE tempvc_channels ADD COLUMN blocked TEXT NOT NULL DEFAULT '[]'")
        self.conn.commit()

    def get_config(self, guild_id: int | None) -> TempVCConfig:
        if not guild_id:
            return TempVCConfig(guild_id=0)
        row = self.conn.execute(
            "SELECT guild_id, lobby_channel_id, category_id, default_limit, name_template "
            "FROM tempvc_config WHERE guild_id = ?",
            (guild_id,),
        ).fetchone()
        if not row:
            return TempVCConfig(guild_id=guild_id)
        return TempVCConfig(
            guild_id=row[0],
            lobby_channel_id=row[1],
            category_id=row[2],
            default_limit=max(0, min(99, int(row[3] or 0))),
            name_template=row[4] or DEFAULT_NAME_TEMPLATE,
        )

    def update_config(
        self,
        guild_id: int,
        *,
        lobby_channel_id: int | None = ...,  # type: ignore[assignment]
        category_id: int | None = ...,  # type: ignore[assignment]
        default_limit: int | None = None,
        name_template: str | None = None,
    ) -> TempVCConfig:
        cfg = self.get_config(guild_id)
        if lobby_channel_id is not ...:
            cfg.lobby_channel_id = lobby_channel_id
        if category_id is not ...:
            cfg.category_id = category_id
        if default_limit is not None:
            cfg.default_limit = max(0, min(99, int(default_limit)))
        if name_template is not None:
            cfg.name_template = (name_template.strip() or DEFAULT_NAME_TEMPLATE)[:64]

        self.conn.execute(
            """
            INSERT INTO tempvc_config (guild_id, lobby_channel_id, category_id, default_limit, name_template)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET
                lobby_channel_id = excluded.lobby_channel_id,
                category_id = excluded.category_id,
                default_limit = excluded.default_limit,
                name_template = excluded.name_template
            """,
            (
                cfg.guild_id,
                cfg.lobby_channel_id,
                cfg.category_id,
                cfg.default_limit,
                cfg.name_template,
            ),
        )
        self.conn.commit()
        return cfg

    def register_channel(self, channel_id: int, guild_id: int, owner_id: int) -> TempVCRecord:
        self.conn.execute(
            "INSERT OR REPLACE INTO tempvc_channels (channel_id, guild_id, owner_id, trusted, blocked) "
            "VALUES (?, ?, ?, '[]', '[]')",
            (channel_id, guild_id, owner_id),
        )
        self.conn.commit()
        return TempVCRecord(channel_id, guild_id, owner_id)

    def get_channel(self, channel_id: int | None) -> TempVCRecord | None:
        if not channel_id:
            return None
        row = self.conn.execute(
            "SELECT channel_id, guild_id, owner_id, trusted, blocked "
            "FROM tempvc_channels WHERE channel_id = ?",
            (channel_id,),
        ).fetchone()
        if not row:
            return None
        return TempVCRecord(
            channel_id=row[0],
            guild_id=row[1],
            owner_id=row[2],
            trusted=json.loads(row[3] or "[]"),
            blocked=json.loads(row[4] or "[]"),
        )

    def set_owner(self, channel_id: int, owner_id: int) -> TempVCRecord | None:
        self.conn.execute(
            "UPDATE tempvc_channels SET owner_id = ? WHERE channel_id = ?",
            (owner_id, channel_id),
        )
        self.conn.commit()
        return self.get_channel(channel_id)

    def set_lists(
        self,
        channel_id: int,
        *,
        trusted: list[int] | None = None,
        blocked: list[int] | None = None,
    ) -> TempVCRecord | None:
        rec = self.get_channel(channel_id)
        if not rec:
            return None
        t = sorted(set(trusted))[:25] if trusted is not None else rec.trusted
        b = sorted(set(blocked))[:25] if blocked is not None else rec.blocked
        self.conn.execute(
            "UPDATE tempvc_channels SET trusted = ?, blocked = ? WHERE channel_id = ?",
            (json.dumps(t), json.dumps(b), channel_id),
        )
        self.conn.commit()
        return self.get_channel(channel_id)

    def delete_channel(self, channel_id: int) -> None:
        self.conn.execute("DELETE FROM tempvc_channels WHERE channel_id = ?", (channel_id,))
        self.conn.commit()


def get_tempvc_store(bot) -> TempVCStore:
    if not hasattr(bot, "_tempvc_store"):
        bot._tempvc_store = TempVCStore(bot.db.conn)
    return bot._tempvc_store
