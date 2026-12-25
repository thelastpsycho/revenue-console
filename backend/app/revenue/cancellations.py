"""Cancellation analysis from the booking cache (booking_events.db).

Two questions:

1. **History** - how often do bookings cancel, by channel, by lead time
   (days between booking and arrival), by market and group vs FIT, and how
   close to arrival do they cancel? Looks at reservations whose arrival date
   is in the chosen window, so the default window (the last 365 days of
   arrivals) only counts bookings whose outcome is final.

2. **Outlook** - of the bookings currently on the books for the next N days,
   how many room-nights should we expect to lose to cancellations? Each
   active booking gets the historical chance that a booking from the same
   channel, still active at the same number of days before arrival, went on
   to cancel. Small samples fall back to the channel's overall figure, then
   to the hotel's.

Counted: every reservation except waiting list/queue (Q). No-shows (N) are
reported separately and are not cancellations. Tentative (T) counts as booked,
as everywhere else in the console. Cancelled = status L; the cancel day is
bookings.cancelled_on.
"""

from collections import defaultdict
from datetime import date, timedelta

from . import booking_events as be

LEAD_BUCKETS = [(0, 7, "0-7 days"), (8, 30, "8-30 days"), (31, 60, "31-60 days"),
                (61, 90, "61-90 days"), (91, 180, "91-180 days"), (181, 10_000, "181+ days")]
MIN_SAMPLE = 30
DEFAULT_HISTORY_DAYS = 365
DEFAULT_OUTLOOK_DAYS = 30
MAX_RANGE_DAYS = 3 * 366


def _lead_bucket(days):
    for lo, hi, label in LEAD_BUCKETS:
        if lo <= days <= hi:
            return label
    return LEAD_BUCKETS[0][2]


def _channel(company):
    # booking_events' "Other online channel" bucket also catches every
    # corporate, government and wholesale company - say so here.
    bucket_id, label = be.channel_bucket(company)
    return "Other (wholesale, corporate, offline)" if bucket_id == "other" else label


def _rows(conn, start, end):
    return [dict(r) for r in conn.execute(
        "SELECT reservation_id, reservation_date, arrival_date, nights, status, company, market,"
        " group_description, cancelled_on FROM bookings"
        " WHERE arrival_date BETWEEN ? AND ? AND status != 'Q'", (start, end))]


def _enrich(r):
    arrival = date.fromisoformat(r["arrival_date"])
    booked = date.fromisoformat(r["reservation_date"][:10])
    r["lead"] = max(0, (arrival - booked).days)
    r["cancelled"] = r["status"] == be.CANCELLED
    r["no_show"] = r["status"] == "N"
    if r["cancelled"]:
        cancel_day = date.fromisoformat((r.get("cancelled_on") or r["reservation_date"])[:10])
        r["cancel_lead"] = max(0, (arrival - cancel_day).days)
    else:
        r["cancel_lead"] = None
    r["channel"] = _channel(r.get("company"))
    r["segment"] = "Group" if be.is_group(r) else "FIT"
    r["nights"] = r.get("nights") or 1
    return r


