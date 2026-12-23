"""SQLite: історія розмов і нагадування, що переживають перезапуск."""

from __future__ import annotations

import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from raven import paths

REPEATS = ("none", "daily", "weekdays", "weekly")


@dataclass(frozen=True)
class Reminder:
    id: int
    text: str
    due: float
    repeat: str
    kind: str  # reminder | timer


class Store:
    def __init__(self, path: Path | str | None = None):
        self._db = sqlite3.connect(str(path or paths.database_path()), check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock, self._db:
            self._db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS messages(
                    id INTEGER PRIMARY KEY, conversation INTEGER NOT NULL, role TEXT NOT NULL,
                    text TEXT NOT NULL, created REAL NOT NULL);
                CREATE INDEX IF NOT EXISTS messages_conversation ON messages(conversation, id);
                CREATE TABLE IF NOT EXISTS reminders(
                    id INTEGER PRIMARY KEY, text TEXT NOT NULL, due REAL NOT NULL,
                    repeat TEXT NOT NULL DEFAULT 'none', kind TEXT NOT NULL DEFAULT 'reminder');
                CREATE TABLE IF NOT EXISTS state(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            """)
        self.conversation = int(self._state("conversation", "1"))

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def _state(self, key: str, default: str) -> str:
        row = self._db.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    # --- розмова ---
    def add_message(self, role: str, text: str) -> None:
        with self._lock, self._db:
            self._db.execute("INSERT INTO messages(conversation, role, text, created) VALUES(?,?,?,?)",
                             (self.conversation, role, text, time.time()))

    def messages(self, limit: int = 20) -> list[dict[str, str]]:
        with self._lock:
            rows = self._db.execute("SELECT role, text FROM messages WHERE conversation=? ORDER BY id DESC LIMIT ?",
                                    (self.conversation, limit)).fetchall()
        return [{"role": row["role"], "content": row["text"]} for row in reversed(rows)]

    def new_conversation(self) -> None:
        with self._lock, self._db:
            self.conversation += 1
            self._db.execute("INSERT OR REPLACE INTO state VALUES('conversation', ?)", (str(self.conversation),))

    def clear_history(self) -> None:
        with self._lock:
            with self._db:
                self._db.execute("DELETE FROM messages")
            self._db.execute("VACUUM")

    def purge(self, days: int) -> None:
        if days > 0:
            with self._lock, self._db:
                self._db.execute("DELETE FROM messages WHERE created < ?", (time.time() - days * 86400,))

    # --- нагадування ---
    def add_reminder(self, text: str, due: float, repeat: str = "none", kind: str = "reminder") -> Reminder:
        if repeat not in REPEATS:
            raise ValueError("unknown repeat")
        with self._lock, self._db:
            cursor = self._db.execute("INSERT INTO reminders(text, due, repeat, kind) VALUES(?,?,?,?)",
                                      (text, due, repeat, kind))
        return Reminder(cursor.lastrowid, text, due, repeat, kind)

    def reminders(self) -> list[Reminder]:
        with self._lock:
            rows = self._db.execute("SELECT id, text, due, repeat, kind FROM reminders ORDER BY due").fetchall()
        return [Reminder(**dict(row)) for row in rows]

    def cancel_reminder(self, reminder_id: int) -> bool:
        with self._lock, self._db:
            return self._db.execute("DELETE FROM reminders WHERE id=?", (reminder_id,)).rowcount > 0

    def take_due(self, now: float | None = None) -> list[Reminder]:
        """Забирає прострочені: одноразові видаляє, повторювані переносить на наступний майбутній раз."""
        now = time.time() if now is None else now
        with self._lock, self._db:
            due = [item for item in self.reminders() if item.due <= now]
            for item in due:
                if item.repeat == "none":
                    self._db.execute("DELETE FROM reminders WHERE id=?", (item.id,))
                else:
                    self._db.execute("UPDATE reminders SET due=? WHERE id=?",
                                     (next_due(item.due, item.repeat, now), item.id))
        return due


def next_due(due: float, repeat: str, now: float) -> float:
    """Наступний раз за місцевим часом: перехід на літній час не зсуває годину."""
    moment = datetime.fromtimestamp(due)
    step = timedelta(days=7 if repeat == "weekly" else 1)
    while moment.timestamp() <= now or (repeat == "weekdays" and moment.weekday() > 4):
        moment += step
    return moment.timestamp()
