import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime

RESERVED_TAG_NAMES = frozenset(
    {
        "list",
        "ls",
        "browse",
        "get",
        "create",
        "add",
        "new",
        "+",
        "edit",
        "e",
        "delete",
        "del",
        "rm",
        "-",
        "info",
        "i",
        "prefix",
        "px",
    }
)
MAX_TAG_NAME = 32
MAX_TAG_CONTENT = 1900
MAX_TAG_PREFIX = 6


@dataclass(slots=True)
class TagRecord:
    guild_id: int
    name: str
    content: str
    author_id: int
    uses: int
    created_at: int
    updated_at: int


class TagStore:
    """SQLite store for per-server tags and fast cached tag-prefix lookups."""

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self._prefixes: dict[int, str] = {}
        self._names: dict[int, set[str]] = {}
        self._init_schema()
        self._load_cache()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS tag_config (
                guild_id   INTEGER PRIMARY KEY,
                tag_prefix TEXT
            );
            CREATE TABLE IF NOT EXISTS tags (
                guild_id   INTEGER NOT NULL,
                name       TEXT NOT NULL,
                content    TEXT NOT NULL,
                author_id  INTEGER NOT NULL,
                uses       INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL,
                PRIMARY KEY (guild_id, name)
            );
            CREATE INDEX IF NOT EXISTS idx_tags_guild_uses ON tags (guild_id, uses DESC);
            """
        )
        self.conn.commit()

    def _load_cache(self) -> None:
        for guild_id, prefix in self.conn.execute(
            "SELECT guild_id, tag_prefix FROM tag_config WHERE tag_prefix IS NOT NULL"
        ).fetchall():
            self._prefixes[guild_id] = prefix

        for guild_id, name in self.conn.execute("SELECT guild_id, name FROM tags").fetchall():
            self._names.setdefault(guild_id, set()).add(name)

    # --- Tag prefix ---

    def get_prefix(self, guild_id: int | None) -> str | None:
        if guild_id is None:
            return None
        return self._prefixes.get(guild_id)

    def set_prefix(self, guild_id: int, prefix: str | None) -> str | None:
        if prefix is not None:
            prefix = prefix.strip()
            if not prefix or len(prefix) > MAX_TAG_PREFIX or any(ch.isspace() for ch in prefix):
                raise ValueError(f"Tag prefix must be 1–{MAX_TAG_PREFIX} non-space characters.")

        self.conn.execute(
            """
            INSERT INTO tag_config (guild_id, tag_prefix)
            VALUES (?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET tag_prefix = excluded.tag_prefix
            """,
            (guild_id, prefix),
        )
        self.conn.commit()
        if prefix is None:
            self._prefixes.pop(guild_id, None)
        else:
            self._prefixes[guild_id] = prefix
        return prefix

    # --- Tag CRUD ---

    @staticmethod
    def normalize_name(raw: str) -> str:
        name = raw.strip().lower()
        if not name or len(name) > MAX_TAG_NAME:
            raise ValueError(f"Tag name must be 1–{MAX_TAG_NAME} characters.")
        if any(ch.isspace() for ch in name):
            raise ValueError("Tag name cannot contain spaces (use `-` or `_`).")
        if name in RESERVED_TAG_NAMES:
            raise ValueError(f"`{name}` is a reserved subcommand name.")
        return name

    @staticmethod
    def validate_content(raw: str) -> str:
        content = raw.strip()
        if not content or len(content) > MAX_TAG_CONTENT:
            raise ValueError(f"Tag content must be 1–{MAX_TAG_CONTENT} characters.")
        return content

    def has_tag(self, guild_id: int, name: str) -> bool:
        return name.lower() in self._names.get(guild_id, ())

    def create(self, guild_id: int, name: str, content: str, author_id: int) -> TagRecord:
        clean_name = self.normalize_name(name)
        clean_content = self.validate_content(content)
        if self.has_tag(guild_id, clean_name):
            raise ValueError(f"Tag `{clean_name}` already exists.")

        now = int(datetime.now(UTC).timestamp())
        self.conn.execute(
            "INSERT INTO tags (guild_id, name, content, author_id, uses, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, 0, ?, ?)",
            (guild_id, clean_name, clean_content, author_id, now, now),
        )
        self.conn.commit()
        self._names.setdefault(guild_id, set()).add(clean_name)
        return TagRecord(guild_id, clean_name, clean_content, author_id, 0, now, now)

    def get(self, guild_id: int | None, name: str) -> TagRecord | None:
        if guild_id is None:
            return None
        row = self.conn.execute(
            "SELECT guild_id, name, content, author_id, uses, created_at, updated_at "
            "FROM tags WHERE guild_id = ? AND name = ?",
            (guild_id, name.strip().lower()),
        ).fetchone()
        return TagRecord(*row) if row else None

    def list_tags(self, guild_id: int | None) -> list[TagRecord]:
        if guild_id is None:
            return []
        rows = self.conn.execute(
            "SELECT guild_id, name, content, author_id, uses, created_at, updated_at "
            "FROM tags WHERE guild_id = ? ORDER BY name ASC",
            (guild_id,),
        ).fetchall()
        return [TagRecord(*row) for row in rows]

    def update(self, guild_id: int, name: str, content: str) -> TagRecord:
        clean_name = name.strip().lower()
        clean_content = self.validate_content(content)
        now = int(datetime.now(UTC).timestamp())
        cur = self.conn.execute(
            "UPDATE tags SET content = ?, updated_at = ? WHERE guild_id = ? AND name = ?",
            (clean_content, now, guild_id, clean_name),
        )
        self.conn.commit()
        if cur.rowcount == 0:
            raise ValueError(f"Tag `{clean_name}` not found.")
        rec = self.get(guild_id, clean_name)
        assert rec is not None
        return rec

    def delete(self, guild_id: int, name: str) -> bool:
        clean_name = name.strip().lower()
        cur = self.conn.execute(
            "DELETE FROM tags WHERE guild_id = ? AND name = ?",
            (guild_id, clean_name),
        )
        self.conn.commit()
        if cur.rowcount > 0:
            if guild_id in self._names:
                self._names[guild_id].discard(clean_name)
            return True
        return False

    def increment_uses(self, guild_id: int, name: str) -> None:
        self.conn.execute(
            "UPDATE tags SET uses = uses + 1 WHERE guild_id = ? AND name = ?",
            (guild_id, name.strip().lower()),
        )
        self.conn.commit()


def get_tag_store(bot) -> TagStore:
    if not hasattr(bot, "_tag_store"):
        bot._tag_store = TagStore(bot.db.conn)
    return bot._tag_store
