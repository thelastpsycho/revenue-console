"""Phase 3: price sensitivity and a true price recommendation.

Per docs/forecast-beta-plan.md: start only once bar_history and comp_rates
cover at least one full season, control for the "busy dates get priced
higher" bias by regressing the *residual* after the Phase 1 demand forecast
(not final rooms directly) against the BAR level actually charged and the
comp-set rate gap, and recommend the BAR level that maximizes expected
revenue - never below the season's BAR2 floor, same rule as shadow_bar.py
and the live yield engine.

MIN_SEASON_DAYS is a judgment call, not a number the plan pins down ("a full
season" isn't defined in days) - 270 was chosen as a legible proxy for
"most of a seasonal cycle" rather than a validated statistical threshold.
Revisit it once real data makes the backtest error visible.
"""

from datetime import date, datetime, timezone

import numpy as np

from ..revenue import booking_events as be
from ..revenue import season_calendar
from . import bar_history
from . import comp_rates
from . import dataset
from . import db as beta_db
from . import model as beta_model
from . import shadow_bar

CONTROL_LEAD_DAYS = 30
MIN_SEASON_DAYS = 270
MIN_ROWS = 30
FEATURES = ("barRank", "gapVsAvgPct", "hasGap")


def data_sufficiency(room_type):
    bar_days = len({h["stay_date"] for h in bar_history.list_history(room_type=room_type)})
    comp_days = len({r["stay_date"] for r in comp_rates.list_rates()})
    days_covered = min(bar_days, comp_days)
    return {"barHistoryDays": bar_days, "compRatesDays": comp_days,
            "daysCovered": days_covered, "sufficient": days_covered >= MIN_SEASON_DAYS}


def build_price_rows(room_type, control_lead=CONTROL_LEAD_DAYS, start_date=None, end_date=None):
    """One row per resolved (already-happened) stay date with a known BAR
    decision: the residual between its actual final rooms and the Phase 1
    model's price-neutral forecast at control_lead, alongside the BAR rank
    actually charged and the comp-set gap (when available). This residual,
    not final rooms itself, is what the sensitivity regression explains -
    the Phase 1 forecast already absorbs season/weekday/STLY demand, so
    what's left over is attributable to price."""
    today = be._today()
    latest_decision_by_date = {}
    for row in bar_history.list_history(start_date, end_date, room_type):
        existing = latest_decision_by_date.get(row["stay_date"])
        if existing is None or row["run_id"] > existing["run_id"]:
            latest_decision_by_date[row["stay_date"]] = row

    if not latest_decision_by_date:
        return []
    periods = season_calendar.build_lookup()
    coverage = be.status()["coverageFrom"]
    stay_dates = [date.fromisoformat(d) for d in latest_decision_by_date]
    lookup = dataset.RoomsLookup(dataset.build_history_for_range(min(stay_dates), max(stay_dates)))

    rows = []
    for stay_date, decision in latest_decision_by_date.items():
        if date.fromisoformat(stay_date) >= today:
            continue  # not resolved yet - no actual final rooms to learn from
        bar_rank = shadow_bar.BAR_RATE_ORDER.get(decision["final_bar"])
        if bar_rank is None:
            continue
        control_row = dataset.build_row(stay_date, control_lead, room_type, periods, coverage, lookup, today)
        if control_row is None:
            continue
        predicted_final = beta_model.predict_final_rooms(room_type, control_row, dataset.LEAD_BUCKETS)
        if predicted_final is None:
            continue
        gap = comp_rates.comp_gap_for_date(stay_date, room_type, decision["final_bar"])
        rows.append({
            "stayDate": stay_date, "barRank": bar_rank,
            "residual": control_row["finalRooms"] - predicted_final,
            "gapVsAvgPct": gap["gapVsAvgPct"], "hasGap": 1 if gap["gapVsAvgPct"] is not None else 0,
        })
    return rows