def _summary(rows):
    n = len(rows)
    rn = sum(r["nights"] for r in rows)
    c = [r for r in rows if r["cancelled"]]
    crn = sum(r["nights"] for r in c)
    leads = sorted(r["cancel_lead"] for r in c)
    return {
        "bookings": n,
        "cancelled": len(c),
        "noShows": sum(1 for r in rows if r["no_show"]),
        "cancellationRate": round(len(c) / n * 100, 1) if n else None,
        "roomNights": rn,
        "cancelledRoomNights": crn,
        "roomNightCancellationRate": round(crn / rn * 100, 1) if rn else None,
        "medianDaysBeforeArrival": leads[len(leads) // 2] if leads else None,
        "within7DaysShare": round(sum(1 for d in leads if d <= 7) / len(leads) * 100, 1) if leads else None,
    }


def _grouped(rows, key, order=None):
    groups = defaultdict(list)
    for r in rows:
        groups[r[key]].append(r)
    names = order or sorted(groups, key=lambda k: -len(groups[k]))
    return [{"name": k, **_summary(groups[k])} for k in names if k in groups]


def history(start=None, end=None, today=None):
    today = today or be._today()
    end = end or (today - timedelta(days=1))
    start = start or (end - timedelta(days=DEFAULT_HISTORY_DAYS - 1))
    if end < start:
        raise ValueError("end is before start")
    if (end - start).days >= MAX_RANGE_DAYS:
        raise ValueError(f"Pick at most {MAX_RANGE_DAYS} days of arrivals")
    with be._db_lock, be._db() as conn:
        rows = [_enrich(r) for r in _rows(conn, start.isoformat(), end.isoformat())]
    lead_order = [b[2] for b in LEAD_BUCKETS]
    for r in rows:
        r["leadBucket"] = _lead_bucket(r["lead"])
    cancel_timing = defaultdict(int)
    for r in rows:
        if r["cancelled"]:
            cancel_timing[_lead_bucket(r["cancel_lead"])] += 1
    total_cancelled = sum(cancel_timing.values())
    return {
        "start": start.isoformat(), "end": end.isoformat(),
        "complete": end < today,
        "overall": _summary(rows),
        "byChannel": _grouped(rows, "channel"),
        "byLeadTime": _grouped(rows, "leadBucket", lead_order),
        "bySegment": _grouped(rows, "segment", ["FIT", "Group"]),
        "byMarket": _grouped(rows, "market")[:15],
        "cancelTiming": [{"name": b, "cancelled": cancel_timing.get(b, 0),
                          "share": round(cancel_timing.get(b, 0) / total_cancelled * 100, 1) if total_cancelled else None}
                         for b in lead_order],
    }


def _still_active_at(r, days_out):
    """True if r was booked and not yet cancelled `days_out` days before arrival."""
    if r["lead"] < days_out:
        return False
    return not r["cancelled"] or r["cancel_lead"] < days_out


def _cancel_probability(hist, channel, days_out):
    """Chance a booking still active `days_out` days before arrival goes on to
    cancel, from the most specific cohort with enough history."""
    bucket = _lead_bucket(days_out)
    lo = next(b[0] for b in LEAD_BUCKETS if b[2] == bucket)
    cohorts = [
        ("channel + lead time", [r for r in hist if r["channel"] == channel]),
        ("lead time", hist),
    ]
    for basis, pool in cohorts:
        active = [r for r in pool if _still_active_at(r, lo)]
        if len(active) >= MIN_SAMPLE:
            later = sum(1 for r in active if r["cancelled"])
            return later / len(active), basis, len(active)
    active = [r for r in hist if _still_active_at(r, 0)]
    if active:
        return sum(1 for r in active if r["cancelled"]) / len(active), "hotel overall", len(active)
    return 0.0, "no history", 0


def outlook(days=DEFAULT_OUTLOOK_DAYS, today=None, history_days=DEFAULT_HISTORY_DAYS):
    """Expected cancellations among bookings on the books for the next `days` nights."""
    today = today or be._today()
    days = max(1, min(int(days), 180))
    window_end = today + timedelta(days=days - 1)
    hist_end = today - timedelta(days=1)
    hist_start = hist_end - timedelta(days=history_days - 1)
    with be._db_lock, be._db() as conn:
        hist = [_enrich(r) for r in _rows(conn, hist_start.isoformat(), hist_end.isoformat())]
        active = [dict(r) for r in conn.execute(
            "SELECT b.reservation_id, b.reservation_date, b.arrival_date, b.nights, b.status, b.company,"
            " b.market, b.group_description, b.cancelled_on, COUNT(n.stay_date) AS window_nights"
            " FROM bookings b JOIN booking_nights n ON n.reservation_id = b.reservation_id"
            " WHERE n.stay_date BETWEEN ? AND ? AND b.status NOT IN ('L', 'Q', 'N', 'O')"
            " AND b.arrival_date >= ? GROUP BY b.reservation_id",
            (today.isoformat(), window_end.isoformat(), today.isoformat()))]
    cache, by_channel, by_night = {}, defaultdict(lambda: {"roomNights": 0, "expected": 0.0}), defaultdict(float)
    total_rn, expected_rn = 0, 0.0
    with be._db_lock, be._db() as conn:
        nights_by_res = defaultdict(list)
        ids = [r["reservation_id"] for r in active]
        for chunk in range(0, len(ids), 500):
            part = ids[chunk:chunk + 500]
            for row in conn.execute(
                    f"SELECT reservation_id, stay_date FROM booking_nights WHERE reservation_id IN ({','.join('?' * len(part))})"
                    " AND stay_date BETWEEN ? AND ?", (*part, today.isoformat(), window_end.isoformat())):
                nights_by_res[row["reservation_id"]].append(row["stay_date"])
    for r in active:
        channel = _channel(r.get("company"))
        days_out = (date.fromisoformat(r["arrival_date"]) - today).days
        key = (channel, _lead_bucket(days_out))
        if key not in cache:
            cache[key] = _cancel_probability(hist, channel, days_out)
        p = cache[key][0]
        rn = r["window_nights"]
        total_rn += rn
        expected_rn += p * rn
        by_channel[channel]["roomNights"] += rn
        by_channel[channel]["expected"] += p * rn
        for stay in nights_by_res[r["reservation_id"]]:
            by_night[stay] += p
    channels = sorted(({"name": k, "roomNights": v["roomNights"], "expectedCancelledRoomNights": round(v["expected"], 1),
                        "expectedRate": round(v["expected"] / v["roomNights"] * 100, 1) if v["roomNights"] else None}
                       for k, v in by_channel.items()), key=lambda c: -c["expectedCancelledRoomNights"])
    nights = [{"date": (today + timedelta(days=i)).isoformat(),
               "expectedCancelledRooms": round(by_night.get((today + timedelta(days=i)).isoformat(), 0.0), 1)}
              for i in range(days)]
    return {
        "start": today.isoformat(), "end": window_end.isoformat(), "days": days,
        "historyFrom": hist_start.isoformat(), "historyTo": hist_end.isoformat(),
        "historyBookings": len(hist),
        "onTheBooksRoomNights": total_rn,
        "expectedCancelledRoomNights": round(expected_rn, 1),
        "expectedRate": round(expected_rn / total_rn * 100, 1) if total_rn else None,
        "byChannel": channels,
        "byNight": nights,
        "basis": [{"channel": k[0], "leadBucket": k[1], "probability": round(v[0] * 100, 1),
                   "cohort": v[1], "sample": v[2]} for k, v in sorted(cache.items())],
        "method": ("Each booking on the books gets the share of past bookings from the same channel, still active "
                   "at the same lead time, that went on to cancel (falling back to the lead-time or hotel figure "
                   f"when fewer than {MIN_SAMPLE} past bookings match). Excludes waiting list and no-shows."),
    }
