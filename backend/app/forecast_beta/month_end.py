"""Month-end landing: where each of the next few months is heading against
budget, built on the beta's existing pickup regression. Advisory only, like
the rest of the beta. Reads booking_events / rms_budget / the PMS occupancy
cache read-only and writes nothing.

Per stay night, whole hotel:

    base rooms       = PMS rooms sold today (ReportForecastOccupancy), falling
                       back to pace's confirmed rooms only when the PMS has no
                       figure - the console's occupancy rule
    expected pickup  = Deluxe + Premiere: the beta regression's predicted
                       remaining pickup (predicted final rooms - OTB) for that
                       night's lead time
                     + every other room type (the suites/specialty rooms the
                       regression doesn't model): last year's pickup from the
                       same lead time (hotel lyFinal - stly, minus the same
                       figure for Deluxe and Premiere)
                       Where a Deluxe/Premiere model isn't trained yet, that
                       room type falls back to its own last-year pickup too -
                       reported as modelCoverage, so it's never hidden.
    forecast rooms   = min(PMS room count, base rooms + expected pickup)
    occupancy        = forecast rooms / PMS room count
    revenue          = on-the-books gross room revenue + pickup x pickup ADR
                       (last year's pickup ADR at that lead, else the night's
                       on-the-books ADR, else the month's)

Nights already past use what actually happened (no pickup). Budget is the
segment budget summed across segments (gross), the same figure pace shows.
"""

from calendar import monthrange
from datetime import date, timedelta

from ..revenue import booking_events as be
from . import dataset as beta_dataset
from . import service

DEFAULT_MONTHS = 6
MAX_MONTHS = 12
DEFAULT_ROOM_COUNT = 493
BEHIND_PCT = 90  # forecast below this % of budget is flagged "behind"


def _month_starts(today, months):
    out, y, m = [], today.year, today.month
    for _ in range(months):
        out.append(date(y, m, 1))
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return out


def _ly_pickup(row):
    if row is None or row.get("lyFinalRooms") is None or row.get("stlyRooms") is None:
        return None
    return max(0, row["lyFinalRooms"] - row["stlyRooms"])


def _model_pickup(forecasts):
    """{(stayDate, roomType): remaining pickup} from forecast_for_dates() rows with a trained model."""
    out = {}
    for f in forecasts:
        if f.get("modelAvailable") and f.get("predictedFinalRooms") is not None:
            out[(f["stayDate"], f["roomType"])] = max(0.0, f["predictedFinalRooms"] - f["otb"])
    return out


