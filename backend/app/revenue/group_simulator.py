"""Group what-if simulator: should we take this group block?

For each night of a proposed group stay, it compares the hotel *without* the
group against the hotel *with* it - occupancy, ADR and room revenue - and
nets out displacement: on nights the group would push the hotel past
capacity, it turns away transient (FIT) business that would otherwise have
booked, at that business's expected rate.

The "without group" forecast for each night is deliberately simple and
explainable, built only from data the console already has:

    on-the-books rooms   = the PMS's own rooms sold (ReportForecastOccupancy),
                           falling back to pace's confirmed rooms
    expected pickup      = how many rooms last year picked up from the same
                           lead time to the night itself (lyFinal - stly),
                           0 for past nights or when last year is unavailable
    forecast rooms       = min(capacity, on-the-books + expected pickup)
    FIT ADR              = last year's pickup ADR at that lead time when known,
                           else this night's on-the-books ADR, else the
                           stay's average on-the-books ADR

Existing reservations are never displaced - only the expected pickup can be.
If the group needs more rooms than are left after on-the-books business, the
shortfall is reported and only the rooms that fit are counted.

Revenue is GROSS room revenue in IDR, the same basis as pace. The group rate
is gross per room-night. An optional ancillary amount per group room-night
(e.g. meeting package / F&B spend) is reported separately and included in the
net gain, so a group that loses on rooms can still win on the total.
"""

from datetime import date, timedelta

from . import booking_events

DEFAULT_ROOM_COUNT = 493
MAX_NIGHTS = 60


class SimulationError(ValueError):
    pass


def _nights(arrival, departure):
    if departure <= arrival:
        raise SimulationError("Departure must be after arrival")
    n = (departure - arrival).days
    if n > MAX_NIGHTS:
        raise SimulationError(f"A group stay can be at most {MAX_NIGHTS} nights")
    return [arrival + timedelta(days=i) for i in range(n)]


def _rooms_per_night(rooms, nights):
    if isinstance(rooms, (list, tuple)):
        if len(rooms) != len(nights):
            raise SimulationError(f"Give one room count per night ({len(nights)} nights)")
        values = [int(r) for r in rooms]
    else:
        values = [int(rooms)] * len(nights)
    if any(v < 0 for v in values) or not any(values):
        raise SimulationError("Rooms per night must be zero or more, and at least one night above zero")
    return values


def _pct(rooms, capacity):
    return round(rooms / capacity * 100, 1) if capacity else None


def _adr(revenue, rooms):
    return round(revenue / rooms) if rooms else None


