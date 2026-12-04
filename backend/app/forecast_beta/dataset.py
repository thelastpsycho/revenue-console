"""Phase 1: builds one training row per (stay date, lead-time bucket)
snapshot, reusing booking_events' as-of reconstruction (state_as_of /
on_the_books / comparison_date) so the OTB and pickup figures here match
what the RMS pace page would have shown at that lead time.

Dependent variable is remaining pickup (final rooms - OTB at that lead),
not final occupancy directly - more stable, per docs/forecast-beta-plan.md.

Remaining inventory (Deluxe/Premiere) is deliberately left out of the
feature set: combined_inventory.db only ever holds the latest snapshot, so
there is no historical remaining-inventory-at-a-past-lead to train on.
"""

import math
from datetime import date, timedelta

from ..revenue import booking_events as be
from ..revenue import season_calendar

# Days-before-arrival buckets a separate model is trained for.
LEAD_BUCKETS = (0, 3, 7, 14, 21, 30, 45, 60, 90, 120, 180)
TRAILING_PICKUP_DAYS = 7
DEFAULT_TRAINING_WINDOW_DAYS = 365

FEATURES = (
    "otb", "pickup7d", "stlyOtb", "hasStly", "dowSin", "dowCos",
    "monthSin", "monthCos", "seasonHigh", "seasonPeak", "seasonShoulder", "groupShare",
)

# booking_events.on_the_books() filters by the raw PMS type_id code (after
# bed-configuration canonicalization - see fast_allotment_updater.TYPE_ID_ALIASES),
# not the "Deluxe Room"/"Premiere Room" labels yield_engine.ROOM_CAPS uses.
ROOM_TYPE_CODES = {"Deluxe Room": "DLT", "Premiere Room": "PRKG"}


def _rooms(day, as_of, room_type=None, group=None):
    code = ROOM_TYPE_CODES.get(room_type, room_type)
    return be.on_the_books(day, day, as_of, room_type=code, group=group).get(day, {}).get("rooms", 0)


def _final_rooms(stay_date, room_type, today):
    """Rooms on the books "as observed on the stay date itself" (plus one day,
    to catch a same-day cancellation/no-show recorded the next morning) -
    close enough to a true final for this beta without needing
    rms_forecast's more precise diagonal reconstruction."""
    final_as_of = min(today, date.fromisoformat(stay_date) + timedelta(days=1)).isoformat()
    return _rooms(stay_date, final_as_of, room_type)


def build_row(stay_date, lead, room_type, periods, coverage, history, today=None):
    """One training row, or None if this lead hasn't been reached yet for
    this stay date (as_of would fall in the future)."""
    today = today or be._today()
    as_of_date = date.fromisoformat(stay_date) - timedelta(days=lead)
    if as_of_date > today:
        return None
    as_of = as_of_date.isoformat()

    otb = _rooms(stay_date, as_of, room_type)
    trailing_as_of = (as_of_date - timedelta(days=TRAILING_PICKUP_DAYS)).isoformat()
    pickup_7d = otb - _rooms(stay_date, trailing_as_of, room_type)
    group_otb = _rooms(stay_date, as_of, room_type, group="group")

    day = date.fromisoformat(stay_date)
    ly_day = be.comparison_date(day, "weekday")
    ly_as_of_date = ly_day - timedelta(days=lead)
    has_stly = ly_as_of_date <= today
    stly_otb = _rooms(ly_day.isoformat(), ly_as_of_date.isoformat(), room_type) if has_stly else 0
    stly_final = _final_rooms(ly_day.isoformat(), room_type, today) if has_stly else 0

    final_rooms = _final_rooms(stay_date, room_type, today)
    tier = season_calendar.tier_for_date(day, periods)
    dow, month = day.weekday(), day.month

    return {
        "stayDate": stay_date, "leadBucket": lead, "asOf": as_of, "roomType": room_type,
        "otb": otb, "pickup7d": pickup_7d, "groupShare": (group_otb / otb) if otb else 0.0,
        "stlyOtb": stly_otb, "stlyFinal": stly_final, "hasStly": 1 if has_stly else 0,
        "dowSin": math.sin(2 * math.pi * dow / 7), "dowCos": math.cos(2 * math.pi * dow / 7),
        "monthSin": math.sin(2 * math.pi * month / 12), "monthCos": math.cos(2 * math.pi * month / 12),
        "seasonHigh": 1 if tier == "High" else 0, "seasonPeak": 1 if tier == "Peak" else 0,
        "seasonShoulder": 1 if tier == "Shoulder" else 0,
        "finalRooms": final_rooms, "pickup": final_rooms - otb,
        "quality": be._quality(as_of, coverage, history),
    }


def build_training_rows(room_type, start_date=None, end_date=None, lead_buckets=LEAD_BUCKETS):
    """Training rows for every stay date in [start_date, end_date] x every
    lead bucket already reached. Defaults to the booking cache's coverage
    start (or a year back, if even that isn't known yet) through yesterday -
    today's stay date has no "final" outcome yet."""
    today = be._today()
    end = date.fromisoformat(end_date) if end_date else today - timedelta(days=1)
    if start_date:
        start = date.fromisoformat(start_date)
    else:
        coverage = be.status()["coverageFrom"]
        start = date.fromisoformat(coverage) if coverage else today - timedelta(days=DEFAULT_TRAINING_WINDOW_DAYS)

    periods = season_calendar.build_lookup()
    coverage = be.status()["coverageFrom"]
    history = be.version_history()  # cached in-process; .observed_from used by _quality

    rows = []
    day = start
    while day <= end:
        stay_date = day.isoformat()
        for lead in lead_buckets:
            row = build_row(stay_date, lead, room_type, periods, coverage, history, today)
            if row is not None:
                rows.append(row)
        day += timedelta(days=1)
    return rows
