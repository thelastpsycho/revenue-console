"""Phase 0: backfills a per-date, per-room-type BAR history from the Fast
Pipeline's run logs (fast_pipeline_logs.db / pipeline_log_entries) - the only
place the per-date decisions survive, since daily_inventory_allocation is
overwritten every run and bar_last_applied.json only keeps the latest value.

Two log-line shapes carry the data, both printed verbatim today:
- yield step (revenue/yield_engine.py's adjust_bar_rate):
    "2026-12-10 Deluxe Room: Remaining 12 (Low) → BAR4 to BAR3"
    "2026-12-10 Deluxe Room: Remaining 40 (Moderate/High) → BAR4"   (no change)
- BAR push step (integrations/dedge/bar_updater.py):
    "[DELUXE-ROOM - Deluxe Room] BAR 3  (4 ranges: 2026-12-10->2026-12-13)"
    "  Applied BAR 3 to DELUXE-ROOM - Deluxe Room successfully"

Lines that look like one of these shapes but don't fully match are counted
and stored verbatim in bar_history_parse_errors instead of being guessed at.
Only Deluxe and Premiere go through the yield matrix/BAR push today, so
history is limited to those two room types.
"""

import re
from datetime import date, datetime, timedelta, timezone

from . import db as beta_db

YIELD_LINE = re.compile(
    r"^(?P<date>\d{4}-\d{2}-\d{2})\s+(?P<room_type>Deluxe Room|Premiere Room):\s+"
    r"Remaining\s+(?P<remaining>-?\d+(?:\.\d+)?)\s+\((?P<band>Very Low|Low|Moderate/High)\)\s+"
    r"→\s+(?P<base_bar>BAR\d+)(?:\s+to\s+(?P<final_bar>BAR\d+))?$"
)
PUSH_RANGES_LINE = re.compile(
    r"^\[(?P<room_label>[^\]]+)\]\s+(?P<level_label>BAR\s*\d+)\s+\(\d+\s+ranges:\s+(?P<ranges>.+)\)$"
)
APPLIED_LINE = re.compile(
    r"^Applied\s+(?P<level_label>BAR\s*\d+)\s+to\s+(?P<room_label>.+?)\s+successfully$"
)
RANGE_ITEM = re.compile(r"(\d{4}-\d{2}-\d{2})->(\d{4}-\d{2}-\d{2})")

_ROOM_LABEL_MARKERS = (("Deluxe", "Deluxe Room"), ("Premiere", "Premiere Room"))


def _room_type_from_label(label):
    for marker, room_type in _ROOM_LABEL_MARKERS:
        if marker in label:
            return room_type
    return None


def _normalize_bar(level_label):
    digits = re.sub(r"\D", "", level_label)
    return f"BAR{digits}" if digits else None


def _expand_ranges(text):
    dates = []
    for start_str, end_str in RANGE_ITEM.findall(text):
        day, end = date.fromisoformat(start_str), date.fromisoformat(end_str)
        while day <= end:
            dates.append(day.isoformat())
            day += timedelta(days=1)
    return dates


def _looks_relevant(message):
    """Heuristic for "this was probably a yield/push line we failed to fully
    parse" vs. ordinary pipeline chatter that bar_history has no use for."""
    return (("Remaining" in message and "→" in message) or
            (message.startswith("[") and "ranges:" in message) or
            message.startswith("Applied"))