def simulate(arrival, departure, rooms, rate, ancillary_per_room_night=0, today=None, pace_rows=None):
    """arrival/departure: date or 'YYYY-MM-DD' (departure = check-out day).
    rooms: int for every night, or a list with one count per night.
    rate: gross group rate per room-night in IDR.
    pace_rows: injectable for tests; otherwise read from booking_events.pace_table()."""
    arrival = date.fromisoformat(arrival) if isinstance(arrival, str) else arrival
    departure = date.fromisoformat(departure) if isinstance(departure, str) else departure
    nights = _nights(arrival, departure)
    group_rooms = _rooms_per_night(rooms, nights)
    rate = float(rate)
    if rate < 0:
        raise SimulationError("Rate can't be negative")
    ancillary = float(ancillary_per_room_night or 0)
    today = today or booking_events._today()

    if pace_rows is None:
        pace_rows = booking_events.pace_table(nights[0].isoformat(), nights[-1].isoformat(), today=today)
    by_date = {r["date"]: r for r in pace_rows}

    # Average on-the-books ADR across the stay - the last fallback for FIT ADR.
    otb_rev = sum(by_date.get(n.isoformat(), {}).get("revenue") or 0 for n in nights)
    otb_rooms_pace = sum(by_date.get(n.isoformat(), {}).get("rooms") or 0 for n in nights)
    stay_adr = otb_rev / otb_rooms_pace if otb_rooms_pace else None

    out_nights, warnings = [], []
    for night, g_rooms in zip(nights, group_rooms):
        day = night.isoformat()
        row = by_date.get(day, {})
        capacity = row.get("pmsRoomCount") or DEFAULT_ROOM_COUNT
        pace_rooms = row.get("rooms") or 0
        otb_rooms = row.get("pmsRoomsSold") if row.get("pmsRoomsSold") is not None else pace_rooms
        otb_revenue = row.get("revenue") or 0
        night_adr = otb_revenue / pace_rooms if pace_rooms else None

        pickup, pickup_basis, pickup_adr = 0, "none", None
        if night >= today and row.get("lyFinalRooms") is not None and row.get("stlyRooms") is not None:
            pickup = max(0, row["lyFinalRooms"] - row["stlyRooms"])
            pickup_basis = "last_year"
            ly_rev = (row.get("lyFinalRevenue") or 0) - (row.get("stlyRevenue") or 0)
            if pickup and ly_rev > 0:
                pickup_adr = ly_rev / pickup
        elif night < today:
            pickup_basis = "past"
        fit_adr = pickup_adr or night_adr or stay_adr or 0

        forecast_rooms = min(capacity, otb_rooms + pickup)
        pickup = forecast_rooms - otb_rooms if forecast_rooms > otb_rooms else 0
        without_revenue = otb_revenue + pickup * fit_adr

        room_left = max(0, capacity - otb_rooms)
        fits = min(g_rooms, room_left)
        if fits < g_rooms:
            warnings.append(f"{day}: only {fits} of {g_rooms} group rooms fit after existing bookings")
        displaced = max(0, forecast_rooms + fits - capacity)
        displaced = min(displaced, pickup)
        with_rooms = forecast_rooms - displaced + fits
        group_revenue = fits * rate
        with_revenue = without_revenue - displaced * fit_adr + group_revenue

        out_nights.append({
            "date": day,
            "capacity": capacity,
            "onTheBooksRooms": otb_rooms,
            "expectedPickup": pickup,
            "pickupBasis": pickup_basis,
            "fitAdr": round(fit_adr),
            "groupRoomsRequested": g_rooms,
            "groupRooms": fits,
            "displacedRooms": displaced,
            "displacementCost": round(displaced * fit_adr),
            "without": {"rooms": forecast_rooms, "occupancy": _pct(forecast_rooms, capacity),
                        "revenue": round(without_revenue), "adr": _adr(without_revenue, forecast_rooms)},
            "with": {"rooms": with_rooms, "occupancy": _pct(with_rooms, capacity),
                     "revenue": round(with_revenue), "adr": _adr(with_revenue, with_rooms)},
        })

    def total(key):
        rooms_ = sum(n[key]["rooms"] for n in out_nights)
        cap = sum(n["capacity"] for n in out_nights)
        rev = sum(n[key]["revenue"] for n in out_nights)
        return {"roomNights": rooms_, "occupancy": _pct(rooms_, cap), "revenue": rev, "adr": _adr(rev, rooms_)}

    without, with_ = total("without"), total("with")
    group_room_nights = sum(n["groupRooms"] for n in out_nights)
    displacement_cost = sum(n["displacementCost"] for n in out_nights)
    displaced_room_nights = sum(n["displacedRooms"] for n in out_nights)
    ancillary_revenue = round(group_room_nights * ancillary)
    room_gain = with_["revenue"] - without["revenue"]
    net_gain = room_gain + ancillary_revenue
    # The group room rate at which the group exactly pays for what it displaces.
    break_even_rate = round(displacement_cost / group_room_nights) if group_room_nights else None

    if net_gain > 0:
        verdict = "take"
        reason = (f"Adds IDR {net_gain:,.0f} after IDR {displacement_cost:,.0f} of displaced FIT business"
                  if displacement_cost else f"Adds IDR {net_gain:,.0f} with no FIT business displaced")
    elif net_gain == 0:
        verdict = "neutral"
        reason = "The group only replaces FIT business it displaces"
    else:
        verdict = "decline_or_renegotiate"
        reason = (f"Loses IDR {-net_gain:,.0f}: it displaces FIT business worth more than it brings. "
                  f"Break-even group rate is about IDR {break_even_rate:,.0f} per room-night")

    return {
        "inputs": {"arrival": arrival.isoformat(), "departure": departure.isoformat(),
                   "nights": len(nights), "roomsPerNight": group_rooms, "rate": rate,
                   "ancillaryPerRoomNight": ancillary, "basis": "gross room revenue, IDR"},
        "summary": {
            "verdict": verdict,
            "reason": reason,
            "groupRoomNights": group_room_nights,
            "groupRoomRevenue": round(group_room_nights * rate),
            "ancillaryRevenue": ancillary_revenue,
            "displacedRoomNights": displaced_room_nights,
            "displacementCost": displacement_cost,
            "roomRevenueGain": room_gain,
            "netGain": net_gain,
            "breakEvenRate": break_even_rate,
            "without": without,
            "with": with_,
        },
        "nights": out_nights,
        "warnings": warnings,
        "method": ("Forecast = PMS rooms sold + last year's pickup from the same lead time, capped at capacity. "
                   "Displacement removes expected FIT pickup (never existing bookings) at its expected ADR."),
    }
