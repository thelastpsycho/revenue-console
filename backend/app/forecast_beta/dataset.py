"""Phase 1: builds one training row per (stay date, lead-time bucket)
snapshot, reusing booking_events' as-of reconstruction (state_as_of /
aggregate / comparison_date) so the OTB and pickup figures here match what
the RMS pace page would have shown at that lead time.

Performance note (found the hard way against real production data -
108k reservations, two rounds of fixes before this held up):

1. booking_events.on_the_books() is a convenience wrapper that calls
   version_history(ranges) on every single call, which re-filters the
   *entire* cached history from scratch each time (~0.3s against 108k
   reservations) even though the underlying history object itself is
   cached. Calling that 4+ times per (stay date, lead) row, across up to a
   few hundred rows, turned a page load into a multi-minute request nginx
   killed at its proxy timeout. Fixed by filtering the history ONCE per
   batch (build_history_for_range), matching booking_events.pace_table().

2. That alone wasn't enough: aggregate(state, day, day, as_of, ...) still
   scans *every* active reservation in `state` on every call, even though
   most rows in a batch share the same as_of (e.g. every future stay
   date's OTB lookup in forecast_for_dates is anchored to "today") - the
   expensive scan just moved from version_history() to aggregate(). Fixed
   by calling aggregate() ONCE per distinct as_of, over the *whole* date
   span the batch needs (aggregate already returns one dict per day for a
   date range in a single pass - see booking_events.pace_table(), which
   does exactly this), then looking up individual days from that cached
   result instead of re-aggregating per day.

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


class RoomsLookup:
    """Rooms-on-the-books for a (day, as_of, room_type, group) query,
    against a history pre-filtered to the batch's date span (build_lookup),
    memoizing both state_as_of() and the full aggregate() result per
    (as_of, room_type, group) - the two expensive, full-history-scan steps -
    so a batch of rows sharing the same as_of pays for each only once,
    regardless of how many distinct days are queried against it."""

    def __init__(self, history, span_start, span_end):
        self.history = history
        self._span_start = span_start.isoformat()
        self._span_end = span_end.isoformat()
        self._state_cache = {}
        self._aggregate_cache = {}

    def _state(self, as_of):
        if as_of not in self._state_cache:
            self._state_cache[as_of] = be.state_as_of(self.history, as_of)
        return self._state_cache[as_of]

    def _aggregated(self, as_of, room_type, group):
        key = (as_of, room_type, group)
        if key not in self._aggregate_cache:
            state = self._state(as_of)
            self._aggregate_cache[key] = be.aggregate(
                state, self._span_start, self._span_end, as_of, room_type=room_type, group=group)
        return self._aggregate_cache[key]

    def rooms(self, day, as_of, room_type=None, group=None):
        code = ROOM_TYPE_CODES.get(room_type, room_type)
        return self._aggregated(as_of, code, group).get(day, {}).get("rooms", 0)

    def final_rooms(self, stay_date, room_type, today):
        """Rooms on the books "as observed on the stay date itself" (plus one
        day, to catch a same-day cancellation/no-show recorded the next
        morning) - close enough to a true final for this beta without
        needing rms_forecast's more precise diagonal reconstruction."""
        final_as_of = min(today, date.fromisoformat(stay_date) + timedelta(days=1)).isoformat()
        return self.rooms(stay_date, final_as_of, room_type)


def build_lookup(start, end):
    """A RoomsLookup covering every stay date in [start,end] AND its
    STLY-equivalent range - every rooms()/final_rooms() call in build_row()
    for a stay_date in that window is safe against it, regardless of the
    as_of value queried (version_history()'s filter, and the date span
    aggregate() is asked to cover, are both about arrival/departure/stay-day
    overlap, not as_of). Call this ONCE per batch, not per row."""
    ly_start, ly_end = be.comparison_date(start, "weekday"), be.comparison_date(end, "weekday")
    span_start, span_end = min(start, ly_start), max(end, ly_end)
    history = be.version_history([(start.isoformat(), end.isoformat()), (ly_start.isoformat(), ly_end.isoformat())])
    return RoomsLookup(history, span_start, span_end)


def build_row(stay_date, lead, room_type, periods, coverage, lookup, today=None, include_outcome=True):
    """One training row, or None if this lead hasn't been reached yet for
    this stay date (as_of would fall in the future). `lookup` must cover
    this stay_date (and its STLY equivalent) - see build_lookup.

    include_outcome=False skips finalRooms/stlyFinal/pickup (set to None) -
    only build_training_rows()/build_price_rows() need them, as the
    regression's dependent variable; model.predict_final_rooms() only ever
    reads the OTB-based FEATURES, never these. Skipping them matters for
    forecast_for_dates(): stly_final's as_of (last year's equivalent date,
    "+1 day") is the one lookup whose as_of genuinely varies across every
    stay date in a batch (every other lookup collapses to a small, cheaply
    memoized set of as_of values anchored to "today") - computing it for
    100+ future stay dates neither Phase 1 nor the shadow BAR page actually
    uses turned a page load back into a double-digit-second request even
    after batching aggregate() itself."""
    today = today or be._today()
    as_of_date = date.fromisoformat(stay_date) - timedelta(days=lead)
    if as_of_date > today:
        return None
    as_of = as_of_date.isoformat()

    otb = lookup.rooms(stay_date, as_of, room_type)
    trailing_as_of = (as_of_date - timedelta(days=TRAILING_PICKUP_DAYS)).isoformat()
    pickup_7d = otb - lookup.rooms(stay_date, trailing_as_of, room_type)
    group_otb = lookup.rooms(stay_date, as_of, room_type, group="group")

    day = date.fromisoformat(stay_date)
    ly_day = be.comparison_date(day, "weekday")
    ly_as_of_date = ly_day - timedelta(days=lead)
    has_stly = ly_as_of_date <= today
    stly_otb = lookup.rooms(ly_day.isoformat(), ly_as_of_date.isoformat(), room_type) if has_stly else 0

    final_rooms = stly_final = None
    pickup = None
    if include_outcome:
        stly_final = lookup.final_rooms(ly_day.isoformat(), room_type, today) if has_stly else 0
        final_rooms = lookup.final_rooms(stay_date, room_type, today)
        pickup = final_rooms - otb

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
        "finalRooms": final_rooms, "pickup": pickup,
        "quality": be._quality(as_of, coverage, lookup.history),
    }


def build_training_rows(room_type, start_date=None, end_date=None, lead_buckets=LEAD_BUCKETS):
    """Training rows for every stay date in [start_date, end_date] x every
    lead bucket already reached. Defaults to at most DEFAULT_TRAINING_WINDOW_DAYS
    back (even when the booking cache's coverage goes back further - training
    over the full multi-year backfill by default made this run for hours)
    through yesterday - today's stay date has no "final" outcome yet."""
    today = be._today()
    end = date.fromisoformat(end_date) if end_date else today - timedelta(days=1)
    window_start = today - timedelta(days=DEFAULT_TRAINING_WINDOW_DAYS)
    if start_date:
        start = date.fromisoformat(start_date)
    else:
        coverage = be.status()["coverageFrom"]
        start = max(date.fromisoformat(coverage), window_start) if coverage else window_start

    periods = season_calendar.build_lookup()
    coverage = be.status()["coverageFrom"]
    lookup = build_lookup(start, end)

    rows = []
    day = start
    while day <= end:
        stay_date = day.isoformat()
        for lead in lead_buckets:
            row = build_row(stay_date, lead, room_type, periods, coverage, lookup, today)
            if row is not None:
                rows.append(row)
        day += timedelta(days=1)
    return rows
