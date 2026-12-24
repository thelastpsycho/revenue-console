"""Upsell spotter: paid-upgrade opportunities for the coming nights.

For each night in the window it compares the console's per-room-type
inventory (combined_inventory.db - rooms remaining per room type after the
last pipeline run) against each room type's physical count
(yield_engine.ROOM_CAPS), and walks an upgrade ladder: where a lower
category is nearly full and a higher one along its ladder still has plenty
of rooms, guests in the lower category are upgrade targets.

Per night and per path it reports the rooms that can be sold as upgrades,
the BAR rate gap between the two categories, a suggested paid-upgrade price
(a configurable share of that gap) and the potential extra revenue. It also
lists the bookings arriving in the constrained category on those nights, as
targets - reservation id, dates, room type and channel only (the booking
cache holds no guest names or contact details).

Selling an upgrade also frees a room in the category that's nearly full,
which can then be sold again - that knock-on value isn't counted here.

This is a read-only calculation layer (no PMS or channel writes), shaped so
other tools - the MCP, or later the pre-arrival concierge chat - can call it.

Whole-hotel occupancy, when shown, is the PMS's own figure (via
rms_forecast.hotel_occupancy), never a booking count.
"""

import math
from datetime import date, timedelta

from . import booking_events as be
from . import promotions
from .yield_engine import ROOM_CAPS
from ..stop_sale import rules as inventory

DEFAULT_DAYS = 7
MAX_DAYS = 30
DEFAULT_PRICE_SHARE = 50      # % of the BAR gap to ask for the upgrade
DEFAULT_FULL_AT = 85          # a source category this % full is "constrained"
DEFAULT_TARGET_MAX_FILL = 85  # never upsell a target past this % full
MAX_TARGETS = 300

# Which categories each room type can be upgraded into, best fit first.
# Names are combined_inventory's / yield_engine.ROOM_CAPS's room type names.
UPGRADE_LADDER = {
    "Deluxe Room": ["Deluxe Pool Access", "Premiere Room", "Premiere Room Lagoon Access"],
    "Deluxe Pool Access": ["Premiere Room Lagoon Access", "Deluxe Suite Room"],
    "Premiere Room": ["Premiere Room Lagoon Access", "Family Premiere Room", "Premiere Suite Room"],
    "Premiere Room Lagoon Access": ["Premiere Suite Room", "Deluxe Suite Room"],
    "Family Premiere Room": ["Premiere Suite Room"],
    "Deluxe Suite Room": ["Premiere Suite Room", "The Anvaya Suite No Pool"],
    "Premiere Suite Room": ["The Anvaya Suite No Pool", "Beach Front Private Suite Room"],
    "The Anvaya Suite No Pool": ["The Anvaya Suite Whirpool", "The Anvaya Suite With Pool"],
    "Beach Front Private Suite Room": ["The Anvaya Suite With Pool"],
    "The Anvaya Suite Whirpool": ["The Anvaya Suite With Pool"],
}

# PMS type code (bookings.type_id, after booking_events' alias folding) ->
# room type name, matching fast_allotment_updater.FULL_ROOM_TYPE_CONFIG.
TYPE_CODE_ROOM = {
    "DLT": "Deluxe Room",
    "DLTP": "Deluxe Pool Access",
    "PRKG": "Premiere Room",
    "PRKL": "Premiere Room Lagoon Access",
    "FAM": "Family Premiere Room",
    "DLS": "Deluxe Suite Room",
    "PSU": "Premiere Suite Room",
    "BFS": "Beach Front Private Suite Room",
    "AVS": "The Anvaya Suite No Pool",
    "ASW": "The Anvaya Suite Whirpool",
    "ASP": "The Anvaya Suite With Pool",
    "AVR": "The Anvaya Residence",
    "AVP": "The Anvaya Villa",
}
ROOM_TYPE_CODE = {name: code for code, name in TYPE_CODE_ROOM.items()}

