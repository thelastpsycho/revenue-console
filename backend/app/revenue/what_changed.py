"""What changed: why the numbers on the books moved between two snapshots.

Compares the on-the-books state of every reservation as of `before`
against `after` (default: yesterday's sync vs today's), using the
append-only booking_versions in booking_events.db, for stay dates from the
start of this month, `months` calendar months in all (default 6: this month
plus the next five). Every room-night and IDR
of change is attributed to one reservation and one kind of movement:

    new        - booked after `before` (reservation_date > before)
    cancelled  - on the books at `before`, cancelled by `after`
    modified   - on the books both times but its nights or rate changed
                 (date moves, extensions, shortening, re-rates); also
                 reservations newly visible but booked earlier

Room-nights here are pace's confirmed room-nights (booking_events), not
occupancy. Occupancy is deliberately not reported: the PMS's own occupancy
figure has no history, so it can't explain a change - and the console never
derives occupancy from booking counts.

Revenue is GROSS room revenue in IDR (USD bookings at the RMS settings mid
rate), the same basis as pace. The summary is built from fixed sentence
templates - no language model - so the same data always reads the same.
"""

from collections import defaultdict
from datetime import date, timedelta

from . import booking_events as be

DEFAULT_DAYS = 1
DEFAULT_MONTHS = 6
MAX_DAYS = 31
MAX_MONTHS = 12
TOP_MOVEMENTS = 10
TOP_DRIVERS = 5
KINDS = ("new", "cancelled", "modified")
MONTH_NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _month_end(first_of_month, months_ahead):
    y, m = first_of_month.year, first_of_month.month + months_ahead
    y, m = y + (m - 1) // 12, (m - 1) % 12 + 1
    return date(y, m, 1) - timedelta(days=1)


def _month_label(key):
    y, m = key.split("-")
    return f"{MONTH_NAMES[int(m) - 1]} {y}"


def channel_label(company):
    bucket_id, label = be.channel_bucket(company)
    # channel_bucket's "Other online channel" also holds every wholesaler,
    # bedbank, corporate and government company.
    return "Wholesale / corporate / other" if bucket_id == "other" else label


def _nights(r, start, end, as_of, fx_rate):
    """{iso day: idr rate or 0} for nights r occupies in [start, end] as of as_of."""
    days = be._occupied_days(r, start, end, as_of, None, None, None)
    if not days:
        return {}
    rate = be._idr_rate(r, fx_rate) or 0
    return {d: rate for d in days}


def _classify(old, cur, old_nights, cur_nights, before):
    if old_nights and not cur_nights:
        if cur and cur.get("status") == be.CANCELLED:
            return "cancelled"
        return "modified"
    if cur_nights and not old_nights and cur["reservation_date"] > before:
        return "new"
    return "modified"


def _fmt_rn(n):
    return f"{n:+,}" if n else "0"


def _fmt_idr(v):
    sign = "+" if v >= 0 else "-"
    v = abs(v)
    if v >= 1_000_000_000:
        return f"{sign}IDR {v / 1_000_000_000:.2f}bn"
    if v >= 1_000_000:
        return f"{sign}IDR {v / 1_000_000:.1f}m"
    return f"{sign}IDR {v:,.0f}"


def _top(counter, n=TOP_DRIVERS):
    items = [{"name": k, "roomNights": v["rn"], "revenue": round(v["rev"]),
              "new": v["new"], "cancelled": v["cancelled"], "modified": v["modified"]}
             for k, v in counter.items() if v["rn"] or v["rev"]]
    items.sort(key=lambda x: (-abs(x["roomNights"]), -abs(x["revenue"])))
    return items[:n]


def _driver():
    return {"rn": 0, "rev": 0.0, "new": 0, "cancelled": 0, "modified": 0}


