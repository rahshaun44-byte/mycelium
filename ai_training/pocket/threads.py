"""Conversation threads for Athena Pocket, stored on the Yoga so they follow the owner between
the Pixel and the Yoga. SQLite, file mode 0600, one connection per call (FastAPI threads)."""
from __future__ import annotations

import json
import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS threads (
    id TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT '', mode TEXT NOT NULL DEFAULT 'athena',
    created TEXT NOT NULL, updated TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT, thread_id TEXT NOT NULL REFERENCES threads(id) ON DELETE CASCADE,
    role TEXT NOT NULL, text TEXT NOT NULL, mode TEXT, model TEXT, sources TEXT NOT NULL DEFAULT '[]',
    exchange_id TEXT, error TEXT, created TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS messages_thread ON messages(thread_id, id);
"""
TITLE_LEN = 60


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class ThreadStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            os.close(os.open(self.path, os.O_WRONLY | os.O_CREAT, 0o600))
        os.chmod(self.path, 0o600)
        with self._conn() as c:
            c.executescript(SCHEMA)

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        """Commit on success, roll back on error, and always close (sqlite3's own context
        manager commits but leaves the connection open)."""
        c = sqlite3.connect(self.path, timeout=10)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys = ON")
        try:
            with c:
                yield c
        finally:
            c.close()

    def create(self, mode: str = "athena") -> str:
        tid = uuid.uuid4().hex[:12]
        now = _now()
        with self._conn() as c:
            c.execute("INSERT INTO threads (id, mode, created, updated) VALUES (?, ?, ?, ?)", (tid, mode, now, now))
        return tid

    def exists(self, tid: str) -> bool:
        with self._conn() as c:
            return c.execute("SELECT 1 FROM threads WHERE id = ?", (tid,)).fetchone() is not None

    def add_message(self, tid: str, role: str, text: str, mode: Optional[str] = None, model: Optional[str] = None,
                    sources: Optional[List[str]] = None, exchange_id: Optional[str] = None,
                    error: Optional[str] = None) -> int:
        now = _now()
        with self._conn() as c:
            cur = c.execute(
                "INSERT INTO messages (thread_id, role, text, mode, model, sources, exchange_id, error, created) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (tid, role, text, mode, model, json.dumps(sources or []), exchange_id, error, now))
            if role == "user":
                c.execute("UPDATE threads SET title = ? WHERE id = ? AND title = ''",
                          (" ".join(text.split())[:TITLE_LEN], tid))
            c.execute("UPDATE threads SET updated = ?, mode = COALESCE(?, mode) WHERE id = ?", (now, mode, tid))
            return int(cur.lastrowid)

    def history(self, tid: str, limit: int = 12) -> List[Dict[str, Any]]:
        with self._conn() as c:
            rows = c.execute("SELECT role, text FROM messages WHERE thread_id = ? AND error IS NULL "
                             "ORDER BY id DESC LIMIT ?", (tid, limit)).fetchall()
        return [{"role": r["role"], "content": r["text"]} for r in reversed(rows)]

    def get(self, tid: str) -> Optional[Dict[str, Any]]:
        with self._conn() as c:
            t = c.execute("SELECT * FROM threads WHERE id = ?", (tid,)).fetchone()
            if t is None:
                return None
            msgs = c.execute("SELECT * FROM messages WHERE thread_id = ? ORDER BY id", (tid,)).fetchall()
        return {"thread": dict(t), "messages": [
            {**dict(m), "sources": json.loads(m["sources"] or "[]")} for m in msgs]}

    def list(self, limit: int = 60) -> List[Dict[str, Any]]:
        with self._conn() as c:
            rows = c.execute("SELECT t.*, (SELECT COUNT(*) FROM messages m WHERE m.thread_id = t.id) AS n "
                             "FROM threads t ORDER BY updated DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows if r["n"] > 0]

    def delete(self, tid: str) -> bool:
        with self._conn() as c:
            c.execute("DELETE FROM messages WHERE thread_id = ?", (tid,))
            return c.execute("DELETE FROM threads WHERE id = ?", (tid,)).rowcount > 0
