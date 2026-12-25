"""What changed: new / cancelled / modified attribution between two snapshots."""
from datetime import date

import pytest

from app.revenue import booking_events as be
from app.revenue import what_changed as wc

TODAY = date(2027, 1, 10)
BEFORE = "2027-01-09"


def payload(rid, booked, arrival, departure, status="D", rate=1_000_000, company="Booking.com",
            market="Online", group="", currency="IDR", cancelled_on=None):
    return {"reservation_id": rid, "reservation_date": booked, "arrival_date": arrival,
            "departure_date": departure, "status": status, "type_id": "DLT", "rate_type": "BAR",
            "rate_id": None, "market_id": 1, "market": market, "company_id": 1, "company": company,
            "group_id": None, "group_description": group, "nationality_id": None, "nationality": None,
            "room_rate": rate, "currency": currency, "cancelled_on": cancelled_on}


def history(*reservations, observed_from="2026-12-01"):
    h = be.BookingHistory()
    h.observed_from = observed_from
    for rid, versions in reservations:
        h[rid] = versions
    return h


def run(h, **kw):
    return wc.compute(today=TODAY, history=h, fx_rate=16000, **kw)


def test_new_cancelled_and_modified_are_split_and_attributed():
    h = history(
        # New since yesterday: 3 nights in February via a wholesaler.
        (1, [("2027-01-10", payload(1, "2027-01-10", "2027-02-05", "2027-02-08", company="Bedbank Co", market="Wholesale"))]),
        # Cancelled today: 2 nights in February, Booking.com.
        (2, [("2027-01-02", payload(2, "2027-01-02", "2027-02-10", "2027-02-12")),
             ("2027-01-10", payload(2, "2027-01-02", "2027-02-10", "2027-02-12", status="L", cancelled_on="2027-01-10"))]),
        # Extended by one night and re-rated.
        (3, [("2027-01-03", payload(3, "2027-01-03", "2027-02-20", "2027-02-22", rate=1_000_000)),
             ("2027-01-10", payload(3, "2027-01-03", "2027-02-20", "2027-02-23", rate=1_200_000))]),
        # Unchanged - must not appear.
        (4, [("2027-01-01", payload(4, "2027-01-01", "2027-02-01", "2027-02-03"))]),
    )
    r = run(h)
    t = r["total"]
    assert t["byKind"]["new"] == {"roomNights": 3, "revenue": 3_000_000}
    assert t["byKind"]["cancelled"] == {"roomNights": -2, "revenue": -2_000_000}
    assert t["byKind"]["modified"] == {"roomNights": 1, "revenue": 3 * 1_200_000 - 2 * 1_000_000}
    assert t["netRoomNights"] == 2
    feb = next(m for m in r["months"] if m["month"] == "2027-02")
    assert feb["netRoomNights"] == 2 and feb["onTheBooks"]["before"]["roomNights"] == 6
    channels = {c["name"]: c for c in feb["byChannel"]}
    assert channels["Wholesale / corporate / other"]["new"] == 3
    assert channels["Booking.com"]["cancelled"] == -2
    ids = [m["reservationId"] for m in r["topMovements"]]
    assert ids[0] == 1 and 4 not in ids
    assert r["topMovements"][0]["kind"] == "new"
    assert r["quality"] == "observed"


def test_summary_is_deterministic_and_ranked():
    h = history(
        (1, [("2027-01-10", payload(1, "2027-01-10", "2027-03-01", "2027-03-11"))]),  # +10 RN in March
        (2, [("2027-01-10", payload(2, "2027-01-10", "2027-02-01", "2027-02-02"))]),  # +1 RN in Feb
    )
    lines = run(h)["summary"]
    assert lines[0].startswith("Since 2027-01-09: +11 room-nights net")
    assert lines[1].startswith("Mar 2027: +10 RN net") and "Booking.com +10" in lines[1]
    assert lines[2].startswith("Feb 2027: +1 RN net")
    assert run(h)["summary"] == lines


def test_moving_a_booking_between_months_nets_to_zero_but_shows_both_months():
    h = history((5, [("2027-01-05", payload(5, "2027-01-05", "2027-02-27", "2027-03-01")),
                     ("2027-01-10", payload(5, "2027-01-05", "2027-03-05", "2027-03-07"))]))
    r = run(h)
    assert r["total"]["netRoomNights"] == 0
    months = {m["month"]: m["netRoomNights"] for m in r["months"]}
    assert months["2027-02"] == -2 and months["2027-03"] == 2
    assert r["topMovements"][0]["kind"] == "modified" and r["topMovements"][0]["months"] == ["2027-02", "2027-03"]


def test_no_change_and_window_limits():
    h = history((4, [("2027-01-01", payload(4, "2027-01-01", "2027-02-01", "2027-02-03"))]))
    r = run(h)
    assert r["summary"] == ["No change on the books between 2027-01-09 and 2027-01-10."]
    assert len(r["months"]) == 6 and r["start"] == "2027-01-01" and r["end"] == "2027-06-30"
    week = run(h, days=7)
    assert week["since"] == "2027-01-03"
    with pytest.raises(ValueError):
        run(h, since=date(2027, 1, 10))
    with pytest.raises(ValueError):
        run(h, since=date(2026, 11, 1))


def test_before_first_observation_is_flagged_estimated():
    h = history((1, [("2027-01-10", payload(1, "2027-01-10", "2027-02-05", "2027-02-06"))]),
                observed_from="2027-01-10")
    assert run(h)["quality"] == "estimated"


def test_usd_bookings_convert_at_the_settings_rate():
    h = history((1, [("2027-01-10", payload(1, "2027-01-10", "2027-02-05", "2027-02-06", rate=100, currency="USD"))]))
    assert run(h)["total"]["netRevenue"] == 1_600_000
