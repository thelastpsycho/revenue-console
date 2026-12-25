"""Cancellation analysis: history by channel/lead time, and the outlook."""
from datetime import date, timedelta

import pytest

from app.revenue import booking_events as be
from app.revenue import cancellations as cx

TODAY = date(2027, 1, 10)
_next_id = iter(range(1, 100_000))


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(be, "get_data_path", lambda name: str(tmp_path / name))
    monkeypatch.setattr(be, "_today", lambda: TODAY)
    monkeypatch.setattr(be, "_company_backfill_attempted", True)
    return tmp_path


def add(arrival, lead, nights=2, status="D", company="Booking.com", cancel_lead=None, group=None):
    """A booking made `lead` days before `arrival`; cancelled `cancel_lead` days before it if given."""
    arrival = date.fromisoformat(arrival) if isinstance(arrival, str) else arrival
    booked = arrival - timedelta(days=lead)
    cancelled_on = (arrival - timedelta(days=cancel_lead)).isoformat() if cancel_lead is not None else None
    rid = next(_next_id)
    with be._db() as conn:
        conn.execute(
            "INSERT INTO bookings (reservation_id, reservation_date, arrival_date, departure_date, nights, status,"
            " company, market, group_description, cancelled_on, synced_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (rid, booked.isoformat(), arrival.isoformat(), (arrival + timedelta(days=nights)).isoformat(), nights,
             "L" if cancel_lead is not None else status, company, "Online", group, cancelled_on, "x"))
        for i in range(nights):
            conn.execute("INSERT INTO booking_nights VALUES (?, ?)", (rid, (arrival + timedelta(days=i)).isoformat()))
    return rid


def test_history_breaks_down_by_channel_lead_time_and_segment():
    past = TODAY - timedelta(days=20)
    for _ in range(6):
        add(past, 45, company="Booking.com")
    for _ in range(4):
        add(past, 45, company="Booking.com", cancel_lead=10)
    for _ in range(5):
        add(past, 5, company="Santika Online Reservation")
    add(past, 100, company=None, group="Laborex", cancel_lead=40)
    add(past, 3, company=None, status="N")  # no-show, not a cancellation
    add(past, 3, company=None, status="Q")  # waiting list, not counted at all
    h = cx.history(today=TODAY)
    assert h["overall"]["bookings"] == 17 and h["overall"]["cancelled"] == 5 and h["overall"]["noShows"] == 1
    bdc = next(c for c in h["byChannel"] if c["bookings"] == 10)
    assert bdc["cancellationRate"] == 40.0 and bdc["medianDaysBeforeArrival"] == 10
    lead = {b["name"]: b for b in h["byLeadTime"]}
    assert lead["31-60 days"]["cancelled"] == 4 and lead["0-7 days"]["cancelled"] == 0
    seg = {s["name"]: s for s in h["bySegment"]}
    assert seg["Group"]["cancelled"] == 1
    assert sum(t["cancelled"] for t in h["cancelTiming"]) == 5


def test_outlook_uses_the_cohort_still_active_at_that_lead_time(monkeypatch):
    monkeypatch.setattr(cx, "MIN_SAMPLE", 5)
    past = TODAY - timedelta(days=30)
    # Past Booking.com bookings made 60 days out: of those still active 20 days out, half cancelled later.
    for _ in range(5):
        add(past, 60, company="Booking.com")
    for _ in range(5):
        add(past, 60, company="Booking.com", cancel_lead=5)
    for _ in range(5):
        add(past, 60, company="Booking.com", cancel_lead=40)  # cancelled before the 20-days-out mark
    future = TODAY + timedelta(days=20)
    add(future, 50, nights=2, company="Booking.com")
    add(future, 50, nights=2, company="Booking.com")
    o = cx.outlook(30, today=TODAY)
    assert o["onTheBooksRoomNights"] == 4
    # Cohort at 8-30 days out: active = 5 kept + 5 cancelled at 5 days = 10, half cancelled -> 50%.
    assert o["expectedCancelledRoomNights"] == 2.0 and o["expectedRate"] == 50.0
    night = next(n for n in o["byNight"] if n["date"] == future.isoformat())
    assert night["expectedCancelledRooms"] == 1.0
    assert o["basis"][0]["cohort"] == "channel + lead time"


def test_outlook_falls_back_when_a_channel_has_little_history(monkeypatch):
    monkeypatch.setattr(cx, "MIN_SAMPLE", 5)
    past = TODAY - timedelta(days=30)
    for _ in range(8):
        add(past, 40, company="Booking.com")
    for _ in range(2):
        add(past, 40, company="Booking.com", cancel_lead=3)
    add(TODAY + timedelta(days=10), 30, nights=1, company="Agoda")  # no Agoda history at all
    o = cx.outlook(30, today=TODAY)
    assert o["basis"][0]["cohort"] == "lead time" and o["expectedRate"] == 20.0


def test_empty_cache_is_handled():
    o = cx.outlook(30, today=TODAY)
    assert o["onTheBooksRoomNights"] == 0 and o["expectedRate"] is None
    assert cx.history(today=TODAY)["overall"]["cancellationRate"] is None
