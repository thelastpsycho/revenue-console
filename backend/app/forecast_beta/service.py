"""Orchestration for the forecast-beta routes: training, backtesting, the
shadow BAR comparison, alerts and model health. Every function here is
read-only towards every database except forecast_beta.db itself.

Training/backtesting over a real multi-month window touches enough
distinct (stay date, lead, as_of) combinations that it can run for minutes
against a large booking history - too long for a synchronous HTTP request
(nginx's own proxy timeout killed it in production at ~60s). start_train()/
start_backtest() run the job in a background thread and poll via
job_status(), the same pattern booking_events.start_sync() already uses."""

import sqlite3
import threading
from datetime import date, datetime, timedelta, timezone

from ..infrastructure.paths import get_data_path
from ..revenue import booking_events as be
from ..revenue import season_calendar
from . import backtest as beta_backtest
from . import bar_history
from . import dataset as beta_dataset
from . import model as beta_model
from . import shadow_bar

ROOM_TYPES = shadow_bar.ROOM_TYPES


def parse_bar_history():
    return bar_history.parse_pending()


def train_models(room_type=None, lead_buckets=beta_dataset.LEAD_BUCKETS, start_date=None, end_date=None):
    results = []
    for rt in ([room_type] if room_type else list(ROOM_TYPES)):
        rows = beta_dataset.build_training_rows(rt, start_date, end_date, lead_buckets)
        for lead in lead_buckets:
            bucket_rows = [r for r in rows if r["leadBucket"] == lead]
            summary = beta_model.train_lead_bucket(rt, lead, bucket_rows)
            results.append(summary or {"roomType": rt, "leadBucket": lead,
                                       "trainingRows": len(bucket_rows), "skipped": True})
    return results


def run_backtest(room_type=None, lead_buckets=beta_dataset.LEAD_BUCKETS, start_date=None, end_date=None):
    results = []
    for rt in ([room_type] if room_type else list(ROOM_TYPES)):
        rows = beta_dataset.build_training_rows(rt, start_date, end_date, lead_buckets)
        for lead in lead_buckets:
            result = beta_backtest.walk_forward(rows, rt, lead)
            if result:
                beta_backtest.store_result(result)
                results.append(result)
    return results


_job_lock = threading.Lock()
_job_status = {"running": False, "kind": None, "startedAt": None, "finishedAt": None,
               "results": None, "error": None}


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def job_status():
    with _job_lock:
        return dict(_job_status)


def _run_job(kind, fn, *args):
    error, results = None, None
    try:
        results = fn(*args)
    except Exception as exc:  # keep the status honest on anything unexpected, mirroring booking_events._run_sync
        error = f"{type(exc).__name__}: {exc}"
    with _job_lock:
        _job_status.update(running=False, finishedAt=_now(), results=results, error=error)


def _start_job(kind, fn, *args):
    """Starts `kind` ("train"/"backtest") in a background thread. Returns
    False (does not start a second job) if one is already running."""
    with _job_lock:
        if _job_status["running"]:
            return False
        _job_status.update(running=True, kind=kind, startedAt=_now(), finishedAt=None, results=None, error=None)
    threading.Thread(target=_run_job, args=(kind, fn, *args), daemon=True, name=f"forecast-beta-{kind}").start()
    return True


def start_train(room_type=None, lead_buckets=beta_dataset.LEAD_BUCKETS, start_date=None, end_date=None):
    return _start_job("train", train_models, room_type, lead_buckets, start_date, end_date)


def start_backtest(room_type=None, lead_buckets=beta_dataset.LEAD_BUCKETS, start_date=None, end_date=None):
    return _start_job("backtest", run_backtest, room_type, lead_buckets, start_date, end_date)


def _live_snapshot(start_date, end_date):
    """Reads the live yield engine's own output table (read-only) for
    Season, Occupancy and remaining inventory/BAR per date - the only source
    of the hotel's *current* demand picture this beta is allowed to touch."""
    conn = sqlite3.connect(get_data_path("inventory_allocation.db"))
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute("""
            SELECT Date, Season, Occupancy,
                   "Deluxe Remaining Inventory", "Deluxe BAR Rate",
                   "Premiere Remaining Inventory", "Premiere BAR Rate"
            FROM daily_inventory_allocation WHERE Date BETWEEN ? AND ? ORDER BY Date
        """, (start_date, end_date)).fetchall()
        return {r["Date"]: dict(r) for r in rows}
    except sqlite3.OperationalError:
        return {}  # yield engine hasn't been run yet - no live snapshot to compare against
    finally:
        conn.close()


