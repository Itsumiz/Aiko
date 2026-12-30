import json
import sqlite3
from dataclasses import dataclass, field


@dataclass(slots=True)
class CardDraft:
    title: str = "Welcome"
    subtitle: str = "Write an intro paragraph or leave blank for a single-card layout."
    section_heading: str = "Details"
    body: str = "> **1. First Point**\n> - Clean, structured Components V2 layout.\n\n> **2. Second Point**\n> - Customize everything live below."
    footer: str = ""
    color: int | None = None  # None = Clean Dark (no accent stripe)
    thumbnail_url: str = ""
    image_urls: list[str] = field(default_factory=list)
    links: list[tuple[str, str]] = field(default_factory=list)  # (label, url)
    spoiler: bool = False


class AnnounceStore:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS announce_templates (
                guild_id INTEGER NOT NULL,
                name     TEXT NOT NULL,
                payload  TEXT NOT NULL,
                PRIMARY KEY (guild_id, name)
            )
            """
        )
        self.conn.commit()

    def save_template(self, guild_id: int, name: str, draft: CardDraft) -> str:
        clean = name.strip().lower()[:40]
        if not clean:
            raise ValueError("Template name cannot be empty.")
        data = {
            "title": draft.title,
            "subtitle": draft.subtitle,
            "section_heading": draft.section_heading,
            "body": draft.body,
            "footer": draft.footer,
            "color": draft.color,
            "thumbnail_url": draft.thumbnail_url,
            "image_urls": draft.image_urls[:4],
            "links": draft.links[:5],
            "spoiler": draft.spoiler,
        }
        self.conn.execute(
            """
            INSERT INTO announce_templates (guild_id, name, payload)
            VALUES (?, ?, ?)
            ON CONFLICT(guild_id, name) DO UPDATE SET payload = excluded.payload
            """,
            (guild_id, clean, json.dumps(data)),
        )
        self.conn.commit()
        return clean

    def load_template(self, guild_id: int, name: str) -> CardDraft | None:
        row = self.conn.execute(
            "SELECT payload FROM announce_templates WHERE guild_id = ? AND name = ?",
            (guild_id, name.strip().lower()),
        ).fetchone()
        if not row:
            return None
        d = json.loads(row[0])
        raw_col = d.get("color", None)
        col = None if raw_col is None else int(raw_col)
        return CardDraft(
            title=d.get("title", "Welcome"),
            subtitle=d.get("subtitle", ""),
            section_heading=d.get("section_heading", ""),
            body=d.get("body", ""),
            footer=d.get("footer", ""),
            color=col,
            thumbnail_url=d.get("thumbnail_url", ""),
            image_urls=list(d.get("image_urls", [])),
            links=[(a, b) for a, b in d.get("links", [])],
            spoiler=bool(d.get("spoiler", False)),
        )

    def list_templates(self, guild_id: int) -> list[str]:
        rows = self.conn.execute(
            "SELECT name FROM announce_templates WHERE guild_id = ? ORDER BY name ASC LIMIT 25",
            (guild_id,),
        ).fetchall()
        return [r[0] for r in rows]

    def delete_template(self, guild_id: int, name: str) -> bool:
        cur = self.conn.execute(
            "DELETE FROM announce_templates WHERE guild_id = ? AND name = ?",
            (guild_id, name.strip().lower()),
        )
        self.conn.commit()
        return cur.rowcount > 0


def get_announce_store(bot) -> AnnounceStore:
    if not hasattr(bot, "_announce_store"):
        bot._announce_store = AnnounceStore(bot.db.conn)
    return bot._announce_store