def compute(days=DEFAULT_DAYS, since=None, months=DEFAULT_MONTHS, today=None, history=None, fx_rate=None):
    """Explains the change between `since` (default today - days) and today.
    history/fx_rate are injectable for tests."""
    today = today or be._today()
    months = max(1, min(int(months), MAX_MONTHS))
    if since is None:
        days = max(1, min(int(days), MAX_DAYS))
        since = today - timedelta(days=days)
    if since >= today:
        raise ValueError("since must be before today")
    if (today - since).days > MAX_DAYS:
        raise ValueError(f"Compare at most {MAX_DAYS} days back")
    before, after = since.isoformat(), today.isoformat()

    first = today.replace(day=1)
    start, end = first.isoformat(), _month_end(first, months).isoformat()
    if fx_rate is None:
        from .rms_workspace import get_settings
        fx_rate = get_settings()["usdIdrRate"]
    if history is None:
        history = be.version_history([(start, end)])
    previous = be.state_as_of(history, before)
    current = be.state_as_of(history, after)

    month_keys = []
    d = first
    while d.isoformat() <= end:
        month_keys.append(d.isoformat()[:7])
        d = _month_end(d, 1) + timedelta(days=1)

    def month_bucket():
        return {"rn": defaultdict(int), "rev": defaultdict(float), "otbBefore": [0, 0.0], "otbAfter": [0, 0.0],
                "channel": defaultdict(_driver), "market": defaultdict(_driver),
                "company": defaultdict(_driver), "segment": defaultdict(_driver)}

    by_month = {k: month_bucket() for k in month_keys}
    total = month_bucket()
    movements = []

    for rid in previous.keys() | current.keys():
        old, cur = previous.get(rid), current.get(rid)
        old_n = _nights(old, start, end, before, fx_rate)
        cur_n = _nights(cur, start, end, after, fx_rate)
        for nights, slot in ((old_n, "otbBefore"), (cur_n, "otbAfter")):
            for day, rate in nights.items():
                for b in (by_month[day[:7]], total):
                    b[slot][0] += 1
                    b[slot][1] += rate
        if not old_n and not cur_n:
            continue
        rn_by_month = defaultdict(int)
        rev_by_month = defaultdict(float)
        for day in old_n.keys() | cur_n.keys():
            rn_by_month[day[:7]] += (day in cur_n) - (day in old_n)
            rev_by_month[day[:7]] += cur_n.get(day, 0) - old_n.get(day, 0)
        rn_delta, rev_delta = sum(rn_by_month.values()), sum(rev_by_month.values())
        # A move between months nets to zero overall but still changes both months.
        if not any(rn_by_month.values()) and all(abs(v) < 1 for v in rev_by_month.values()):
            continue
        kind = _classify(old, cur, old_n, cur_n, before)
        ref = cur if cur_n else old
        dims = {"channel": channel_label(ref.get("company")), "market": ref.get("market") or "Unknown market",
                "company": ref.get("company") or "No company", "segment": "Group" if be.is_group(ref) else "FIT"}
        for key in rn_by_month.keys() | rev_by_month.keys():
            for b in (by_month[key], total):
                b["rn"][kind] += rn_by_month[key]
                b["rev"][kind] += rev_by_month[key]
                for dim, name in dims.items():
                    drv = b[dim][name]
                    drv["rn"] += rn_by_month[key]
                    drv["rev"] += rev_by_month[key]
                    drv[kind] += rn_by_month[key]
        movements.append({
            "reservationId": rid, "kind": kind, "roomNights": rn_delta, "revenue": round(rev_delta),
            "arrival": ref["arrival_date"], "departure": ref["departure_date"],
            "months": sorted(k for k, v in rn_by_month.items() if v), "roomType": ref.get("type_id"),
            **dims,
        })

    def shape(b):
        net_rn = sum(b["rn"].values())
        net_rev = sum(b["rev"].values())
        adr_before = b["otbBefore"][1] / b["otbBefore"][0] if b["otbBefore"][0] else None
        adr_after = b["otbAfter"][1] / b["otbAfter"][0] if b["otbAfter"][0] else None
        adr_change = round((adr_after / adr_before - 1) * 100, 1) if adr_before and adr_after else None
        return {
            "netRoomNights": net_rn, "netRevenue": round(net_rev),
            "byKind": {k: {"roomNights": b["rn"][k], "revenue": round(b["rev"][k])} for k in KINDS},
            "onTheBooks": {"before": {"roomNights": b["otbBefore"][0], "revenue": round(b["otbBefore"][1]),
                                      "adr": round(adr_before) if adr_before else None},
                           "after": {"roomNights": b["otbAfter"][0], "revenue": round(b["otbAfter"][1]),
                                     "adr": round(adr_after) if adr_after else None},
                           "adrChangePct": adr_change},
            "byChannel": _top(b["channel"]), "byMarket": _top(b["market"]),
            "byCompany": _top(b["company"]), "bySegment": _top(b["segment"], 2),
        }

    months_out = [{"month": k, "label": _month_label(k), **shape(by_month[k])} for k in month_keys]
    total_out = shape(total)
    movements.sort(key=lambda m: (-abs(m["roomNights"]), -abs(m["revenue"])))
    observed_from = getattr(history, "observed_from", None)
    return {
        "since": before, "until": after, "start": start, "end": end,
        "quality": "observed" if observed_from and before >= observed_from else "estimated",
        "total": total_out,
        "months": months_out,
        "topMovements": movements[:TOP_MOVEMENTS],
        "summary": summarize(total_out, months_out, before, after),
        "basis": "Gross room revenue (IDR) and confirmed room-nights from the booking cache - not occupancy.",
    }