def parse_log_entries(log_entries):
    """(yield_rows, pushed, unparsed) from one run's ordered log entries.
    yield_rows: {(stay_date, room_type): {remaining, scarcity_band, base_bar, final_bar}}
    pushed: [(stay_date, room_type, bar_rate), ...]
    unparsed: [message, ...]
    """
    yield_rows = {}
    pushed = []
    unparsed = []
    pending_push = None  # (room_type, bar_rate, [stay_date, ...])

    for entry in log_entries:
        message = (entry.get("message") or "").strip()
        if not message:
            continue

        match = YIELD_LINE.match(message)
        if match:
            final_bar = match.group("final_bar") or match.group("base_bar")
            yield_rows[(match.group("date"), match.group("room_type"))] = {
                "remaining": int(float(match.group("remaining"))),
                "scarcity_band": match.group("band"),
                "base_bar": match.group("base_bar"),
                "final_bar": final_bar,
            }
            continue

        match = PUSH_RANGES_LINE.match(message)
        if match:
            room_type = _room_type_from_label(match.group("room_label"))
            bar_rate = _normalize_bar(match.group("level_label"))
            dates = _expand_ranges(match.group("ranges"))
            if room_type and bar_rate and dates:
                pending_push = (room_type, bar_rate, dates)
            else:
                unparsed.append(message)
            continue

        match = APPLIED_LINE.match(message)
        if match:
            room_type = _room_type_from_label(match.group("room_label"))
            bar_rate = _normalize_bar(match.group("level_label"))
            if pending_push and pending_push[0] == room_type and pending_push[1] == bar_rate:
                pushed.extend((d, room_type, bar_rate) for d in pending_push[2])
            else:
                unparsed.append(message)
            pending_push = None
            continue

        if _looks_relevant(message):
            unparsed.append(message)

    return yield_rows, pushed, unparsed


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def parse_and_store_run(run_id, run_started_at, log_entries):
    """Parses one run's logs and upserts the result into bar_history. Safe to
    call again for an already-parsed run_id (e.g. a manual re-run) - rows are
    upserted by (run_id, stay_date, room_type), not duplicated."""
    yield_rows, pushed, unparsed = parse_log_entries(log_entries)
    with beta_db.db() as conn:
        for (stay_date, room_type), data in yield_rows.items():
            conn.execute("""
                INSERT INTO bar_history (run_id, run_started_at, stay_date, room_type,
                    remaining, scarcity_band, base_bar, final_bar, pushed)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)
                ON CONFLICT(run_id, stay_date, room_type) DO UPDATE SET
                    remaining = excluded.remaining, scarcity_band = excluded.scarcity_band,
                    base_bar = excluded.base_bar, final_bar = excluded.final_bar
            """, (run_id, run_started_at, stay_date, room_type, data["remaining"],
                  data["scarcity_band"], data["base_bar"], data["final_bar"]))
        for stay_date, room_type, bar_rate in pushed:
            updated = conn.execute(
                "UPDATE bar_history SET pushed = 1 WHERE run_id = ? AND stay_date = ? AND room_type = ?",
                (run_id, stay_date, room_type)).rowcount
            if not updated:
                # The push step confirmed a date the yield step didn't log
                # (e.g. an older run format) - keep the push confirmation anyway.
                conn.execute("""
                    INSERT INTO bar_history (run_id, run_started_at, stay_date, room_type, final_bar, pushed)
                    VALUES (?, ?, ?, ?, ?, 1)
                    ON CONFLICT(run_id, stay_date, room_type) DO UPDATE SET pushed = 1
                """, (run_id, run_started_at, stay_date, room_type, bar_rate))
        conn.execute(
            "INSERT OR REPLACE INTO bar_history_parsed_runs (run_id, parsed_at, unparsed_count) VALUES (?, ?, ?)",
            (run_id, _now(), len(unparsed)))
        conn.execute("DELETE FROM bar_history_parse_errors WHERE run_id = ?", (run_id,))
        conn.executemany("INSERT INTO bar_history_parse_errors (run_id, message) VALUES (?, ?)",
                         [(run_id, msg) for msg in unparsed])
    return {"runId": run_id, "yieldRows": len(yield_rows), "pushedRows": len(pushed), "unparsed": len(unparsed)}


def parse_pending(limit=500):
    """Parses every run not yet in bar_history_parsed_runs (oldest first, so
    an interrupted backfill resumes where it left off), skipping runs still
    in progress. Triggered on demand and by the nightly sync."""
    from ..pipeline import fast_pipeline_log_store as log_store

    with beta_db.db() as conn:
        parsed_ids = {row["run_id"] for row in conn.execute("SELECT run_id FROM bar_history_parsed_runs")}
    runs = [r for r in log_store.list_runs(limit=limit)
            if r["id"] not in parsed_ids and r["status"] != "running"]
    results = []
    for run in sorted(runs, key=lambda r: r["id"]):
        full_run = log_store.get_run(run["id"])
        logs = log_store.get_run_logs(run["id"])
        results.append(parse_and_store_run(run["id"], full_run["started_at"] if full_run else None, logs))
    return results


def list_history(start_date=None, end_date=None, room_type=None):
    query = "SELECT * FROM bar_history WHERE 1=1"
    params = []
    if start_date:
        query += " AND stay_date >= ?"
        params.append(start_date)
    if end_date:
        query += " AND stay_date <= ?"
        params.append(end_date)
    if room_type:
        query += " AND room_type = ?"
        params.append(room_type)
    query += " ORDER BY stay_date, room_type, run_id DESC"
    with beta_db.db() as conn:
        rows = conn.execute(query, params).fetchall()
    return [dict(r) for r in rows]


def parser_health():
    with beta_db.db() as conn:
        runs_parsed = conn.execute("SELECT COUNT(*) n FROM bar_history_parsed_runs").fetchone()["n"]
        total_unparsed = conn.execute("SELECT COALESCE(SUM(unparsed_count), 0) n FROM bar_history_parsed_runs").fetchone()["n"]
        recent_errors = [dict(r) for r in conn.execute(
            "SELECT run_id, message FROM bar_history_parse_errors ORDER BY id DESC LIMIT 20")]
    return {"runsParsed": runs_parsed, "totalUnparsedLines": total_unparsed, "recentErrors": recent_errors}