# bar_last_applied.json keys for the two dynamically re-levelled room types.
DYNAMIC_BAR_KEYS = {name: key for name, key in promotions.DYNAMIC_ROOM_KEYS.items()}


# Upsell potential score (0-100), from fields the booking cache actually has.
# It holds no guest names, notes or remarks, so occasions like a honeymoon or
# anniversary can't be detected - a known limit, shown on the page.
SCORE_BASE = 50
SCORE_PER_EXTRA_NIGHT = 8        # the upgrade price adds up over every night
SCORE_NIGHTS_CAP = 32
SCORE_ONE_NIGHT = -15
SCORE_LOWEST_CATEGORY = 10       # booked the entry category of its ladder
SCORE_DIRECT = 15                # Santika Online: our own guest, easiest to upsell
SCORE_OTA = 0
SCORE_OTHER_CHANNEL = -10        # wholesale / corporate / offline: often package or company-paid
SCORE_LONG_LEAD = 5              # planned leisure trip (booked LONG_LEAD_DAYS+ ahead)
LONG_LEAD_DAYS = 60
SCORE_LAST_MINUTE = -5           # booked within LAST_MINUTE_DAYS of arrival, often price-driven
LAST_MINUTE_DAYS = 3
LOW_POTENTIAL_BELOW = 40         # flagged "low potential" - pitch only if the desk has time
OTA_CHANNELS = {"booking_com", "agoda", "traveloka", "expedia", "tiket_com", "trip_com"}

# Room types no ladder upgrades INTO - the entry category of a ladder.
_LADDER_TARGETS = {t for targets in UPGRADE_LADDER.values() for t in targets}


def upsell_score(booking, room):
    """(score 0-100, [reasons]) for one booking booked in `room`."""
    score, why = SCORE_BASE, []
    nights = int(booking.get("nights") or 1)
    if nights <= 1:
        score += SCORE_ONE_NIGHT
        why.append("1 night only")
    else:
        bonus = min(SCORE_NIGHTS_CAP, (nights - 1) * SCORE_PER_EXTRA_NIGHT)
        score += bonus
        why.append(f"{nights} nights")
    if room not in _LADDER_TARGETS:
        score += SCORE_LOWEST_CATEGORY
        why.append("entry category")
    bucket_id, label = be.channel_bucket(booking.get("company"))
    if bucket_id == "direct":
        score += SCORE_DIRECT
        why.append("direct booking")
    elif bucket_id in OTA_CHANNELS:
        score += SCORE_OTA
    elif bucket_id == "other":
        score += SCORE_OTHER_CHANNEL
        why.append("wholesale/corporate")
    booked, arrival = booking.get("reservation_date"), booking.get("arrival_date")
    if booked and arrival:
        lead = (date.fromisoformat(arrival[:10]) - date.fromisoformat(booked[:10])).days
        if lead >= LONG_LEAD_DAYS:
            score += SCORE_LONG_LEAD
            why.append(f"booked {lead} days ahead")
        elif lead <= LAST_MINUTE_DAYS:
            score += SCORE_LAST_MINUTE
            why.append("last-minute booking")
    return max(0, min(100, score)), why


def is_group_booking(booking):
    return bool((booking.get("group_description") or "").strip())


class UpsellError(ValueError):
    pass


def _pct(value, name, lo=0, hi=100):
    value = float(value)
    if not (lo <= value <= hi):
        raise UpsellError(f"{name} must be between {lo} and {hi}")
    return value


def bar_rate(rates_by_room, last_applied, room, day):
    """The BAR rate for `room` on `day` (IDR): the applied level for Deluxe/
    Premiere, the flat default level for everything else (promotions' rule)."""
    levels = rates_by_room.get(room) or {}
    level = None
    key = DYNAMIC_BAR_KEYS.get(room)
    if key:
        level = (last_applied.get(key) or {}).get(day)
    level = level or promotions.DEFAULT_BAR_LEVEL
    rate = levels.get(level)
    return (float(rate), level) if rate is not None else (None, level)


