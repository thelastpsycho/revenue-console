"""Group what-if simulator: with/without the group, net of displaced FIT."""
from datetime import date

import pytest

from app.revenue import group_simulator as gs

TODAY = date(2027, 1, 10)


def night(day, sold, revenue, stly=None, ly_final=None, ly_rev=None, stly_rev=None, count=100):
    return {"date": day, "rooms": sold, "revenue": revenue, "pmsRoomsSold": sold, "pmsRoomCount": count,
            "stlyRooms": stly, "lyFinalRooms": ly_final, "stlyRevenue": stly_rev, "lyFinalRevenue": ly_rev}


def test_quiet_nights_take_the_group_with_no_displacement():
    rows = [night("2027-02-20", 20, 40_000_000, stly=10, ly_final=30, stly_rev=20_000_000, ly_rev=60_000_000)]
    r = gs.simulate("2027-02-20", "2027-02-21", 25, 1_700_000, today=TODAY, pace_rows=rows)
    n = r["nights"][0]
    # 20 on the books + 20 expected pickup = 40 forecast; +25 group = 65, well under 100.
    assert (n["without"]["rooms"], n["with"]["rooms"], n["displacedRooms"]) == (40, 65, 0)
    assert n["fitAdr"] == 2_000_000
    assert r["summary"]["verdict"] == "take" and r["summary"]["netGain"] == 25 * 1_700_000
    assert r["summary"]["without"]["occupancy"] == 40.0 and r["summary"]["with"]["occupancy"] == 65.0


def test_busy_night_displaces_fit_pickup_and_can_lose_money():
    # 80 on the books, last year picked up 15 more at 3.0m -> forecast 95 of 100.
    rows = [night("2027-03-22", 80, 200_000_000, stly=70, ly_final=85, stly_rev=0, ly_rev=45_000_000)]
    r = gs.simulate("2027-03-22", "2027-03-23", 20, 1_850_000, today=TODAY, pace_rows=rows)
    n = r["nights"][0]
    assert n["displacedRooms"] == 15  # 95 + 20 = 115 -> 15 over capacity
    assert n["groupRooms"] == 20 and n["with"]["rooms"] == 100
    s = r["summary"]
    assert s["displacementCost"] == 15 * 3_000_000
    assert s["netGain"] == 20 * 1_850_000 - 15 * 3_000_000 < 0
    assert s["verdict"] == "decline_or_renegotiate"
    assert s["breakEvenRate"] == round(15 * 3_000_000 / 20)


def test_existing_bookings_are_never_displaced():
    rows = [night("2027-03-22", 95, 250_000_000, stly=90, ly_final=90)]  # no pickup expected
    r = gs.simulate("2027-03-22", "2027-03-23", 10, 2_000_000, today=TODAY, pace_rows=rows)
    n = r["nights"][0]
    assert (n["groupRooms"], n["displacedRooms"]) == (5, 0)
    assert r["warnings"] and "only 5 of 10" in r["warnings"][0]


def test_per_night_rooms_and_ancillary_can_tip_the_verdict():
    rows = [night("2027-03-22", 80, 200_000_000, stly=70, ly_final=85, stly_rev=0, ly_rev=45_000_000),
            night("2027-03-23", 30, 60_000_000)]
    r = gs.simulate("2027-03-22", "2027-03-24", [20, 20], 1_850_000, ancillary_per_room_night=550_000,
                    today=TODAY, pace_rows=rows)
    s = r["summary"]
    assert s["groupRoomNights"] == 40 and s["ancillaryRevenue"] == 40 * 550_000
    assert s["netGain"] == s["roomRevenueGain"] + s["ancillaryRevenue"]
    assert r["nights"][1]["pickupBasis"] == "none"


@pytest.mark.parametrize("args", [
    ("2027-03-22", "2027-03-22", 10, 1),   # zero nights
    ("2027-03-22", "2027-03-24", [10], 1),  # wrong per-night length
    ("2027-03-22", "2027-03-23", 0, 1),     # no rooms
    ("2027-03-22", "2027-03-23", 10, -5),   # negative rate
    ("2027-01-01", "2027-04-01", 10, 1),    # too long
])
def test_bad_inputs_are_rejected(args):
    with pytest.raises(gs.SimulationError):
        gs.simulate(*args, today=TODAY, pace_rows=[])
