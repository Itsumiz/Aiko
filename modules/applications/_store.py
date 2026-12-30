import json
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, datetime


@dataclass(slots=True)
class AppPanelConfig:
    guild_id: int
    panel_channel_id: int | None = None
    panel_message_id: int | None = None
    title: str = "Applications"
    description: str = "Interested in joining the team? Pick an open position below and submit your application."
    footer: str = ""
    color: int | None = None  # None = Clean Dark (no accent stripe)
    thumbnail_url: str = ""
    banner_url: str = ""


@dataclass(slots=True)
class AppForm:
    form_id: int
    guild_id: int
    name: str
    description: str
    questions: list[str] = field(default_factory=list)
    review_channel_id: int | None = None
    accept_role_id: int | None = None
    ping_role_id: int | None = None
    emoji: str = ""
    enabled: bool = True


@dataclass(slots=True)
class AppSubmission:
    sub_id: int
    guild_id: int
    form_id: int
    form_name: str
    user_id: int
    answers: list[tuple[str, str]]
    status: str  # pending | accepted | denied | interview
    reviewer_id: int | None
    review_note: str
    created_at: int
    message_id: int | None = None
    channel_id: int | None = None


class ApplicationStore:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS app_panel_config (
                guild_id         INTEGER PRIMARY KEY,
                panel_channel_id INTEGER,
                panel_message_id INTEGER,
                title            TEXT NOT NULL DEFAULT 'Applications',
                description      TEXT NOT NULL DEFAULT 'Interested in joining the team? Pick an open position below and submit your application.',
                footer           TEXT NOT NULL DEFAULT '',
                color            INTEGER,
                thumbnail_url    TEXT NOT NULL DEFAULT '',
                banner_url       TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS app_forms (
                form_id           INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id          INTEGER NOT NULL,
                name              TEXT NOT NULL,
                description       TEXT NOT NULL DEFAULT '',
                questions         TEXT NOT NULL DEFAULT '[]',
                review_channel_id INTEGER,
                accept_role_id    INTEGER,
                ping_role_id      INTEGER,
                emoji             TEXT NOT NULL DEFAULT '',
                enabled           INTEGER NOT NULL DEFAULT 1,
                UNIQUE (guild_id, name)
            );
            CREATE TABLE IF NOT EXISTS app_submissions (
                sub_id      INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id    INTEGER NOT NULL,
                form_id     INTEGER NOT NULL,
                form_name   TEXT NOT NULL,
                user_id     INTEGER NOT NULL,
                answers     TEXT NOT NULL DEFAULT '[]',
                status      TEXT NOT NULL DEFAULT 'pending',
                reviewer_id INTEGER,
                review_note TEXT NOT NULL DEFAULT '',
                created_at  INTEGER NOT NULL,
                message_id  INTEGER,
                channel_id  INTEGER
            );
            CREATE INDEX IF NOT EXISTS idx_app_subs_guild
                ON app_submissions (guild_id, status, created_at DESC);
            """
        )
        # Idempotent migrations for DBs created before this upgrade
        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(app_forms)").fetchall()}
        if "ping_role_id" not in cols:
            self.conn.execute("ALTER TABLE app_forms ADD COLUMN ping_role_id INTEGER")
        if "emoji" not in cols:
            self.conn.execute("ALTER TABLE app_forms ADD COLUMN emoji TEXT NOT NULL DEFAULT ''")
        self.conn.commit()

    # --- Panel Config (destination channel, live message binding, appearance) ---

    def get_panel_config(self, guild_id: int | None) -> AppPanelConfig:
        if not guild_id:
            return AppPanelConfig(0)
        row = self.conn.execute(
            "SELECT guild_id, panel_channel_id, panel_message_id, title, description, "
            "footer, color, thumbnail_url, banner_url FROM app_panel_config WHERE guild_id = ?",
            (guild_id,),
        ).fetchone()
        if not row:
            return AppPanelConfig(guild_id)
        return AppPanelConfig(
            guild_id=int(row[0]),
            panel_channel_id=row[1],
            panel_message_id=row[2],
            title=row[3],
            description=row[4],
            footer=row[5],
            color=row[6],
            thumbnail_url=row[7],
            banner_url=row[8],
        )

    def update_panel_config(self, guild_id: int, **kwargs) -> AppPanelConfig:
        cfg = self.get_panel_config(guild_id)
        for k, v in kwargs.items():
            if hasattr(cfg, k):
                setattr(cfg, k, v)
        self.conn.execute(
            """
            INSERT INTO app_panel_config
            (guild_id, panel_channel_id, panel_message_id, title, description, footer, color, thumbnail_url, banner_url)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET
                panel_channel_id = excluded.panel_channel_id,
                panel_message_id = excluded.panel_message_id,
                title = excluded.title,
                description = excluded.description,
                footer = excluded.footer,
                color = excluded.color,
                thumbnail_url = excluded.thumbnail_url,
                banner_url = excluded.banner_url
            """,
            (
                guild_id,
                cfg.panel_channel_id,
                cfg.panel_message_id,
                (cfg.title.strip() or "Applications")[:120],
                cfg.description.strip()[:1200],
                cfg.footer.strip()[:180],
                cfg.color,
                cfg.thumbnail_url.strip()[:300],
                cfg.banner_url.strip()[:300],
            ),
        )
        self.conn.commit()
        return cfg

    # --- Forms ---

    def _form_row(self, r: tuple) -> AppForm:
        return AppForm(
            form_id=int(r[0]),
            guild_id=int(r[1]),
            name=r[2],
            description=r[3],
            questions=json.loads(r[4] or "[]"),
            review_channel_id=r[5],
            accept_role_id=r[6],
            ping_role_id=r[7],
            emoji=r[8] or "",
            enabled=bool(r[9]),
        )

    def _sub_row(self, r: tuple) -> AppSubmission:
        raw_ans = json.loads(r[5] or "[]")
        answers = [(str(a[0]), str(a[1])) for a in raw_ans if len(a) == 2]
        return AppSubmission(
            sub_id=int(r[0]),
            guild_id=int(r[1]),
            form_id=int(r[2]),
            form_name=r[3],
            user_id=int(r[4]),
            answers=answers,
            status=r[6],
            reviewer_id=r[7],
            review_note=r[8],
            created_at=int(r[9]),
            message_id=r[10],
            channel_id=r[11],
        )

    def upsert_form(
        self,
        guild_id: int,
        name: str,
        description: str,
        questions: list[str],
        *,
        form_id: int | None = None,
        review_channel_id: int | None = None,
        accept_role_id: int | None = None,
        ping_role_id: int | None = None,
        emoji_str: str | None = None,
    ) -> AppForm:
        clean_name = name.strip()[:60]
        clean_qs = [q.strip()[:90] for q in questions if q.strip()][:5]
        if not clean_qs:
            raise ValueError("Provide at least 1 question.")
        existing = self.get_form(form_id) if form_id else self.get_form_by_name(guild_id, clean_name)
        if existing and existing.guild_id == guild_id:
            self.conn.execute(
                """
                UPDATE app_forms
                SET name = ?, description = ?, questions = ?,
                    review_channel_id = COALESCE(?, review_channel_id),
                    accept_role_id = COALESCE(?, accept_role_id),
                    ping_role_id = COALESCE(?, ping_role_id),
                    emoji = COALESCE(?, emoji)
                WHERE form_id = ?
                """,
                (
                    clean_name,
                    description.strip()[:240],
                    json.dumps(clean_qs),
                    review_channel_id,
                    accept_role_id,
                    ping_role_id,
                    emoji_str,
                    existing.form_id,
                ),
            )
            self.conn.commit()
            return self.get_form(existing.form_id)  # type: ignore[return-value]

        cur = self.conn.execute(
            """
            INSERT INTO app_forms
            (guild_id, name, description, questions, review_channel_id, accept_role_id, ping_role_id, emoji, enabled)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)
            """,
            (
                guild_id,
                clean_name,
                description.strip()[:240],
                json.dumps(clean_qs),
                review_channel_id,
                accept_role_id,
                ping_role_id,
                (emoji_str or "").strip()[:64],
            ),
        )
        self.conn.commit()
        return self.get_form(int(cur.lastrowid))  # type: ignore[return-value]

    def update_form_targets(
        self,
        form_id: int,
        *,
        review_channel_id: int | None = ...,  # type: ignore[assignment]
        accept_role_id: int | None = ...,  # type: ignore[assignment]
        ping_role_id: int | None = ...,  # type: ignore[assignment]
        enabled: bool | None = None,
    ) -> AppForm | None:
        form = self.get_form(form_id)
        if not form:
            return None
        rch = form.review_channel_id if review_channel_id is ... else review_channel_id
        arole = form.accept_role_id if accept_role_id is ... else accept_role_id
        prole = form.ping_role_id if ping_role_id is ... else ping_role_id
        en = form.enabled if enabled is None else enabled
        self.conn.execute(
            "UPDATE app_forms SET review_channel_id = ?, accept_role_id = ?, ping_role_id = ?, enabled = ? WHERE form_id = ?",
            (rch, arole, prole, int(en), form_id),
        )
        self.conn.commit()
        return self.get_form(form_id)

    def delete_form(self, guild_id: int, form_id: int) -> bool:
        cur = self.conn.execute(
            "DELETE FROM app_forms WHERE guild_id = ? AND form_id = ?",
            (guild_id, form_id),
        )
        self.conn.commit()
        return cur.rowcount > 0

    def get_form(self, form_id: int | None) -> AppForm | None:
        if not form_id:
            return None
        row = self.conn.execute(
            "SELECT form_id, guild_id, name, description, questions, review_channel_id, "
            "accept_role_id, ping_role_id, emoji, enabled FROM app_forms WHERE form_id = ?",
            (form_id,),
        ).fetchone()
        return self._form_row(row) if row else None

    def get_form_by_name(self, guild_id: int, name: str) -> AppForm | None:
        row = self.conn.execute(
            "SELECT form_id, guild_id, name, description, questions, review_channel_id, "
            "accept_role_id, ping_role_id, emoji, enabled FROM app_forms "
            "WHERE guild_id = ? AND lower(name) = lower(?)",
            (guild_id, name.strip()),
        ).fetchone()
        return self._form_row(row) if row else None

    def list_forms(self, guild_id: int | None, *, only_enabled: bool = False) -> list[AppForm]:
        if not guild_id:
            return []
        q = (
            "SELECT form_id, guild_id, name, description, questions, review_channel_id, "
            "accept_role_id, ping_role_id, emoji, enabled FROM app_forms WHERE guild_id = ?"
        )
        if only_enabled:
            q += " AND enabled = 1"
        q += " ORDER BY form_id ASC"
        return [self._form_row(r) for r in self.conn.execute(q, (guild_id,)).fetchall()]

    # --- Submissions ---

    def create_submission(
        self,
        *,
        guild_id: int,
        form: AppForm,
        user_id: int,
        answers: list[tuple[str, str]],
    ) -> AppSubmission:
        now = int(datetime.now(UTC).timestamp())
        cur = self.conn.execute(
            """
            INSERT INTO app_submissions
            (guild_id, form_id, form_name, user_id, answers, status, review_note, created_at)
            VALUES (?, ?, ?, ?, ?, 'pending', '', ?)
            """,
            (guild_id, form.form_id, form.name, user_id, json.dumps(answers), now),
        )
        self.conn.commit()
        return self.get_submission(int(cur.lastrowid))  # type: ignore[return-value]

    def bind_submission_message(self, sub_id: int, channel_id: int, message_id: int) -> None:
        self.conn.execute(
            "UPDATE app_submissions SET channel_id = ?, message_id = ? WHERE sub_id = ?",
            (channel_id, message_id, sub_id),
        )
        self.conn.commit()

    def get_submission(self, sub_id: int | None) -> AppSubmission | None:
        if not sub_id:
            return None
        row = self.conn.execute(
            "SELECT sub_id, guild_id, form_id, form_name, user_id, answers, status, "
            "reviewer_id, review_note, created_at, message_id, channel_id "
            "FROM app_submissions WHERE sub_id = ?",
            (sub_id,),
        ).fetchone()
        return self._sub_row(row) if row else None

    def get_submission_by_message(self, message_id: int | None) -> AppSubmission | None:
        if not message_id:
            return None
        row = self.conn.execute(
            "SELECT sub_id, guild_id, form_id, form_name, user_id, answers, status, "
            "reviewer_id, review_note, created_at, message_id, channel_id "
            "FROM app_submissions WHERE message_id = ?",
            (message_id,),
        ).fetchone()
        return self._sub_row(row) if row else None

    def decide_submission(self, sub_id: int, status: str, reviewer_id: int, note: str) -> AppSubmission | None:
        self.conn.execute(
            "UPDATE app_submissions SET status = ?, reviewer_id = ?, review_note = ? WHERE sub_id = ?",
            (status, reviewer_id, note.strip()[:500], sub_id),
        )
        self.conn.commit()
        return self.get_submission(sub_id)

    def list_submissions(self, guild_id: int, *, status: str | None = None, limit: int = 15) -> list[AppSubmission]:
        if status:
            rows = self.conn.execute(
                "SELECT sub_id, guild_id, form_id, form_name, user_id, answers, status, "
                "reviewer_id, review_note, created_at, message_id, channel_id "
                "FROM app_submissions WHERE guild_id = ? AND status = ? ORDER BY created_at DESC LIMIT ?",
                (guild_id, status, limit),
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT sub_id, guild_id, form_id, form_name, user_id, answers, status, "
                "reviewer_id, review_note, created_at, message_id, channel_id "
                "FROM app_submissions WHERE guild_id = ? ORDER BY created_at DESC LIMIT ?",
                (guild_id, limit),
            ).fetchall()
        return [self._sub_row(r) for r in rows]


def get_app_store(bot) -> ApplicationStore:
    if not hasattr(bot, "_app_store"):
        bot._app_store = ApplicationStore(bot.db.conn)
    return bot._app_store
