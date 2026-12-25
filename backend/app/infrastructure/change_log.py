"""Change log: an append-only record of every change the console makes to
what is on sale - BAR levels pushed to D-EDGE, allotments pushed to the PMS,
and BAR/allotment holds added or removed - with when, who and why.

When a rate or allotment looks wrong on a channel, this answers "did the
console send that, or was it changed by hand?" in seconds.

Stored in change_log.db in the runtime data dir. Recording never raises:
a logging failure must not break a push that already happened.
"""

import json
import sqlite3
import threading
from contextlib import closing
from datetime import datetime, timezone

from .paths import get_data_path

DB_FILE = "change_log.db"
CATEGORIES = ("bar", "allotment", "bar_hold", "allotment_hold")
MAX_LIMIT = 500

_lock = threading.Lock()


def _connect():
    conn = sqlite3.connect(get_data_path(DB_FILE), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("""
        CREATE TABLE IF NOT EXISTS change_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            at TEXT NOT NULL,
            category TEXT NOT NULL,
            action TEXT NOT NULL,
            summary TEXT NOT NULL,
            room TEXT,
            start_date TEXT,
            end_date TEXT,
            value TEXT,
            source TEXT,
            actor TEXT,
            success INTEGER NOT NULL DEFAULT 1,
            details TEXT
        )""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_change_log_at ON change_log(at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_change_log_dates ON change_log(start_date, end_date)")
    return conn


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _iso(day):
    """Accepts 'YYYY-MM-DD', 'YYYY/MM/DD', 'MM/DD/YYYY' or a date; returns 'YYYY-MM-DD'."""
    if day is None:
        return None
    if hasattr(day, "strftime"):
        return day.strftime("%Y-%m-%d")
    s = str(day)
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%m/%d/%Y"):
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return s


def record(category, action, summary, *, room=None, start=None, end=None, value=None,
           source=None, actor=None, success=True, details=None):
    """Appends one entry. Never raises. Returns the new id, or None on failure."""
    try:
        with _lock, closing(_connect()) as conn, conn:
            cur = conn.execute(
                "INSERT INTO change_log (at, category, action, summary, room, start_date, end_date,"
                " value, source, actor, success, details) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (_now(), category, action, summary, room, _iso(start), _iso(end or start),
                 None if value is None else str(value), source, actor, 1 if success else 0,
                 json.dumps(details, default=str) if details is not None else None))
            return cur.lastrowid
    except Exception as exc:  # never let the audit trail break a push
        print(f"[change_log] could not record {category}/{action}: {exc}")
        return None


def list_entries(*, category=None, stay_date=None, since=None, limit=100, offset=0):
    """Newest first. stay_date filters to entries whose date range covers it."""
    limit = max(1, min(int(limit), MAX_LIMIT))
    where, params = [], []
    if category:
        where.append("category = ?")
        params.append(category)
    if stay_date:
        where.append("start_date <= ? AND end_date >= ?")
        params += [stay_date, stay_date]
    if since:
        where.append("at >= ?")
        params.append(since)
    clause = f" WHERE {' AND '.join(where)}" if where else ""
    with _lock, closing(_connect()) as conn:
        total = conn.execute(f"SELECT COUNT(*) FROM change_log{clause}", params).fetchone()[0]
        rows = conn.execute(f"SELECT * FROM change_log{clause} ORDER BY id DESC LIMIT ? OFFSET ?",
                            params + [limit, int(offset)]).fetchall()
    entries = []
    for r in rows:
        e = dict(r)
        e["success"] = bool(e["success"])
        e["details"] = json.loads(e["details"]) if e["details"] else None
        entries.append(e)
    return {"entries": entries, "total": total}
