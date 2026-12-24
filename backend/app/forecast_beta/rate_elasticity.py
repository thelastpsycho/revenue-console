"""Rate what-if - LEARNING ONLY. Not for pricing decisions yet.

Learns how pickup reacts when BAR moves, so that after a few months there is
real evidence behind "what happens if we drop late February from BAR7 to
BAR9?". Until each cell has enough rate changes (MIN_CHANGES_PER_CELL), the
what-if refuses to answer and says how many it has seen.

Guardrails (same as the rest of app/forecast_beta): read-only towards every
live database; writes only to forecast_beta.db; nothing here is imported by
the yield engine, the pipeline or the BAR/allotment updaters, and nothing
here ever pushes a rate anywhere.

1. Capture (capture_daily) - once per hotel day:
   - snapshot today's BAR per stay date for Deluxe/Premiere from the live
     yield engine's output table (inventory_allocation.db, read-only);
   - diff against the previous snapshot -> a rate-change event;
   - also turn pushed BAR moves already parsed from the Fast Pipeline run
     logs (bar_history) into events, which backfills history.
   Each event keeps its context: stay date, room type, day it changed, lead
   time, weekday, season tier, BAR before -> after.

2. Measure (measure_events) - once an event's 7-day window has passed:
   treated pickup = rooms on the books for that night 7 days after the
   change minus on the change day (booking_events reconstruction, the same
   as the forecast beta's training rows). Control = the average pickup over
   the SAME calendar window of comparable nights whose BAR did not change:
   same room type, same lead-time group, same weekday, same season tier,
   stay date within +/-CONTROL_SPAN_DAYS (falling back to the same day type -
   Fri/Sat vs Sun-Thu - when fewer than MIN_CONTROL_NIGHTS share the
   weekday). Effect = treated - control.

3. Learn (learned_table) - per season tier x lead-time group: number of
   changes, median effect in rooms per BAR step, and % vs control per step.
   BAR steps count by the level number: a higher number is a cheaper BAR,
   so BAR7 -> BAR9 is +2 steps (cheaper) and BAR5 -> BAR3 is -2 (dearer).
"""

import re
import sqlite3
import statistics
import threading
from datetime import date, datetime, timedelta, timezone

from ..infrastructure.paths import get_data_path
from ..revenue import booking_events as be
from ..revenue import season_calendar
from . import bar_history
from . import dataset
from . import db as beta_db

ROOM_TYPES = ("Deluxe Room", "Premiere Room")
WINDOW_DAYS = 7
CONTROL_SPAN_DAYS = 28
MIN_CHANGES_PER_CELL = 20
MIN_CONTROL_NIGHTS = 3
LEAD_GROUPS = ((0, 7, "0-7 days"), (8, 30, "8-30 days"), (31, 60, "31-60 days"), (61, 10_000, "61+ days"))
SEASONS = ("Peak", "High", "Shoulder", "Normal")
LABEL = "Learning - don't use for decisions yet"

_LIVE_COLUMNS = {"Deluxe Room": "Deluxe BAR Rate", "Premiere Room": "Premiere BAR Rate"}


def _ensure_tables(conn):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS rate_bar_snapshots (
            snapshot_date TEXT NOT NULL,
            stay_date TEXT NOT NULL,
            room_type TEXT NOT NULL,
            bar TEXT NOT NULL,
            PRIMARY KEY (snapshot_date, stay_date, room_type)
        );
        CREATE TABLE IF NOT EXISTS rate_change_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            stay_date TEXT NOT NULL,
            room_type TEXT NOT NULL,
            changed_on TEXT NOT NULL,
            lead_days INTEGER NOT NULL,
            weekday INTEGER NOT NULL,
            season TEXT,
            bar_before TEXT NOT NULL,
            bar_after TEXT NOT NULL,
            steps INTEGER NOT NULL,
            source TEXT NOT NULL,
            measured_at TEXT,
            treated_pickup REAL,
            control_pickup REAL,
            control_nights INTEGER,
            control_match TEXT,
            effect_rooms REAL,
            UNIQUE (stay_date, room_type, changed_on)
        );
        CREATE INDEX IF NOT EXISTS idx_rate_events_changed ON rate_change_events(changed_on);
        CREATE TABLE IF NOT EXISTS rate_learning_meta (key TEXT PRIMARY KEY, value TEXT);
    """)


class _Conn:
    """beta_db.db() plus this module's tables."""
    def __enter__(self):
        self._ctx = beta_db.db()
        conn = self._ctx.__enter__()
        _ensure_tables(conn)
        return conn

    def __exit__(self, *exc):
        return self._ctx.__exit__(*exc)


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def bar_number(bar):
    m = re.search(r"(\d+)", bar or "")
    return int(m.group(1)) if m else None