def landing(months=DEFAULT_MONTHS, today=None, pace=None, forecasts=None):
    """pace: optional injectable {"hotel"/"Deluxe Room"/"Premiere Room": pace_table rows};
    forecasts: optional injectable forecast_for_dates() rows - both for tests."""
    today = today or be._today()
    months = max(1, min(int(months), MAX_MONTHS))
    starts = _month_starts(today, months)
    span_start = starts[0]
    last = starts[-1]
    span_end = date(last.year, last.month, monthrange(last.year, last.month)[1])

    if pace is None:
        pace = {"hotel": be.pace_table(span_start.isoformat(), span_end.isoformat(), today=today)}
        for rt, code in beta_dataset.ROOM_TYPE_CODES.items():
            pace[rt] = be.pace_table(span_start.isoformat(), span_end.isoformat(), today=today, room_type=code)
    if forecasts is None:
        forecasts = service.forecast_for_dates(max(today, span_start).isoformat(), span_end.isoformat())
    model = _model_pickup(forecasts)
    hotel = {r["date"]: r for r in pace["hotel"]}
    by_rt = {rt: {r["date"]: r for r in pace.get(rt, [])} for rt in beta_dataset.ROOM_TYPE_CODES}

    result = []
    for ms in starts:
        me = date(ms.year, ms.month, monthrange(ms.year, ms.month)[1])
        t = {"capacity": 0, "otbRooms": 0, "otbRevenue": 0.0, "fcRooms": 0.0, "fcRevenue": 0.0,
             "budgetRooms": 0.0, "budgetRevenue": 0.0, "budgetNights": 0, "nights": 0,
             "modelNights": 0, "modelableNights": 0}
        day = ms
        while day <= me:
            d = day.isoformat()
            row = hotel.get(d, {})
            capacity = row.get("pmsRoomCount") or DEFAULT_ROOM_COUNT
            pace_rooms = row.get("rooms") or 0
            base = row.get("pmsRoomsSold") if row.get("pmsRoomsSold") is not None else pace_rooms
            otb_rev = row.get("revenue") or 0.0
            pickup = 0.0
            pickup_adr = None
            if day >= today:
                hotel_ly = _ly_pickup(row) or 0
                modeled_ly = 0
                for rt in beta_dataset.ROOM_TYPE_CODES:
                    t["modelableNights"] += 1
                    rt_ly = _ly_pickup(by_rt[rt].get(d)) or 0
                    modeled_ly += rt_ly
                    if (d, rt) in model:
                        pickup += model[(d, rt)]
                        t["modelNights"] += 1
                    else:
                        pickup += rt_ly
                pickup += max(0, hotel_ly - modeled_ly)  # rooms the regression doesn't cover
                ly_rev = (row.get("lyFinalRevenue") or 0) - (row.get("stlyRevenue") or 0)
                if hotel_ly > 0 and ly_rev > 0:
                    pickup_adr = ly_rev / hotel_ly
                elif pace_rooms:
                    pickup_adr = otb_rev / pace_rooms
            fc_rooms = min(capacity, base + pickup)
            pickup = max(0.0, fc_rooms - base)
            t["_pending_adr"] = t.get("_pending_adr", []) + ([(pickup, pickup_adr)] if pickup else [])
            t["capacity"] += capacity
            t["otbRooms"] += base
            t["otbRevenue"] += otb_rev
            t["fcRooms"] += fc_rooms
            t["fcRevenue"] += otb_rev
            t["nights"] += 1
            if row.get("budgetRooms") is not None:
                t["budgetRooms"] += row["budgetRooms"] or 0
                t["budgetRevenue"] += row.get("budgetRevenue") or 0
                t["budgetNights"] += 1
            day += timedelta(days=1)
        month_adr = t["otbRevenue"] / t["otbRooms"] if t["otbRooms"] else 0
        for pickup, adr in t.pop("_pending_adr", []):
            t["fcRevenue"] += pickup * (adr or month_adr)

        has_budget = t["budgetNights"] > 0
        budget_occ = t["budgetRooms"] / t["capacity"] * 100 if has_budget and t["capacity"] else None
        fc_occ = t["fcRooms"] / t["capacity"] * 100 if t["capacity"] else None
        fc_rev = round(t["fcRevenue"])
        pct = round(fc_rev / t["budgetRevenue"] * 100, 1) if has_budget and t["budgetRevenue"] else None
        status = ("no_budget" if pct is None else "behind" if pct < BEHIND_PCT
                  else "watch" if pct < 100 else "on_track")
        result.append({
            "month": ms.strftime("%Y-%m"),
            "nights": t["nights"],
            "capacityRoomNights": t["capacity"],
            "onTheBooks": {"roomNights": round(t["otbRooms"]),
                           "occupancy": round(t["otbRooms"] / t["capacity"] * 100, 1) if t["capacity"] else None,
                           "revenue": round(t["otbRevenue"])},
            "forecast": {"roomNights": round(t["fcRooms"]),
                         "occupancy": round(fc_occ, 1) if fc_occ is not None else None,
                         "revenue": fc_rev,
                         "adr": round(t["fcRevenue"] / t["fcRooms"]) if t["fcRooms"] else None},
            "budget": ({"roomNights": round(t["budgetRooms"]), "occupancy": round(budget_occ, 1),
                        "revenue": round(t["budgetRevenue"]),
                        "adr": round(t["budgetRevenue"] / t["budgetRooms"]) if t["budgetRooms"] else None,
                        "nightsCovered": t["budgetNights"]} if has_budget else None),
            "gap": ({"revenue": fc_rev - round(t["budgetRevenue"]),
                     "revenuePct": pct,
                     "roomNights": round(t["fcRooms"] - t["budgetRooms"]),
                     "occupancyPts": round(fc_occ - budget_occ, 1) if fc_occ is not None else None}
                    if has_budget else None),
            "status": status,
            "modelCoverage": (round(t["modelNights"] / t["modelableNights"] * 100)
                              if t["modelableNights"] else None),
        })
    return {
        "today": today.isoformat(),
        "months": result,
        "behindThresholdPct": BEHIND_PCT,
        "method": ("Forecast = PMS rooms sold today + expected pickup: the beta regression for Deluxe and "
                   "Premiere (modelCoverage = share of those nights with a trained model; the rest use last "
                   "year's pickup) plus last year's pickup for the other room types, capped at the PMS room "
                   "count. Revenue adds pickup at last year's pickup ADR. Gross room revenue, IDR; budget is "
                   "the segment budget summed across segments."),
    }
