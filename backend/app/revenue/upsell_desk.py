"""Front-office upgrade list: today's arrivals worth an upgrade pitch at
check-in, with an asking price and a floor price, and a record of what the
desk did with each offer (sold / declined).

Built on upsell_spotter: an arrival qualifies when it's booked in a room type
that's nearly full on its arrival night and a higher category on its ladder
has rooms to spare on EVERY night of the stay (within the 30-night window
the spotter covers). Prices are per night from that night's BAR gap:

    asking = ASKING share of the gap, floor = FLOOR share of the gap

The floor is the lowest the desk may negotiate to without calling the
revenue team. Outcomes are kept in upsell_outcomes.json in the runtime data
dir, one per (reservation, arrival date), so a free upgrade can't slip
through unrecorded: anything sold below the floor is flagged.

No guest names or contact details - the booking cache has none.
"""

import json
import os
import threading
from datetime import date, datetime, timedelta, timezone

from ..infrastructure.paths import get_data_path
from . import booking_events as be
from . import upsell_spotter as us

OUTCOMES_FILE = "upsell_outcomes.json"
DEFAULT_ASKING_SHARE = 50
DEFAULT_FLOOR_SHARE = 30
STATUSES = ("sold", "declined")

_lock = threading.Lock()


class OutcomeError(ValueError):
    pass


def _load():
    path = get_data_path(OUTCOMES_FILE)
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    return data if isinstance(data, dict) else {}


def _save(data):
    path = get_data_path(OUTCOMES_FILE)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


def _key(reservation_id, day):
    return f"{int(reservation_id)}:{day}"


def _round(v):
    return round(v, -3)


def arrivals(day=None, asking_share=DEFAULT_ASKING_SHARE, floor_share=DEFAULT_FLOOR_SHARE, **spotter_kwargs):
    """Arrivals on `day` (default today) to pitch an upgrade to, best prospect first."""
    asking_share = float(asking_share)
    floor_share = float(floor_share)
    if not 0 < floor_share <= asking_share <= 100:
        raise us.UpsellError("Need 0 < floor share <= asking share <= 100")
    today = be._today()
    day = day or today
    if isinstance(day, str):
        day = date.fromisoformat(day)

    bookings = spotter_kwargs.pop("bookings", None)
    if bookings is None:
        bookings = us._arriving_bookings(day.isoformat(), day.isoformat())
    bookings = [b for b in bookings if b["arrival_date"] == day.isoformat()]
    longest = max([int(b.get("nights") or 1) for b in bookings] or [1])
    spot = us.opportunities(days=min(us.MAX_DAYS, longest), today=day, bookings=[], **spotter_kwargs)
    paths_by_night = {n["date"]: n.get("paths", []) for n in spot["nights"]}
    outcomes = _load()

    offers, groups = [], 0
    for b in bookings:
        room = us.TYPE_CODE_ROOM.get(b.get("type_id"))
        if not room:
            continue
        if us.is_group_booking(b):
            groups += 1
            continue
        nights = [(day + timedelta(days=i)).isoformat() for i in range(min(int(b.get("nights") or 1), us.MAX_DAYS))]
        first = [p for p in paths_by_night.get(nights[0], []) if p["from"] == room]
        offer = None
        for path in first:
            per_night = []
            for night in nights:
                match = next((p for p in paths_by_night.get(night, []) if p["from"] == room and p["to"] == path["to"]), None)
                if match is None:
                    break
                per_night.append(match)
            if len(per_night) == len(nights):
                offer = (path["to"], per_night)
                break
        if offer is None:
            continue
        to_room, per_night = offer
        asking = [_round(p["rateGap"] * asking_share / 100) for p in per_night]
        floor = [_round(p["rateGap"] * floor_share / 100) for p in per_night]
        score, why = us.upsell_score(b, room)
        record = outcomes.get(_key(b["reservation_id"], day.isoformat()))
        offers.append({
            "reservationId": b["reservation_id"], "arrival": day.isoformat(), "departure": b["departure_date"],
            "nights": len(nights), "roomType": room, "roomTypeCode": b.get("type_id"),
            "channel": be.channel_bucket(b.get("company"))[1],
            "offerRoom": to_room,
            "askingPerNight": round(sum(asking) / len(asking)), "floorPerNight": round(sum(floor) / len(floor)),
            "askingTotal": sum(asking), "floorTotal": sum(floor),
            "score": score, "why": why, "lowPotential": score < us.LOW_POTENTIAL_BELOW,
            "outcome": record,
        })
    offers.sort(key=lambda o: (-o["score"], o["reservationId"]))

    sold = [o for o in offers if (o["outcome"] or {}).get("status") == "sold"]
    return {
        "date": day.isoformat(),
        "settings": {"askingSharePct": asking_share, "floorSharePct": floor_share},
        "summary": {
            "offers": len(offers),
            "potentialAtAsking": sum(o["askingTotal"] for o in offers),
            "sold": len(sold),
            "declined": sum(1 for o in offers if (o["outcome"] or {}).get("status") == "declined"),
            "pending": sum(1 for o in offers if not o["outcome"]),
            "soldRevenue": sum(o["outcome"]["soldPrice"] for o in sold),
            "soldBelowFloor": sum(1 for o in sold if o["outcome"].get("belowFloor")),
        },
        "offers": offers,
        "groupBookingsSkipped": groups,
        "scoreLimits": us.SCORE_LIMITS,
        "note": ("Asking and floor are per-night shares of the BAR gap, summed over the stay. "
                 "Below the floor, check with the revenue team first."),
    }


def record_outcome(data, recorded_by=None):
    try:
        reservation_id = int(data.get("reservationId"))
    except (TypeError, ValueError):
        raise OutcomeError("reservationId must be a number")
    day = str(data.get("date") or "")
    try:
        date.fromisoformat(day)
    except ValueError:
        raise OutcomeError("date must be YYYY-MM-DD")
    status = data.get("status")
    if status not in STATUSES and status != "clear":
        raise OutcomeError("status must be sold, declined or clear")
    with _lock:
        outcomes = _load()
        key = _key(reservation_id, day)
        if status == "clear":
            outcomes.pop(key, None)
            _save(outcomes)
            return None
        sold_price = None
        if status == "sold":
            try:
                sold_price = float(data.get("soldPrice"))
            except (TypeError, ValueError):
                raise OutcomeError("soldPrice is required for a sale (total for the stay, IDR)")
            if sold_price < 0:
                raise OutcomeError("soldPrice can't be negative")
        floor_total = data.get("floorTotal")
        record = {
            "status": status,
            "offerRoom": data.get("offerRoom"),
            "soldPrice": sold_price,
            "belowFloor": bool(status == "sold" and floor_total is not None and sold_price < float(floor_total)),
            "recordedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "recordedBy": recorded_by,
        }
        outcomes[key] = record
        _save(outcomes)
        return record