def _fill(cap, remaining):
    return round((cap - remaining) / cap * 100, 1) if cap else None


def opportunities(days=DEFAULT_DAYS, price_share=DEFAULT_PRICE_SHARE, full_at=DEFAULT_FULL_AT,
                  target_max_fill=DEFAULT_TARGET_MAX_FILL, today=None, inventory_rows=None,
                  rates_by_room=None, last_applied=None, bookings=None, pms_occupancy=None):
    """Upgrade opportunities for today .. today+days-1.

    The optional arguments after `today` are injectable for tests; by default
    they're read from combined_inventory.db, bar_rates.db,
    bar_last_applied.json, booking_events.db and the PMS occupancy cache."""
    days = int(days)
    if not 1 <= days <= MAX_DAYS:
        raise UpsellError(f"days must be between 1 and {MAX_DAYS}")
    price_share = _pct(price_share, "price share", 1, 100)
    full_at = _pct(full_at, "fullAt", 1, 100)
    target_max_fill = _pct(target_max_fill, "targetMaxFill", 1, 100)
    today = today or be._today()
    window = [(today + timedelta(days=i)).isoformat() for i in range(days)]

    if inventory_rows is None:
        inventory_rows = inventory.load_combined_rows()
    by_date = {r["Date"]: r for r in inventory_rows}
    if rates_by_room is None:
        rates_by_room = promotions._bar_rates_by_room()
    if last_applied is None:
        last_applied = promotions._load_last_applied()
    if bookings is None:
        bookings = _arriving_bookings(window[0], window[-1])
    if pms_occupancy is None:
        try:
            from .rms_forecast import hotel_occupancy
            pms_occupancy = hotel_occupancy(today, today + timedelta(days=days - 1))["rows"]
        except Exception:  # occupancy is context only - never block the page on it
            pms_occupancy = {}

    nights, total_rooms, total_revenue = [], 0, 0.0
    constrained_by_night = {}
    for day in window:
        row = by_date.get(day)
        if row is None:
            nights.append({"date": day, "inventoryAvailable": False, "rooms": [], "paths": [],
                           "pmsOccupancy": (pms_occupancy.get(day) or {}).get("occupancy")})
            continue
        status = {}
        for room, cap in ROOM_CAPS.items():
            remaining = row.get(room)
            if remaining is None:
                continue
            remaining = max(0, min(cap, int(remaining)))
            status[room] = {"room": room, "code": ROOM_TYPE_CODE.get(room), "capacity": cap,
                            "remaining": remaining, "fill": _fill(cap, remaining)}
        constrained = {r for r, s in status.items() if s["fill"] is not None and s["fill"] >= full_at}
        constrained_by_night[day] = constrained
        # Upgrade capacity per target: rooms above the buffer that keeps it at most target_max_fill full.
        pool = {r: max(0, s["remaining"] - math.ceil(s["capacity"] * (1 - target_max_fill / 100)))
                for r, s in status.items()}

        paths = []
        for source in sorted(constrained, key=lambda r: list(ROOM_CAPS).index(r)):
            in_house = status[source]["capacity"] - status[source]["remaining"]
            for target in UPGRADE_LADDER.get(source, []):
                if target not in status or target in constrained or pool.get(target, 0) <= 0 or in_house <= 0:
                    continue
                src_rate, src_level = bar_rate(rates_by_room, last_applied, source, day)
                tgt_rate, tgt_level = bar_rate(rates_by_room, last_applied, target, day)
                if src_rate is None or tgt_rate is None or tgt_rate <= src_rate:
                    continue
                rooms = min(pool[target], in_house)
                pool[target] -= rooms
                in_house -= rooms
                gap = tgt_rate - src_rate
                price = round(gap * price_share / 100, -3)
                revenue = rooms * price
                total_rooms += rooms
                total_revenue += revenue
                paths.append({
                    "from": source, "fromCode": ROOM_TYPE_CODE.get(source), "fromFill": status[source]["fill"],
                    "to": target, "toCode": ROOM_TYPE_CODE.get(target), "toFill": status[target]["fill"],
                    "upsellRooms": rooms,
                    "fromRate": src_rate, "fromLevel": src_level, "toRate": tgt_rate, "toLevel": tgt_level,
                    "rateGap": gap, "suggestedPrice": price, "potentialRevenue": revenue,
                })
        nights.append({
            "date": day, "inventoryAvailable": True,
            "pmsOccupancy": (pms_occupancy.get(day) or {}).get("occupancy"),
            "rooms": [status[r] for r in ROOM_CAPS if r in status],
            "constrained": sorted(constrained, key=lambda r: list(ROOM_CAPS).index(r)),
            "paths": paths,
        })

    targets, groups_skipped = [], 0
    for b in bookings:
        room = TYPE_CODE_ROOM.get(b.get("type_id"))
        if room and is_group_booking(b):
            groups_skipped += 1
            continue
        if room and room in constrained_by_night.get(b["arrival_date"], set()) and UPGRADE_LADDER.get(room):
            night = next((n for n in nights if n["date"] == b["arrival_date"]), None)
            if night and any(p["from"] == room for p in night["paths"]):
                targets.append({
                    "reservationId": b["reservation_id"], "arrival": b["arrival_date"],
                    "departure": b["departure_date"], "nights": b["nights"], "roomType": room,
                    "roomTypeCode": b.get("type_id"), "status": b["status"],
                    "channel": be.channel_bucket(b.get("company"))[1],
                    "upgradeTo": [p["to"] for p in night["paths"] if p["from"] == room],
                })
                score, why = upsell_score(b, room)
                targets[-1].update(score=score, why=why, lowPotential=score < LOW_POTENTIAL_BELOW)
    targets.sort(key=lambda t: (t["arrival"], -t["score"], t["reservationId"]))

    return {
        "start": window[0], "end": window[-1], "days": days,
        "settings": {"priceSharePct": price_share, "fullAtPct": full_at, "targetMaxFillPct": target_max_fill},
        "summary": {
            "nightsWithOpportunities": sum(1 for n in nights if n.get("paths")),
            "upsellRoomNights": total_rooms,
            "potentialRevenue": round(total_revenue),
            "targetBookings": len(targets),
        },
        "nights": nights,
        "targets": targets[:MAX_TARGETS],
        "targetsTruncated": len(targets) > MAX_TARGETS,
        "groupBookingsSkipped": groups_skipped,
        "scoreLimits": SCORE_LIMITS,
        "inventoryUpdatedAt": _safe_updated_at(),
        "ladder": UPGRADE_LADDER,
        "method": (f"A room type at least {full_at:g}% full is constrained. Each of its in-house rooms can move up "
                   f"its upgrade ladder into a category that stays at most {target_max_fill:g}% full; the price is "
                   f"{price_share:g}% of the BAR gap. The freed lower-category room's resale value isn't counted."),
    }


SCORE_LIMITS = ("Scored only from stay length, room type, channel and booking lead time. The booking cache "
                "holds no guest names, notes or remarks, so occasions like honeymoons or anniversaries "
                "can't be detected - the desk should still ask. Group-block bookings are left out.")


def _safe_updated_at():
    try:
        return inventory.combined_updated_at()
    except Exception:
        return None


def _arriving_bookings(start, end):
    """Active bookings arriving start..end - no guest data exists in the cache."""
    with be._db_lock, be._db() as conn:
        rows = conn.execute(
            "SELECT reservation_id, reservation_date, arrival_date, departure_date, nights, status, type_id,"
            " company, rate_type, group_description"
            " FROM bookings WHERE arrival_date BETWEEN ? AND ? AND status IN ('D', 'T')",
            (start, end)).fetchall()
    out = []
    for r in rows:
        r = dict(r)
        r["type_id"] = be.TYPE_ID_ALIASES.get(r.get("type_id"), r.get("type_id"))
        out.append(r)
    return out