def fit_sensitivity(rows, alpha=1.0):
    """[intercept, barRank_coef, gap_coef, hasGap_coef] - the same ridge
    solver Phase 1 uses, reused rather than duplicated."""
    x = np.array([[1.0] + [float(r[f]) if r[f] is not None else 0.0 for f in FEATURES] for r in rows])
    y = np.array([float(r["residual"]) for r in rows])
    return beta_model.fit_ridge(x, y, alpha)


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _store_result(result):
    with beta_db.db() as conn:
        conn.execute("""
            INSERT INTO price_sensitivity_results (room_type, computed_at, rows, days_covered, sufficient_data,
                intercept, rooms_per_bar_rank, rooms_per_10pct_gap)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (result["roomType"], _now(), result["rows"], result["daysCovered"], int(result["sufficientData"]),
              result["intercept"], result["roomsPerBarRank"], result["roomsPer10PctGap"]))


def _latest_result(room_type):
    with beta_db.db() as conn:
        row = conn.execute(
            "SELECT * FROM price_sensitivity_results WHERE room_type = ? ORDER BY id DESC LIMIT 1",
            (room_type,)).fetchone()
    return dict(row) if row else None


def latest_results(room_type=None):
    query = "SELECT * FROM price_sensitivity_results"
    params = ()
    if room_type:
        query += " WHERE room_type = ?"
        params = (room_type,)
    query += " ORDER BY id DESC"
    with beta_db.db() as conn:
        rows = conn.execute(query, params).fetchall()
    seen = set()
    latest = []
    for row in rows:
        if row["room_type"] not in seen:
            seen.add(row["room_type"])
            latest.append(dict(row))
    return latest


def run_sensitivity(room_type, control_lead=CONTROL_LEAD_DAYS, start_date=None, end_date=None):
    """Fits (and persists) the price-sensitivity regression for one room
    type, or reports why it didn't run - insufficient history is a normal,
    expected result early on, not an error."""
    sufficiency = data_sufficiency(room_type)
    base = {"roomType": room_type, "rows": 0, "intercept": None,
            "roomsPerBarRank": None, "roomsPer10PctGap": None,
            "daysCovered": sufficiency["daysCovered"], "sufficientData": False}
    if not sufficiency["sufficient"]:
        return base

    rows = build_price_rows(room_type, control_lead, start_date, end_date)
    if len(rows) < MIN_ROWS:
        return {**base, "rows": len(rows)}

    coefficients = fit_sensitivity(rows)
    result = {
        "roomType": room_type, "rows": len(rows), "daysCovered": sufficiency["daysCovered"],
        "sufficientData": True, "intercept": float(coefficients[0]),
        "roomsPerBarRank": float(coefficients[1]), "roomsPer10PctGap": float(coefficients[2]) * 10,
    }
    _store_result(result)
    return result


def recommended_bar(stay_date, room_type, control_lead=CONTROL_LEAD_DAYS):
    """The rate-card BAR level expected to maximize revenue for this date,
    using the latest stored sensitivity fit - or {"available": False,
    "reason": ...} explaining exactly what's missing, never a guess."""
    latest = _latest_result(room_type)
    if latest is None or not latest["sufficient_data"]:
        days = latest["days_covered"] if latest else 0
        return {"available": False,
                "reason": f"Not enough bar_history/comp_rates history yet ({days} of {MIN_SEASON_DAYS} days needed)."}

    candidate_rates = {level: rate for (room, level), rate in comp_rates.get_rate_card_map().items()
                       if room == room_type}
    if not candidate_rates:
        return {"available": False, "reason": "No rate card entries for this room type yet."}

    today = be._today()
    stay_day = date.fromisoformat(stay_date)
    lead_days = max((stay_day - today).days, 0)
    periods = season_calendar.build_lookup()
    coverage = be.status()["coverageFrom"]
    lookup = dataset.RoomsLookup(dataset.build_history_for_range(min(stay_day, today), max(stay_day, today)))
    control_row = dataset.build_row(stay_date, lead_days, room_type, periods, coverage, lookup, today)
    if control_row is None:
        return {"available": False, "reason": "No OTB data available for this date yet."}
    baseline = beta_model.predict_final_rooms(room_type, control_row, dataset.LEAD_BUCKETS)
    if baseline is None:
        return {"available": False, "reason": "No trained demand model for this date's lead time yet."}

    season = season_calendar.tier_for_date(date.fromisoformat(stay_date), periods)
    min_rank = 1 if season in ("Peak", "High", "Shoulder") else 2
    capacity = shadow_bar.ROOM_CAPS[room_type]
    intercept, rank_coef = latest["intercept"], latest["rooms_per_bar_rank"]

    best = None
    for level, rate in candidate_rates.items():
        rank = shadow_bar.BAR_RATE_ORDER.get(level)
        if rank is None or rank < min_rank:
            continue
        expected_rooms = max(0.0, min(capacity, baseline + intercept + rank_coef * rank))
        expected_revenue = expected_rooms * rate
        if best is None or expected_revenue > best["expectedRevenue"]:
            best = {"barLevel": level, "expectedRooms": expected_rooms, "expectedRevenue": expected_revenue}
    if best is None:
        return {"available": False, "reason": "No rate-card entries fall within this date's season BAR floor."}
    return {"available": True, "stayDate": stay_date, "roomType": room_type,
            "recommendedBar": best["barLevel"], "expectedRooms": best["expectedRooms"],
            "expectedRevenue": best["expectedRevenue"]}
