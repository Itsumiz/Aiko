import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime


@dataclass(slots=True)
class TodoItem:
    todo_id: int
    user_id: int
    title: str
    note: str
    priority: str  # high | normal | low
    pinned: bool
    done: bool
    created_at: int


class TodoStore:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS user_todos (
                todo_id    INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id    INTEGER NOT NULL,
                title      TEXT NOT NULL,
                note       TEXT NOT NULL DEFAULT '',
                priority   TEXT NOT NULL DEFAULT 'normal',
                pinned     INTEGER NOT NULL DEFAULT 0,
                done       INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_user_todos_user
                ON user_todos (user_id, done, pinned DESC, created_at DESC);
            """
        )
        self.conn.commit()

    def _row(self, r: tuple) -> TodoItem:
        return TodoItem(
            todo_id=int(r[0]),
            user_id=int(r[1]),
            title=r[2],
            note=r[3],
            priority=r[4],
            pinned=bool(r[5]),
            done=bool(r[6]),
            created_at=int(r[7]),
        )

    def add(
        self,
        user_id: int,
        title: str,
        *,
        note: str = "",
        priority: str = "normal",
        pinned: bool = False,
    ) -> TodoItem:
        now = int(datetime.now(UTC).timestamp())
        prio = priority if priority in ("high", "normal", "low") else "normal"
        cur = self.conn.execute(
            "INSERT INTO user_todos (user_id, title, note, priority, pinned, done, created_at) "
            "VALUES (?, ?, ?, ?, ?, 0, ?)",
            (user_id, title.strip()[:160], note.strip()[:300], prio, int(pinned), now),
        )
        self.conn.commit()
        return self.get(int(cur.lastrowid))  # type: ignore[return-value]

    def get(self, todo_id: int) -> TodoItem | None:
        row = self.conn.execute(
            "SELECT todo_id, user_id, title, note, priority, pinned, done, created_at "
            "FROM user_todos WHERE todo_id = ?",
            (todo_id,),
        ).fetchone()
        return self._row(row) if row else None

    def list_user(self, user_id: int, *, mode: str = "open") -> list[TodoItem]:
        where = "user_id = ?"
        if mode == "open":
            where += " AND done = 0"
        elif mode == "done":
            where += " AND done = 1"
        rows = self.conn.execute(
            f"SELECT todo_id, user_id, title, note, priority, pinned, done, created_at "
            f"FROM user_todos WHERE {where} "
            f"ORDER BY done ASC, pinned DESC, "
            f"CASE priority WHEN 'high' THEN 0 WHEN 'normal' THEN 1 ELSE 2 END ASC, "
            f"created_at DESC LIMIT 60",
            (user_id,),
        ).fetchall()
        return [self._row(r) for r in rows]

    def toggle_done(self, user_id: int, todo_id: int) -> TodoItem | None:
        item = self.get(todo_id)
        if not item or item.user_id != user_id:
            return None
        self.conn.execute(
            "UPDATE user_todos SET done = ? WHERE todo_id = ? AND user_id = ?",
            (0 if item.done else 1, todo_id, user_id),
        )
        self.conn.commit()
        return self.get(todo_id)

    def delete(self, user_id: int, todo_id: int) -> bool:
        cur = self.conn.execute(
            "DELETE FROM user_todos WHERE todo_id = ? AND user_id = ?",
            (todo_id, user_id),
        )
        self.conn.commit()
        return cur.rowcount > 0

    def clear_done(self, user_id: int) -> int:
        cur = self.conn.execute(
            "DELETE FROM user_todos WHERE user_id = ? AND done = 1",
            (user_id,),
        )
        self.conn.commit()
        return cur.rowcount


def get_todo_store(bot) -> TodoStore:
    if not hasattr(bot, "_todo_store"):
        bot._todo_store = TodoStore(bot.db.conn)
    return bot._todo_store
