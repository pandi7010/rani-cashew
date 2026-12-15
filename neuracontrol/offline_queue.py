"""SQLite queue of closed intervals (kept until the server says 2xx) and the open interval (saved every few seconds).

Each closed interval keeps its `event_id` for every retry, so a lost answer can never count an interval twice (the server refuses a
repeated event_id with 409, which counts as delivered). Rows are never deleted on a wrong key; a record the server refuses as invalid
(400) is set aside with its reason, not deleted, so it does not block the rest. Oldest first.
"""
import json
import sqlite3
import threading
import time

PENDING, DONE, REJECTED = "pending", "done", "rejected"


class OfflineQueue:
    def __init__(self, path):
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        with self._lock, self._db:
            self._db.execute("CREATE TABLE IF NOT EXISTS records (event_id TEXT PRIMARY KEY, created REAL, payload TEXT, state TEXT, "
                             "attempts INTEGER DEFAULT 0, note TEXT DEFAULT '')")
            self._db.execute("CREATE TABLE IF NOT EXISTS open_interval (id INTEGER PRIMARY KEY CHECK (id = 1), saved REAL, record TEXT)")

    def add(self, record):
        """Store a closed interval (idempotent for the same event_id)."""
        with self._lock, self._db:
            self._db.execute("INSERT OR IGNORE INTO records (event_id, created, payload, state) VALUES (?, ?, ?, ?)",
                             (record["event_id"], time.time(), json.dumps(record), PENDING))

    def pending(self, limit=20):
        with self._lock:
            rows = self._db.execute("SELECT event_id, payload FROM records WHERE state = ? ORDER BY created, rowid LIMIT ?", (PENDING, limit)).fetchall()
        return [(event_id, json.loads(payload)) for event_id, payload in rows]

    def count_pending(self):
        with self._lock:
            return self._db.execute("SELECT COUNT(*) FROM records WHERE state = ?", (PENDING,)).fetchone()[0]

    def count_rejected(self):
        with self._lock:
            return self._db.execute("SELECT COUNT(*) FROM records WHERE state = ?", (REJECTED,)).fetchone()[0]

    def attempted(self, event_id):
        with self._lock, self._db:
            self._db.execute("UPDATE records SET attempts = attempts + 1 WHERE event_id = ?", (event_id,))

    def mark_done(self, event_id):
        """2xx (or 409 duplicate): delivered. The row is deleted."""
        with self._lock, self._db:
            self._db.execute("DELETE FROM records WHERE event_id = ?", (event_id,))

    def mark_rejected(self, event_id, note=""):
        with self._lock, self._db:
            self._db.execute("UPDATE records SET state = ?, note = ? WHERE event_id = ?", (REJECTED, str(note)[:300], event_id))

    def save_open(self, record):
        with self._lock, self._db:
            self._db.execute("INSERT OR REPLACE INTO open_interval (id, saved, record) VALUES (1, ?, ?)", (time.time(), json.dumps(record)))

    def load_open(self):
        with self._lock:
            row = self._db.execute("SELECT record FROM open_interval WHERE id = 1").fetchone()
        return json.loads(row[0]) if row else None

    def clear_open(self):
        with self._lock, self._db:
            self._db.execute("DELETE FROM open_interval")

    def close(self):
        with self._lock:
            self._db.close()
