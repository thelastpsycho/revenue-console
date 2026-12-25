"""Stay control suggestions: min stay, closed to arrival (CTA) and closed to
departure (CTD), for the operator to apply by hand in the channel manager.
Nothing here pushes anywhere.

The rules are deliberately simple and explainable. They look only at each
night's whole-hotel occupancy from the PMS (ReportForecastOccupancy, via
pace_table's pmsOccupancy - never booking counts) and its neighbours, plus
recent pickup as supporting evidence:

- Min stay 2 - a high-demand night next to a soft one (e.g. a busy Saturday
  with a quieter Friday or Sunday). Requiring two nights pulls that demand
  into the soft night instead of letting one-night stays use up the busy one.
- Closed to arrival (CTA) - a peak night in the middle of a run of peak
  nights. Arrivals are pushed to the start of the run, so the hotel sells
  longer stays across the whole run instead of short ones that strand
  single nights.
- Closed to departure (CTD) - a soft night right after a peak night. Guests
  staying the peak night can't check out that day, so they stay on and fill
  the soft night.

"High" defaults to the RMS settings' occupancy attention threshold (90%) if
one is set, else HIGH_OCCUPANCY.
"""

from datetime import date, timedelta

from . import booking_events

HIGH_OCCUPANCY = 85.0      # % - a night busy enough to protect
PEAK_OCCUPANCY = 92.0      # % - a night that will very likely sell out
SOFT_OCCUPANCY = 70.0      # % - a shoulder night worth filling
STRONG_PICKUP_ROOMS = 10   # rooms picked up over the pickup window = strong demand
DEFAULT_DAYS = 90
MAX_DAYS = 180


def _high_threshold():
    try:
        from .rms_workspace import get_settings
        value = (get_settings().get("thresholds") or {}).get("occupancy")
        return float(value) if value else HIGH_OCCUPANCY
    except Exception:
        return HIGH_OCCUPANCY


def _pct(v):
    return None if v is None else round(v, 1)


def suggest(start=None, end=None, today=None, pace_rows=None, high=None):
    """Suggestions for every night in start..end (default: the next 90 days).
    pace_rows is injectable for tests."""
    today = today or booking_events._today()
    start = max(start or today, today)
    end = end or (today + timedelta(days=DEFAULT_DAYS - 1))
    if end < start:
        raise ValueError("end is before start")
    if (end - start).days >= MAX_DAYS:
        raise ValueError(f"Pick at most {MAX_DAYS} days")
    high = float(high if high is not None else _high_threshold())
    peak = max(PEAK_OCCUPANCY, high)

    if pace_rows is None:
        # One extra night either side so the first and last nights have neighbours.
        pace_rows = booking_events.pace_table((start - timedelta(days=1)).isoformat(),
                                              (end + timedelta(days=1)).isoformat(), today=today)
    occ = {r["date"]: r.get("pmsOccupancy") for r in pace_rows}
    pickup = {r["date"]: r.get("pickupRooms") for r in pace_rows}

    suggestions = []
    day = start
    while day <= end:
        d = day.isoformat()
        prev_d, next_d = (day - timedelta(days=1)).isoformat(), (day + timedelta(days=1)).isoformat()
        o, before, after = occ.get(d), occ.get(prev_d), occ.get(next_d)
        p = pickup.get(d)
        numbers = {"occupancy": _pct(o), "previousNightOccupancy": _pct(before),
                   "nextNightOccupancy": _pct(after), "pickupRooms": p}
        strong = p is not None and p >= STRONG_PICKUP_ROOMS
        demand_note = f", and {p} rooms picked up recently" if strong else ""

        if o is not None:
            is_peak_run = before is not None and after is not None and before >= peak and after >= peak and o >= peak
            soft_neighbour = [(label, v) for label, v in (("the night before", before), ("the night after", after))
                              if v is not None and v < SOFT_OCCUPANCY]
            if is_peak_run:
                suggestions.append({
                    "date": d, "type": "cta", "value": None, "label": "CTA",
                    "reason": (f"Middle of a sell-out run ({_pct(before)}% / {_pct(o)}% / {_pct(after)}%){demand_note}. "
                               "Closing to arrival pushes arrivals to the start of the run, so it sells longer stays."),
                    "numbers": numbers, "confidence": "high" if strong else "medium",
                })
            elif o >= high and soft_neighbour:
                which, v = soft_neighbour[0]
                suggestions.append({
                    "date": d, "type": "min_stay", "value": 2, "label": "Min 2",
                    "reason": (f"Busy at {_pct(o)}% while {which} is only {_pct(v)}%{demand_note}. "
                               "A 2-night minimum pulls that demand into the softer night."),
                    "numbers": numbers, "confidence": "high" if strong else "medium",
                })
            if before is not None and before >= peak and o < SOFT_OCCUPANCY:
                suggestions.append({
                    "date": d, "type": "ctd", "value": None, "label": "CTD",
                    "reason": (f"Soft at {_pct(o)}% right after a {_pct(before)}% night. Closing to departure keeps "
                               "guests from the busy night for one more, filling this one."),
                    "numbers": numbers, "confidence": "medium",
                })
        day += timedelta(days=1)

    return {
        "start": start.isoformat(), "end": end.isoformat(),
        "thresholds": {"high": high, "peak": peak, "soft": SOFT_OCCUPANCY, "strongPickupRooms": STRONG_PICKUP_ROOMS},
        "suggestions": suggestions,
        "nightsWithoutOccupancy": sum(1 for i in range((end - start).days + 1)
                                      if occ.get((start + timedelta(days=i)).isoformat()) is None),
        "note": "Suggestions only - apply them by hand in the channel manager. Occupancy is the PMS's own figure.",
    }