def _driver_phrase(drivers, kind, positive):
    picks = [d for d in drivers if (d[kind] > 0 if positive else d[kind] < 0)]
    picks.sort(key=lambda d: -abs(d[kind]))
    return ", ".join(f"{d['name']} {_fmt_rn(d[kind])}" for d in picks[:2])


def summarize(total, months, before, after):
    """Deterministic plain-English lines, most impactful first."""
    lines = []
    if not any(total["byKind"][k]["roomNights"] or total["byKind"][k]["revenue"] for k in KINDS):
        return [f"No change on the books between {before} and {after}."]
    k = total["byKind"]
    lines.append(
        f"Since {before}: {_fmt_rn(total['netRoomNights'])} room-nights net, {_fmt_idr(total['netRevenue'])} "
        f"({_fmt_rn(k['new']['roomNights'])} new, {_fmt_rn(k['cancelled']['roomNights'])} cancelled, "
        f"{_fmt_rn(k['modified']['roomNights'])} modified).")
    ranked = sorted((m for m in months if any(m["byKind"][x]["roomNights"] for x in KINDS)),
                    key=lambda m: -(abs(m["byKind"]["new"]["roomNights"]) + abs(m["byKind"]["cancelled"]["roomNights"])
                                    + abs(m["byKind"]["modified"]["roomNights"])))
    for m in ranked:
        mk = m["byKind"]
        parts = []
        if mk["new"]["roomNights"]:
            who = _driver_phrase(m["byChannel"], "new", True)
            parts.append(f"{_fmt_rn(mk['new']['roomNights'])} RN new" + (f" ({who})" if who else ""))
        if mk["cancelled"]["roomNights"]:
            who = _driver_phrase(m["byChannel"], "cancelled", False)
            parts.append(f"{_fmt_rn(mk['cancelled']['roomNights'])} RN cancelled" + (f" ({who})" if who else ""))
        if mk["modified"]["roomNights"]:
            parts.append(f"{_fmt_rn(mk['modified']['roomNights'])} RN from changes")
        line = f"{m['label']}: {_fmt_rn(m['netRoomNights'])} RN net, {_fmt_idr(m['netRevenue'])} - " + "; ".join(parts)
        adr = m["onTheBooks"]["adrChangePct"]
        if adr is not None and abs(adr) >= 1:
            line += f"; ADR on the books {adr:+.1f}%"
        lines.append(line + ".")
    return lines
