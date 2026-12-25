"""Upsell spotter: upgrade paths from nearly-full to under-filled room types."""
from datetime import date

import pytest

from app.integrations.pms.fast_allotment_updater import FULL_ROOM_TYPE_CONFIG
from app.revenue import upsell_spotter as us
from app.revenue.yield_engine import ROOM_CAPS

TODAY = date(2027, 2, 10)
RATES = {
    "Deluxe Room": {"BAR5": 2_300_000, "BAR7": 2_000_000},
    "Deluxe Pool Access": {"BAR5": 2_800_000},
    "Premiere Room": {"BAR5": 2_600_000, "BAR7": 2_400_000},
    "Premiere Room Lagoon Access": {"BAR5": 3_000_000},
    "Family Premiere Room": {"BAR5": 3_200_000},
    "Premiere Suite Room": {"BAR5": 4_500_000},
}


def inv(day, **remaining):
    """Combined-inventory row: every room type half empty unless overridden."""
    row = {"Date": day, "Occupancy": 50.0}
    row.update({room: cap - cap // 2 for room, cap in ROOM_CAPS.items()})
    row.update({k.replace("_", " "): v for k, v in remaining.items()})
    return row


def run(rows, **kw):
    kw.setdefault("rates_by_room", RATES)
    kw.setdefault("last_applied", {})
    kw.setdefault("bookings", [])
    kw.setdefault("pms_occupancy", {})
    return us.opportunities(today=TODAY, inventory_rows=rows, **kw)


def test_ladder_uses_real_room_types_and_codes():
    names = set(ROOM_CAPS)
    assert set(us.UPGRADE_LADDER) <= names
    assert all(set(targets) <= names for targets in us.UPGRADE_LADDER.values())
    assert set(us.TYPE_CODE_ROOM) == {c["checkbox_value"] for c in FULL_ROOM_TYPE_CONFIG.values()}
    assert set(us.TYPE_CODE_ROOM.values()) == names


def test_full_deluxe_upsells_into_empty_pool_access_at_half_the_gap():
    # Deluxe 160 rooms, 4 left (97.5% full). Pool Access 22 rooms, 20 left.
    r = run([inv("2027-02-10", **{"Deluxe Room": 4, "Deluxe Pool Access": 20})], days=1)
    night = r["nights"][0]
    assert night["constrained"] == ["Deluxe Room"]
    first = night["paths"][0]
    assert (first["from"], first["to"]) == ("Deluxe Room", "Deluxe Pool Access")
    # 85% max fill keeps ceil(22 * 0.15) = 4 Pool Access rooms back -> 16 to upsell.
    assert first["upsellRooms"] == 16
    assert first["rateGap"] == 500_000 and first["suggestedPrice"] == 250_000
    assert first["potentialRevenue"] == 16 * 250_000
    assert r["summary"]["upsellRoomNights"] == sum(p["upsellRooms"] for p in night["paths"])


def test_applied_bar_level_is_used_for_dynamic_rooms():
    rows = [inv("2027-02-10", **{"Deluxe Room": 2, "Deluxe Pool Access": 20})]
    r = run(rows, days=1, last_applied={"deluxe": {"2027-02-10": "BAR7"}})
    path = r["nights"][0]["paths"][0]
    assert path["fromLevel"] == "BAR7" and path["rateGap"] == 800_000


def test_no_opportunity_when_nothing_is_constrained_or_targets_are_full():
    assert run([inv("2027-02-10")], days=1)["summary"]["upsellRoomNights"] == 0
    full = {room: 0 for room in ROOM_CAPS}
    r = run([inv("2027-02-10", **full)], days=1)
    assert r["nights"][0]["paths"] == []


def test_targets_are_arriving_bookings_in_the_constrained_type():
    rows = [inv("2027-02-10", **{"Deluxe Room": 4, "Deluxe Pool Access": 20})]
    bookings = [
        {"reservation_id": 7, "arrival_date": "2027-02-10", "departure_date": "2027-02-13", "nights": 3,
         "status": "D", "type_id": "DLT", "company": "Booking.com"},
        {"reservation_id": 8, "arrival_date": "2027-02-10", "departure_date": "2027-02-12", "nights": 2,
         "status": "D", "type_id": "AVP", "company": None},  # villa: not constrained
    ]
    r = run(rows, days=1, bookings=bookings)
    assert [t["reservationId"] for t in r["targets"]] == [7]
    t = r["targets"][0]
    assert t["channel"] == "Booking.com" and "Deluxe Pool Access" in t["upgradeTo"]
    assert "guest" not in str(t).lower()


def test_missing_inventory_night_is_flagged():
    r = run([], days=2)
    assert all(not n["inventoryAvailable"] for n in r["nights"])


@pytest.mark.parametrize("kw", [{"days": 0}, {"days": 31}, {"price_share": 0}, {"full_at": 120}])
def test_bad_settings_are_rejected(kw):
    with pytest.raises(us.UpsellError):
        run([], **kw)


# --- upsell potential score ---------------------------------------------------

def bk(rid, nights=3, company="Booking.com", type_id="DLT", booked="2026-12-01", group=None, arrival="2027-02-10"):
    dep = date.fromisoformat(arrival).toordinal() + nights
    return {"reservation_id": rid, "reservation_date": booked, "arrival_date": arrival,
            "departure_date": date.fromordinal(dep).isoformat(), "nights": nights, "status": "D",
            "type_id": type_id, "company": company, "group_description": group}


def test_score_rewards_long_direct_entry_category_stays():
    long_direct, why = us.upsell_score(bk(1, nights=5, company="Santika Online Reservation"), "Deluxe Room")
    short_wholesale, why2 = us.upsell_score(bk(2, nights=1, company="Panorama Destination", booked="2027-02-09"),
                                            "Deluxe Room")
    assert long_direct > short_wholesale
    assert "direct booking" in why and "entry category" in why
    assert "1 night only" in why2 and "last-minute booking" in why2
    assert 0 <= short_wholesale <= long_direct <= 100


def test_targets_skip_groups_and_sort_by_score():
    rows = [inv("2027-02-10", **{"Deluxe Room": 4, "Deluxe Pool Access": 20})]
    bookings = [bk(1, nights=1), bk(2, nights=6, company="Santika Online Reservation"),
                bk(3, nights=4, group="LABOREX SEN")]
    r = run(rows, days=1, bookings=bookings)
    assert [t["reservationId"] for t in r["targets"]] == [2, 1]
    assert r["groupBookingsSkipped"] == 1 and r["targets"][0]["why"]
    assert "honeymoon" in r["scoreLimits"]


# --- front-office arrivals list -------------------------------------------------

from app.revenue import upsell_desk as desk  # noqa: E402


@pytest.fixture
def desk_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(desk, "get_data_path", lambda name: str(tmp_path / name))
    monkeypatch.setattr(desk.be, "_today", lambda: TODAY)
    return tmp_path


def desk_list(rows, bookings, **kw):
    return desk.arrivals("2027-02-10", bookings=bookings, inventory_rows=rows, rates_by_room=RATES,
                         last_applied={}, pms_occupancy={}, **kw)


def test_desk_list_prices_every_night_and_ranks_prospects(desk_dir):
    rows = [inv(d, **{"Deluxe Room": 4, "Deluxe Pool Access": 20})
            for d in ("2027-02-10", "2027-02-11", "2027-02-12")]
    bookings = [bk(1, nights=1), bk(2, nights=3, company="Santika Online Reservation"),
                bk(3, nights=2, group="COPHARMED"), bk(4, nights=2, arrival="2027-02-11")]
    r = desk_list(rows, bookings)
    assert [o["reservationId"] for o in r["offers"]] == [2, 1]  # group and tomorrow's arrival left out
    top = r["offers"][0]
    assert top["offerRoom"] == "Deluxe Pool Access"
    # Gap 500k: asking 50% = 250k, floor 30% = 150k, per night over 3 nights.
    assert (top["askingPerNight"], top["floorPerNight"]) == (250_000, 150_000)
    assert (top["askingTotal"], top["floorTotal"]) == (750_000, 450_000)
    assert r["groupBookingsSkipped"] == 1 and r["summary"]["pending"] == 2


def test_desk_skips_a_stay_whose_upgrade_room_runs_out_midway(desk_dir):
    rows = [inv("2027-02-10", **{"Deluxe Room": 4, "Deluxe Pool Access": 20}),
            inv("2027-02-11", **{"Deluxe Room": 4, "Deluxe Pool Access": 0,
                                 "Premiere Room": 0, "Premiere Room Lagoon Access": 0})]
    r = desk_list(rows, [bk(1, nights=2)])
    assert r["offers"] == []


def test_outcomes_are_recorded_and_flag_below_floor_sales(desk_dir):
    rows = [inv(d, **{"Deluxe Room": 4, "Deluxe Pool Access": 20}) for d in ("2027-02-10", "2027-02-11")]
    bookings = [bk(1, nights=2), bk(2, nights=2, company="Santika Online Reservation")]
    sold = desk.record_outcome({"reservationId": 2, "date": "2027-02-10", "status": "sold",
                                "soldPrice": 200_000, "floorTotal": 300_000, "offerRoom": "Deluxe Pool Access"},
                               recorded_by="fo1")
    assert sold["belowFloor"] is True and sold["recordedBy"] == "fo1"
    desk.record_outcome({"reservationId": 1, "date": "2027-02-10", "status": "declined"})
    s = desk_list(rows, bookings)["summary"]
    assert (s["sold"], s["declined"], s["pending"], s["soldRevenue"], s["soldBelowFloor"]) == (1, 1, 0, 200_000, 1)
    desk.record_outcome({"reservationId": 1, "date": "2027-02-10", "status": "clear"})
    assert desk_list(rows, bookings)["summary"]["pending"] == 1


@pytest.mark.parametrize("payload", [
    {"reservationId": "x", "date": "2027-02-10", "status": "sold", "soldPrice": 1},
    {"reservationId": 1, "date": "bad", "status": "sold", "soldPrice": 1},
    {"reservationId": 1, "date": "2027-02-10", "status": "maybe"},
    {"reservationId": 1, "date": "2027-02-10", "status": "sold"},
    {"reservationId": 1, "date": "2027-02-10", "status": "sold", "soldPrice": -5},
])
def test_bad_outcomes_are_rejected(desk_dir, payload):
    with pytest.raises(desk.OutcomeError):
        desk.record_outcome(payload)


def test_floor_must_not_exceed_asking(desk_dir):
    with pytest.raises(us.UpsellError):
        desk_list([], [], asking_share=30, floor_share=50)
