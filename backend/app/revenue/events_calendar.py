"""Events calendar in events_calendar.db (runtime data dir): what's happening
on a date - Nyepi, Imlek, Ramadan, Lebaran, school holidays, conferences.

Informational only. Unlike season_calendar.py (whose named ranges set the
yield engine's season tier, and so BAR floors), nothing here changes BAR,
allotment or season tiers - events only explain dates on pace and the
forecast. The two are kept separate on purpose.

Year-over-year matching: an event may carry a `series` key (e.g. "ramadan").
Events sharing a series in different years are the same event, so pace and
the forecast can say "last year Ramadan was 23 Feb - 23 Mar" next to a date,
even though Ramadan moves about 11 days earlier every year.

Nothing is seeded - the operator enters each year's dates by hand.
"""

import re
import sqlite3
import threading
from contextlib import contextmanager
from datetime import date, datetime, timedelta

from ..infrastructure.paths import get_data_path

DB_FILE = "events_calendar.db"

CATEGORIES = ("holiday", "religious", "school_holiday", "event", "other")
CATEGORY_LABELS = {"holiday": "Public holiday", "religious": "Religious", "school_holiday": "School holiday",
                   "event": "Event / conference", "other": "Other"}
MAX_NAME_LENGTH = 120
MAX_NOTE_LENGTH = 500
MAX_MARKETS = 12
MAX_SPAN_DAYS = 120
MAX_RANGE_DAYS = 3 * 366
_SERIES_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")

_lock = threading.Lock()


class ValidationError(ValueError):
    pass