def forecast_for_dates(start_date, end_date, room_type=None, lead_buckets=beta_dataset.LEAD_BUCKETS):
    """Today's forecast for each future/current stay date in range: OTB as
    of today, and the trained model's predicted final rooms (None if that
    lead bucket hasn't been trained yet)."""
    today = be._today()
    periods = season_calendar.build_lookup()
    coverage = be.status()["coverageFrom"]
    start, end = date.fromisoformat(start_date), date.fromisoformat(end_date)
    # Every row's OTB as_of works out to "today" (lead_days = day - today),
    # so the lookup only needs to cover [today, end] (plus its STLY range),
    # not [start, end] - a start_date far in the past would otherwise filter
    # in reservations never actually queried.
    lookup = beta_dataset.build_lookup(max(start, today), end)
    out = []
    for rt in ([room_type] if room_type else list(ROOM_TYPES)):
        models = beta_model.models_for_room_type(rt)  # one query, not one per row
        day = start
        while day <= end:
            stay_date = day.isoformat()
            lead_days = (day - today).days
            if lead_days >= 0:
                row = beta_dataset.build_row(stay_date, lead_days, rt, periods, coverage, lookup, today,
                                             include_outcome=False)
                if row is not None:
                    predicted_final = beta_model.predict_final_rooms_cached(models, row, lead_buckets)
                    capacity = shadow_bar.ROOM_CAPS.get(rt)
                    out.append({
                        "stayDate": stay_date, "roomType": rt, "leadDays": lead_days,
                        "otb": row["otb"], "pickup7d": row["pickup7d"],
                        "stlyOtb": row["stlyOtb"] if row["hasStly"] else None,
                        "predictedFinalRooms": predicted_final,
                        "predictedOccupancyPct": (predicted_final / capacity * 100)
                            if predicted_final is not None and capacity else None,
                        "modelAvailable": predicted_final is not None,
                    })
            day += timedelta(days=1)
    return out


def shadow_bar_for_range(start_date, end_date, room_type=None, lead_buckets=beta_dataset.LEAD_BUCKETS):
    """Live BAR (from the last pipeline run) vs. the shadow BAR the matrix
    would choose if it priced on the model's forecast instead - advisory
    only, matches apply_yield_matrix's Deluxe/Premiere BAR logic exactly
    (see shadow_bar.py). Forecast remaining inventory is approximated as
    capacity minus the predicted final rooms sold, not re-run through the
    release/allotment rules - a Phase 1b simplification, same as the plan."""
    forecasts = forecast_for_dates(start_date, end_date, room_type, lead_buckets)
    snapshot = _live_snapshot(start_date, end_date)
    out = []
    for f in forecasts:
        if not f["modelAvailable"]:
            continue
        live = snapshot.get(f["stayDate"])
        if not live or live.get("Season") is None:
            continue
        prefix = "Deluxe" if f["roomType"] == "Deluxe Room" else "Premiere"
        live_occupancy = live["Occupancy"]
        live_remaining = live[f"{prefix} Remaining Inventory"]
        capacity = shadow_bar.ROOM_CAPS[f["roomType"]]
        forecast_remaining = max(capacity - round(f["predictedFinalRooms"]), 0)
        comparison = shadow_bar.compare(
            f["roomType"], live["Season"], live_occupancy, live_remaining,
            f["predictedOccupancyPct"], forecast_remaining)
        comparison.update({"stayDate": f["stayDate"],
                           "liveBarRecorded": live[f"{prefix} BAR Rate"]})
        out.append(comparison)
    return out


def get_alerts(start_date, end_date, room_type=None, lead_buckets=beta_dataset.LEAD_BUCKETS):
    """Heuristic "look at these" list: dates where pickup over the trailing
    week already covers an unusually large (or nonexistent) share of the
    pickup the model still expects before the stay date - a quick signal
    for the beta page, not a statistically tuned anomaly detector."""
    alerts = []
    for f in forecast_for_dates(start_date, end_date, room_type, lead_buckets):
        if not f["modelAvailable"]:
            continue
        remaining_pickup_expected = f["predictedFinalRooms"] - f["otb"]
        trailing = f["pickup7d"]
        if remaining_pickup_expected <= 0:
            continue
        if trailing > 0 and trailing / remaining_pickup_expected >= 0.5:
            alerts.append({**f, "signal": "running_hot",
                           "message": f"Picked up {trailing} rooms in the last 7 days - over half of "
                                      f"the {remaining_pickup_expected:.0f} the model still expects."})
        elif trailing <= 0 and remaining_pickup_expected >= 5 and f["leadDays"] <= 30:
            alerts.append({**f, "signal": "running_cold",
                           "message": f"No pickup in the last 7 days, but the model still expects "
                                      f"{remaining_pickup_expected:.0f} more rooms with {f['leadDays']} days left."})
    return alerts


def get_model_health(room_type=None):
    return {
        "models": beta_model.list_models(room_type),
        "backtests": beta_backtest.latest_results(room_type),
        "parser": bar_history.parser_health(),
    }