def day_type(weekday):
    return "weekend" if weekday in (4, 5) else "weekday"


def lead_group(days):
    for lo, hi, label in LEAD_GROUPS:
        if lo <= days <= hi:
            return label
    return LEAD_GROUPS[0][2]


def _get_meta(conn, key):
    row = conn.execute("SELECT value FROM rate_learning_meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def _set_meta(conn, key, value):
    conn.execute("INSERT OR REPLACE INTO rate_learning_meta (key, value) VALUES (?, ?)", (key, value))


def _live_bars():
    """{(stay_date, room_type): bar} from the yield engine's last output (read-only)."""
    path = get_data_path("inventory_allocation.db")
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    except sqlite3.OperationalError:
        return {}
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            'SELECT Date, "Deluxe BAR Rate", "Premiere BAR Rate" FROM daily_inventory_allocation').fetchall()
    except sqlite3.OperationalError:
        return {}
    finally:
        conn.close()
    out = {}
    for r in rows:
        for room_type, col in _LIVE_COLUMNS.items():
            if r[col]:
                out[(str(r["Date"])[:10], room_type)] = str(r[col]).replace(" ", "")
    return out


def _add_event(conn, stay_date, room_type, changed_on, before, after, source, periods):
    b, a = bar_number(before), bar_number(after)
    if b is None or a is None or a == b:
        return False
    stay = date.fromisoformat(stay_date)
    changed = date.fromisoformat(changed_on)
    lead = (stay - changed).days
    if lead < 0:
        return False
    # The same move can arrive twice - from the pipeline log (exact day) and
    # from the next daily snapshot (up to a day later). Count it once.
    near = [(changed - timedelta(days=d)).isoformat() for d in (-1, 0, 1)]
    if conn.execute("SELECT 1 FROM rate_change_events WHERE stay_date = ? AND room_type = ? AND bar_after = ?"
                    " AND changed_on IN (?,?,?)", (stay_date, room_type, f"BAR{a}", *near)).fetchone():
        return False
    cur = conn.execute("""
        INSERT OR IGNORE INTO rate_change_events (stay_date, room_type, changed_on, lead_days, weekday, season,
            bar_before, bar_after, steps, source) VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (stay_date, room_type, changed_on, lead, stay.weekday(),
         season_calendar.tier_for_date(stay, periods), f"BAR{b}", f"BAR{a}", a - b, source))
    return cur.rowcount > 0


def capture_snapshot(today=None, live=None):
    """Stores today's BAR per future stay date and records a change event for
    every night whose BAR differs from the previous snapshot."""
    today = today or be._today()
    live = _live_bars() if live is None else live
    periods = season_calendar.build_lookup()
    today_s = today.isoformat()
    new_events = 0
    with _Conn() as conn:
        prev_day = conn.execute(
            "SELECT MAX(snapshot_date) d FROM rate_bar_snapshots WHERE snapshot_date < ?", (today_s,)).fetchone()["d"]
        prev = {}
        if prev_day:
            prev = {(r["stay_date"], r["room_type"]): r["bar"] for r in conn.execute(
                "SELECT stay_date, room_type, bar FROM rate_bar_snapshots WHERE snapshot_date = ?", (prev_day,))}
        for (stay_date, room_type), bar in live.items():
            if stay_date < today_s:
                continue
            conn.execute("INSERT OR REPLACE INTO rate_bar_snapshots VALUES (?,?,?,?)",
                         (today_s, stay_date, room_type, bar))
            before = prev.get((stay_date, room_type))
            if before and _add_event(conn, stay_date, room_type, today_s, before, bar, "snapshot", periods):
                new_events += 1
        if not _get_meta(conn, "learningSince"):
            _set_meta(conn, "learningSince", today_s)
    return new_events


def events_from_bar_history():
    """Pushed BAR moves already parsed from the pipeline logs -> events
    (backfills history from before this module existed)."""
    periods = season_calendar.build_lookup()
    last = {}
    new_events = 0
    rows = sorted((r for r in bar_history.list_history() if r.get("pushed") and r.get("run_started_at")),
                  key=lambda r: (r["stay_date"], r["room_type"], r["run_id"]))
    with _Conn() as conn:
        for r in rows:
            key = (r["stay_date"], r["room_type"])
            changed_on = r["run_started_at"][:10]
            before = last.get(key)
            if before and before != r["final_bar"]:
                if _add_event(conn, r["stay_date"], r["room_type"], changed_on, before, r["final_bar"],
                              "pipeline_log", periods):
                    new_events += 1
            last[key] = r["final_bar"]
    return new_events


def _changed_nights(conn, room_type, start, end):
    """{stay_date: [changed_on, ...]} for nights with a recorded change."""
    out = {}
    for r in conn.execute("SELECT stay_date, changed_on FROM rate_change_events WHERE room_type = ?"
                          " AND stay_date BETWEEN ? AND ?", (room_type, start, end)):
        out.setdefault(r["stay_date"], []).append(r["changed_on"])
    return out


def _known_bar_nights(conn, room_type, start, end):
    """Nights with any BAR record (snapshot or pipeline log) - controls must
    be nights we know the BAR of, not just nights we have no change for."""
    known = {r["stay_date"] for r in conn.execute(
        "SELECT DISTINCT stay_date FROM rate_bar_snapshots WHERE room_type = ? AND stay_date BETWEEN ? AND ?",
        (room_type, start, end))}
    known |= {h["stay_date"] for h in bar_history.list_history(start, end, room_type)}
    return known


def measure_events(today=None, lookup_factory=dataset.build_lookup, coverage_from=None):
    """Measures every unmeasured event whose window has finished. Changes
    made before the booking cache's coverage can't be measured honestly and
    are marked measured with no effect."""
    today = today or be._today()
    with _Conn() as conn:
        pending = [dict(r) for r in conn.execute(
            "SELECT * FROM rate_change_events WHERE measured_at IS NULL AND changed_on <= ?",
            ((today - timedelta(days=WINDOW_DAYS)).isoformat(),))]
    if not pending:
        return 0
    if coverage_from is None:
        coverage_from = be.status().get("coverageFrom") or ""
    periods = season_calendar.build_lookup()
    stays = [date.fromisoformat(ev["stay_date"]) for ev in pending]
    lookup = lookup_factory(min(stays) - timedelta(days=CONTROL_SPAN_DAYS),
                            max(stays) + timedelta(days=CONTROL_SPAN_DAYS))
    known_cache, changed_cache = {}, {}
    for ev in pending:
        if ev["changed_on"] < coverage_from:
            with _Conn() as conn:
                conn.execute("UPDATE rate_change_events SET measured_at = ?, control_nights = 0 WHERE id = ?",
                             (_now(), ev["id"]))
            continue
        stay = date.fromisoformat(ev["stay_date"])
        changed = date.fromisoformat(ev["changed_on"])
        window_end = min(changed + timedelta(days=WINDOW_DAYS), stay, today)
        span_start = stay - timedelta(days=CONTROL_SPAN_DAYS)
        span_end = stay + timedelta(days=CONTROL_SPAN_DAYS)
        rt = ev["room_type"]
        a0, a1 = ev["changed_on"], window_end.isoformat()
        treated = lookup.rooms(ev["stay_date"], a1, rt) - lookup.rooms(ev["stay_date"], a0, rt)
        if rt not in known_cache:
            lo, hi = (min(stays) - timedelta(days=CONTROL_SPAN_DAYS)).isoformat(), \
                (max(stays) + timedelta(days=CONTROL_SPAN_DAYS)).isoformat()
            with _Conn() as conn:
                changed_cache[rt] = _changed_nights(conn, rt, lo, hi)
                known_cache[rt] = _known_bar_nights(conn, rt, lo, hi)
        changed_map, known = changed_cache[rt], known_cache[rt]
        group = lead_group(ev["lead_days"])
        same_weekday, same_daytype = [], []
        day = span_start
        while day <= span_end:
            cand = day
            d = day.isoformat()
            day += timedelta(days=1)
            if d == ev["stay_date"] or d not in known:
                continue
            if day_type(cand.weekday()) != day_type(ev["weekday"]) or cand < window_end:
                continue
            if lead_group((cand - changed).days) != group:
                continue
            if season_calendar.tier_for_date(cand, periods) != ev["season"]:
                continue
            if any(a0 <= c <= a1 for c in changed_map.get(d, [])):
                continue
            pickup = lookup.rooms(d, a1, rt) - lookup.rooms(d, a0, rt)
            same_daytype.append(pickup)
            if cand.weekday() == ev["weekday"]:
                same_weekday.append(pickup)
        # Same weekday is preferred; within +/-4 weeks and one lead group there
        # are often only 1-3 such nights, so fall back to the same day type
        # (Fri/Sat vs Sun-Thu) and record which match was used.
        if len(same_weekday) >= MIN_CONTROL_NIGHTS:
            controls, match = same_weekday, "weekday"
        else:
            controls, match = same_daytype, "dayType"
        with _Conn() as conn:
            if len(controls) < MIN_CONTROL_NIGHTS:
                conn.execute("UPDATE rate_change_events SET measured_at = ?, treated_pickup = ?, control_nights = ?"
                             " WHERE id = ?", (_now(), treated, len(controls), ev["id"]))
            else:
                control = statistics.fmean(controls)
                conn.execute("""UPDATE rate_change_events SET measured_at = ?, treated_pickup = ?, control_pickup = ?,
                    control_nights = ?, control_match = ?, effect_rooms = ? WHERE id = ?""",
                             (_now(), treated, control, len(controls), match, treated - control, ev["id"]))
    return len(pending)


def capture_daily(today=None):
    """The once-a-day learning job. Safe to call on every scheduler tick: it
    does the work at most once per hotel day and never raises."""
    today = today or be._today()
    try:
        with _Conn() as conn:
            if _get_meta(conn, "lastCaptureDay") == today.isoformat():
                return {"skipped": True}
        bar_history.parse_pending()
        result = {"snapshotEvents": capture_snapshot(today), "logEvents": events_from_bar_history(),
                  "measured": measure_events(today)}
        with _Conn() as conn:
            _set_meta(conn, "lastCaptureDay", today.isoformat())
            _set_meta(conn, "lastCaptureAt", _now())
            _set_meta(conn, "lastCaptureError", "")
        return result
    except Exception as exc:  # learning must never break the scheduler or the sync
        try:
            with _Conn() as conn:
                _set_meta(conn, "lastCaptureError", f"{type(exc).__name__}: {exc}")
        except Exception:
            pass
        return {"error": f"{type(exc).__name__}: {exc}"}


_capture_lock = threading.Lock()


def start_daily_capture_if_due(today=None):
    """Called from the scheduler tick (every ~30s). Starts capture_daily in
    a background thread at most once per hotel day, so the tick itself
    stays fast and nothing here can fail it."""
    try:
        today = today or be._today()
        with _Conn() as conn:
            if _get_meta(conn, "lastCaptureDay") == today.isoformat():
                return False
        if not _capture_lock.acquire(blocking=False):
            return False

        def run():
            try:
                capture_daily(today)
            finally:
                _capture_lock.release()

        threading.Thread(target=run, name="rate-elasticity-capture", daemon=True).start()
        return True
    except Exception as exc:
        print(f"Rate what-if learning capture check failed: {exc}")
        return False


def _measured_events(conn, room_type=None):
    q = "SELECT * FROM rate_change_events WHERE effect_rooms IS NOT NULL AND steps != 0"
    params = ()
    if room_type:
        q += " AND room_type = ?"
        params = (room_type,)
    return [dict(r) for r in conn.execute(q, params)]


def _cell(events):
    n = len(events)
    per_step = [e["effect_rooms"] / e["steps"] for e in events]
    pct = [(e["effect_rooms"] / max(e["control_pickup"], 1.0)) * 100 / e["steps"] for e in events]
    return {
        "changes": n,
        "needed": MIN_CHANGES_PER_CELL,
        "enoughData": n >= MIN_CHANGES_PER_CELL,
        "roomsPerCheaperStep": round(statistics.median(per_step), 2) if per_step else None,
        "pctPerCheaperStep": round(statistics.median(pct), 1) if pct else None,
    }


def learned_table(room_type=None):
    with _Conn() as conn:
        events = _measured_events(conn, room_type)
    cells = []
    for season in SEASONS:
        for _, _, group in LEAD_GROUPS:
            subset = [e for e in events if e["season"] == season and lead_group(e["lead_days"]) == group]
            cells.append({"season": season, "leadGroup": group, **_cell(subset)})
    return cells


def status(room_type=None):
    with _Conn() as conn:
        q = "SELECT COUNT(*) n, SUM(measured_at IS NOT NULL) m, SUM(effect_rooms IS NOT NULL) e FROM rate_change_events"
        params = ()
        if room_type:
            q += " WHERE room_type = ?"
            params = (room_type,)
        row = conn.execute(q, params).fetchone()
        meta = {k: _get_meta(conn, k) for k in ("learningSince", "lastCaptureAt", "lastCaptureError")}
        recent = [dict(r) for r in conn.execute(
            "SELECT stay_date, room_type, changed_on, lead_days, season, bar_before, bar_after, steps, source,"
            " treated_pickup, control_pickup, control_nights, control_match, effect_rooms FROM rate_change_events"
            + (" WHERE room_type = ?" if room_type else "") + " ORDER BY changed_on DESC, id DESC LIMIT 25", params)]
    return {
        "label": LABEL,
        "learningOnly": True,
        "learningSince": meta["learningSince"],
        "lastCaptureAt": meta["lastCaptureAt"],
        "lastCaptureError": meta["lastCaptureError"] or None,
        "changesSeen": row["n"] or 0,
        "changesMeasured": row["m"] or 0,
        "changesUsable": row["e"] or 0,
        "minChangesPerCell": MIN_CHANGES_PER_CELL,
        "windowDays": WINDOW_DAYS,
        "table": learned_table(room_type),
        "recentChanges": recent,
        "method": ("Each BAR change is compared with similar nights whose BAR stayed put (same room type, "
                   "weekday - or weekend/weekday when too few share it - season and lead-time group, "
                   "within 4 weeks), over the same 7 days. "
                   "A higher BAR number is cheaper, so BAR7 -> BAR9 is two cheaper steps."),
    }


def what_if(start, end, room_type, target_bar, today=None):
    """Estimated 7-day pickup change if [start, end] moved to target_bar.
    Answers only for nights whose cell has enough measured changes."""
    today = today or be._today()
    target = bar_number(target_bar)
    if target is None:
        raise ValueError("targetBar must look like BAR7")
    if room_type not in ROOM_TYPES:
        raise ValueError(f"roomType must be one of {', '.join(ROOM_TYPES)}")
    s, e = date.fromisoformat(start), date.fromisoformat(end)
    if e < s or (e - s).days > 120:
        raise ValueError("Pick a range of up to 120 nights, end after start")
    periods = season_calendar.build_lookup()
    with _Conn() as conn:
        events = _measured_events(conn, room_type)
    cells = {}
    for ev in events:
        cells.setdefault((ev["season"], lead_group(ev["lead_days"])), []).append(ev)
    live = _live_bars()
    nights, answered = [], 0
    total_rooms = 0.0
    day = s
    while day <= e:
        d = day.isoformat()
        season = season_calendar.tier_for_date(day, periods)
        group = lead_group(max(0, (day - today).days))
        cell = _cell(cells.get((season, group), []))
        current = live.get((d, room_type))
        steps = target - bar_number(current) if current else None
        row = {"date": d, "season": season, "leadGroup": group, "currentBar": current,
               "targetBar": f"BAR{target}", "steps": steps, "changesInCell": cell["changes"]}
        if not current:
            row["estimate"] = None
            row["reason"] = "No current BAR for this night in the last pipeline run"
        elif not cell["enoughData"]:
            row["estimate"] = None
            row["reason"] = f"Not enough data yet ({cell['changes']} of {MIN_CHANGES_PER_CELL} changes)"
        else:
            est = cell["roomsPerCheaperStep"] * steps
            row["estimate"] = round(est, 1)
            total_rooms += est
            answered += 1
        nights.append(row)
        day += timedelta(days=1)
    return {
        "label": LABEL,
        "learningOnly": True,
        "nights": nights,
        "nightsAnswered": answered,
        "estimatedExtraRoomNights7d": round(total_rooms, 1) if answered else None,
        "message": (None if answered else
                    "Not enough rate changes learned yet for these nights - this estimate isn't available."),
    }