def _connect():
    conn = sqlite3.connect(get_data_path(DB_FILE))
    conn.row_factory = sqlite3.Row
    conn.execute("""
        CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            start_date TEXT NOT NULL,
            end_date TEXT NOT NULL,
            category TEXT NOT NULL,
            markets TEXT NOT NULL DEFAULT '',
            series TEXT,
            note TEXT NOT NULL DEFAULT ''
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_events_dates ON events(start_date, end_date)")
    return conn


@contextmanager
def _db():
    conn = _connect()
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def _event(row):
    return {"id": row["id"], "name": row["name"], "startDate": row["start_date"], "endDate": row["end_date"],
            "category": row["category"], "markets": [m for m in row["markets"].split(",") if m],
            "series": row["series"], "note": row["note"]}


def _parse_date(value, label):
    if not isinstance(value, str):
        raise ValidationError(f"{label} must be a date")
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        raise ValidationError(f"{label} must be a valid date (YYYY-MM-DD)")


def series_key(text):
    """'Lunar New Year' -> 'lunar-new-year'."""
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")[:40]


def _clean(data):
    if not isinstance(data, dict):
        raise ValidationError("Event must be an object")
    name = data.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValidationError("Name is required")
    name = name.strip()
    if len(name) > MAX_NAME_LENGTH:
        raise ValidationError(f"Name can be at most {MAX_NAME_LENGTH} characters")
    start = _parse_date(data.get("startDate"), "Start date")
    end = _parse_date(data.get("endDate") or data.get("startDate"), "End date")
    if end < start:
        raise ValidationError("End date is before the start date")
    if (end - start).days + 1 > MAX_SPAN_DAYS:
        raise ValidationError(f"An event can cover at most {MAX_SPAN_DAYS} days")
    category = data.get("category") or "other"
    if category not in CATEGORIES:
        raise ValidationError(f"Category must be one of {', '.join(CATEGORIES)}")
    markets = data.get("markets") or []
    if isinstance(markets, str):
        markets = [m for m in re.split(r"[,\s]+", markets) if m]
    if not isinstance(markets, list) or len(markets) > MAX_MARKETS:
        raise ValidationError(f"Markets must be a list of at most {MAX_MARKETS} codes")
    clean_markets = []
    for m in markets:
        if not isinstance(m, str) or not re.fullmatch(r"[A-Za-z][A-Za-z ]{0,19}", m.strip()):
            raise ValidationError("Each market must be a short code or name, e.g. AU, CN, Domestic")
        if m.strip().upper() not in clean_markets:
            clean_markets.append(m.strip().upper())
    series = data.get("series")
    series = series_key(series) if isinstance(series, str) and series.strip() else None
    if series is not None and not _SERIES_RE.fullmatch(series):
        raise ValidationError("Series must be a short key like 'ramadan' or 'imlek'")
    note = data.get("note") or ""
    if not isinstance(note, str) or len(note) > MAX_NOTE_LENGTH:
        raise ValidationError(f"Note must be text of at most {MAX_NOTE_LENGTH} characters")
    return {"name": name, "start_date": start.isoformat(), "end_date": end.isoformat(), "category": category,
            "markets": ",".join(clean_markets), "series": series, "note": note.strip()}


def list_events(start=None, end=None):
    """All events, or those overlapping start..end (dates or ISO strings), by start date."""
    with _lock, _db() as conn:
        if start or end:
            rows = conn.execute(
                "SELECT * FROM events WHERE end_date >= ? AND start_date <= ? ORDER BY start_date, name",
                (str(start or "0000-01-01"), str(end or "9999-12-31"))).fetchall()
        else:
            rows = conn.execute("SELECT * FROM events ORDER BY start_date, name").fetchall()
        return [_event(r) for r in rows]


def add_event(data):
    c = _clean(data)
    with _lock, _db() as conn:
        cur = conn.execute(
            "INSERT INTO events (name, start_date, end_date, category, markets, series, note)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (c["name"], c["start_date"], c["end_date"], c["category"], c["markets"], c["series"], c["note"]))
        return _event(conn.execute("SELECT * FROM events WHERE id = ?", (cur.lastrowid,)).fetchone())


def update_event(event_id, data):
    """Returns the updated event, or None if it doesn't exist."""
    c = _clean(data)
    with _lock, _db() as conn:
        cur = conn.execute(
            "UPDATE events SET name = ?, start_date = ?, end_date = ?, category = ?, markets = ?, series = ?,"
            " note = ? WHERE id = ?",
            (c["name"], c["start_date"], c["end_date"], c["category"], c["markets"], c["series"], c["note"],
             event_id))
        if not cur.rowcount:
            return None
        return _event(conn.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone())


def delete_event(event_id):
    with _lock, _db() as conn:
        return conn.execute("DELETE FROM events WHERE id = ?", (event_id,)).rowcount > 0


def _year_back(day):
    try:
        return day.replace(year=day.year - 1)
    except ValueError:  # 29 Feb
        return day - timedelta(days=365)


def events_by_date(start, end):
    """{'YYYY-MM-DD': [event + lastYear, ...]} for every date in start..end.

    lastYear is the same-series event that started in the previous year
    (closest to one year earlier), or None - so a Ramadan date this year
    points at last year's Ramadan, wherever it fell."""
    start = date.fromisoformat(start) if isinstance(start, str) else start
    end = date.fromisoformat(end) if isinstance(end, str) else end
    if end < start:
        raise ValidationError("End date is before the start date")
    if (end - start).days >= MAX_RANGE_DAYS:
        raise ValidationError(f"Pick at most {MAX_RANGE_DAYS} days")
    window = list_events(start, end)
    series = {e["series"] for e in window if e["series"]}
    previous = {}
    if series:
        with _lock, _db() as conn:
            rows = conn.execute(
                f"SELECT * FROM events WHERE series IN ({','.join('?' * len(series))}) ORDER BY start_date",
                tuple(series)).fetchall()
        for row in rows:
            previous.setdefault(row["series"], []).append(_event(row))
    out = {}
    for e in window:
        last_year = None
        if e["series"]:
            this_start = date.fromisoformat(e["startDate"])
            target = _year_back(this_start)
            candidates = [p for p in previous.get(e["series"], [])
                          if date.fromisoformat(p["startDate"]).year == this_start.year - 1]
            if candidates:
                best = min(candidates, key=lambda p: abs((date.fromisoformat(p["startDate"]) - target).days))
                last_year = {"name": best["name"], "startDate": best["startDate"], "endDate": best["endDate"]}
        tagged = {**e, "lastYear": last_year}
        day = max(start, date.fromisoformat(e["startDate"]))
        last = min(end, date.fromisoformat(e["endDate"]))
        while day <= last:
            out.setdefault(day.isoformat(), []).append(tagged)
            day += timedelta(days=1)
    return out
