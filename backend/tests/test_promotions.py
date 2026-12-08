"""Promotions catalog: CRUD validation and the channel/BAR-rate-derived computed fields."""

import json
import sqlite3

import pytest

from app.revenue import promotions as pr


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(pr, "get_data_path", lambda name: str(tmp_path / name))
    return tmp_path


def _seed_bar_rate(data_dir, room_type, rate, level=pr.DEFAULT_BAR_LEVEL):
    path = str(data_dir / pr.BAR_RATES_DB_FILE)
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE IF NOT EXISTS bar_rates (room_type TEXT, level TEXT, discount_pct REAL, rate REAL)")
    conn.execute("INSERT INTO bar_rates (room_type, level, discount_pct, rate) VALUES (?, ?, NULL, ?)",
                 (room_type, level, rate))
    conn.commit()
    conn.close()


def _seed_last_applied(data_dir, state):
    (data_dir / pr.LAST_APPLIED_FILE).write_text(json.dumps(state))


ROOM_TYPE = pr.upgrade_reserves.ROOM_TIERS[0]  # Deluxe Room
ROOM_TYPE_2 = pr.upgrade_reserves.ROOM_TIERS[1]  # Deluxe Pool Access (flat BAR5)


# --- channels -----------------------------------------------------------

def test_channels_are_seeded_with_known_defaults():
    channels = {c["channel"]: c["commissionPct"] for c in pr.list_channels()}
    assert channels == pr.SEED_CHANNEL_COMMISSIONS


def test_add_channel_round_trips():
    pr.add_channel({"channel": "Agoda", "commissionPct": 20})
    channels = {c["channel"]: c["commissionPct"] for c in pr.list_channels()}
    assert channels["Agoda"] == 20


def test_add_channel_rejects_duplicate():
    with pytest.raises(pr.ValidationError):
        pr.add_channel({"channel": "Booking.com", "commissionPct": 10})


def test_update_channel_round_trips_and_repoints_promotions():
    promo = pr.add_promotion({"channel": "Booking.com", "promotionName": "Mobile Rate",
                              "roomType": ROOM_TYPE, "discountPct": 10})
    pr.update_channel("Booking.com", {"channel": "Booking.com", "commissionPct": 22})
    assert any(c["commissionPct"] == 22 for c in pr.list_channels() if c["channel"] == "Booking.com")
    updated = [p for p in pr.list_promotions() if p["id"] == promo["id"]][0]
    assert updated["commissionPct"] == 22


def test_update_channel_returns_none_for_missing_channel():
    assert pr.update_channel("Nope", {"channel": "Nope", "commissionPct": 10}) is None


def test_delete_channel_round_trips():
    assert pr.delete_channel("Booking.com") is True
    assert "Booking.com" not in {c["channel"] for c in pr.list_channels()}


def test_delete_channel_returns_false_for_missing_channel():
    assert pr.delete_channel("Nope") is False


# --- current BAR rate resolution -----------------------------------------

def test_non_dynamic_room_type_uses_flat_bar5(data_dir):
    _seed_bar_rate(data_dir, ROOM_TYPE_2, 999.0, level="BAR5")
    _seed_bar_rate(data_dir, ROOM_TYPE_2, 1234.0, level="BAR3")
    promo = pr.add_promotion({"channel": "Booking.com", "promotionName": "x",
                              "roomType": ROOM_TYPE_2, "discountPct": 0})
    assert promo["barRate"] == 999.0


def test_deluxe_room_uses_todays_applied_level(data_dir):
    import datetime
    today = datetime.date.today().isoformat()
    _seed_bar_rate(data_dir, "Deluxe Room", 1000.0, level="BAR5")
    _seed_bar_rate(data_dir, "Deluxe Room", 1500.0, level="BAR3")
    _seed_last_applied(data_dir, {"deluxe": {today: "BAR3"}})
    promo = pr.add_promotion({"channel": "Booking.com", "promotionName": "x",
                              "roomType": "Deluxe Room", "discountPct": 0})
    assert promo["barRate"] == 1500.0


def test_deluxe_room_falls_back_to_bar5_without_an_applied_level(data_dir):
    _seed_bar_rate(data_dir, "Deluxe Room", 1000.0, level="BAR5")
    promo = pr.add_promotion({"channel": "Booking.com", "promotionName": "x",
                              "roomType": "Deluxe Room", "discountPct": 0})
    assert promo["barRate"] == 1000.0


# --- BAR level simulation override -----------------------------------------

def test_list_bar_levels_returns_found_levels_in_order(data_dir):
    _seed_bar_rate(data_dir, ROOM_TYPE, 1000.0, level="BAR5")
    _seed_bar_rate(data_dir, ROOM_TYPE, 2000.0, level="Publish")
    _seed_bar_rate(data_dir, ROOM_TYPE, 500.0, level="BAR1")
    assert pr.list_bar_levels() == ["Publish", "BAR1", "BAR5"]


def test_list_bar_levels_empty_without_bar_rates_db():
    assert pr.list_bar_levels() == []


def test_explicit_bar_level_overrides_dynamic_lookup_for_deluxe(data_dir):
    import datetime
    today = datetime.date.today().isoformat()
    _seed_bar_rate(data_dir, "Deluxe Room", 1000.0, level="BAR5")
    _seed_bar_rate(data_dir, "Deluxe Room", 1500.0, level="BAR3")
    _seed_last_applied(data_dir, {"deluxe": {today: "BAR3"}})
    promo = pr.add_promotion({"channel": "Booking.com", "promotionName": "x",
                              "roomType": "Deluxe Room", "discountPct": 0})
    assert promo["barRate"] == 1500.0  # live default: today's applied BAR3
    simulated = pr.list_promotions(bar_level="BAR5")[0]
    assert simulated["barRate"] == 1000.0  # simulation: force BAR5 instead


def test_explicit_bar_level_overrides_flat_bar5_default(data_dir):
    _seed_bar_rate(data_dir, ROOM_TYPE_2, 1000.0, level="BAR5")
    _seed_bar_rate(data_dir, ROOM_TYPE_2, 2000.0, level="Publish")
    pr.add_promotion({"channel": "Booking.com", "promotionName": "x",
                      "roomType": ROOM_TYPE_2, "discountPct": 0})
    simulated = pr.list_promotions(bar_level="Publish")[0]
    assert simulated["barRate"] == 2000.0


# --- promotions -----------------------------------------------------------

def test_list_promotions_empty_by_default():
    assert pr.list_promotions() == []


def test_add_promotion_round_trips():
    promo = pr.add_promotion({"channel": "Booking.com", "promotionName": "Mobile Rate",
                              "roomType": ROOM_TYPE, "discountPct": 10})
    assert promo["channel"] == "Booking.com"
    assert promo["roomType"] == ROOM_TYPE
    assert any(p["id"] == promo["id"] for p in pr.list_promotions())


def test_commission_is_derived_from_channel_not_stored_per_promotion():
    promo = pr.add_promotion({"channel": "Booking.com", "promotionName": "Mobile Rate",
                              "roomType": ROOM_TYPE, "discountPct": 10})
    assert promo["commissionPct"] == 18.0


def test_computed_fields_use_current_bar_rate(data_dir):
    _seed_bar_rate(data_dir, ROOM_TYPE, 1000.0)
    promo = pr.add_promotion({"channel": "Booking.com", "promotionName": "Flash Sale",
                              "roomType": ROOM_TYPE, "discountPct": 10})
    assert promo["barRate"] == 1000.0
    assert promo["finalRate"] == pytest.approx(900.0)
    assert promo["netToHotel"] == pytest.approx(738.0)  # 900 * (1 - 0.18)


def test_computed_fields_are_none_when_bar_rate_missing():
    promo = pr.add_promotion({"channel": "Booking.com", "promotionName": "Flash Sale",
                              "roomType": ROOM_TYPE, "discountPct": 10})
    assert promo["barRate"] is None
    assert promo["finalRate"] is None
    assert promo["netToHotel"] is None


# --- stacked / accumulative additional discount ---------------------------

def test_effective_discount_defaults_to_base_discount_without_an_additional():
    promo = pr.add_promotion({"channel": "Booking.com", "promotionName": "x",
                              "roomType": ROOM_TYPE, "discountPct": 32})
    assert promo["effectiveDiscountPct"] == 32
    assert promo["additionalDiscountPct"] is None
    assert promo["combineMode"] == "accumulative"


def test_effective_discount_compounds_by_default(data_dir):
    _seed_bar_rate(data_dir, ROOM_TYPE, 1000.0)
    promo = pr.add_promotion({"channel": "Booking.com", "promotionName": "x", "roomType": ROOM_TYPE,
                              "discountPct": 32, "additionalDiscountPct": 10})
    # 1 - (0.68 * 0.9) = 0.388
    assert promo["effectiveDiscountPct"] == pytest.approx(38.8)
    assert promo["finalRate"] == pytest.approx(1000 * (1 - 0.388))


def test_effective_discount_stacks_when_requested(data_dir):
    _seed_bar_rate(data_dir, ROOM_TYPE, 1000.0)
    promo = pr.add_promotion({"channel": "Booking.com", "promotionName": "x", "roomType": ROOM_TYPE,
                              "discountPct": 32, "additionalDiscountPct": 10, "combineMode": "stack"})
    assert promo["effectiveDiscountPct"] == pytest.approx(42.0)
    assert promo["finalRate"] == pytest.approx(1000 * (1 - 0.42))


def test_add_promotion_rejects_bad_combine_mode():
    with pytest.raises(pr.ValidationError):
        pr.add_promotion({"channel": "Booking.com", "promotionName": "x", "roomType": ROOM_TYPE,
                          "discountPct": 10, "additionalDiscountPct": 5, "combineMode": "nonsense"})


def test_add_promotion_rejects_out_of_range_additional_discount():
    with pytest.raises(pr.ValidationError):
        pr.add_promotion({"channel": "Booking.com", "promotionName": "x", "roomType": ROOM_TYPE,
                          "discountPct": 10, "additionalDiscountPct": 150})


def test_add_promotion_rejects_missing_channel():
    with pytest.raises(pr.ValidationError):
        pr.add_promotion({"channel": "", "promotionName": "x", "roomType": ROOM_TYPE,
                          "discountPct": 10})


def test_add_promotion_rejects_unknown_channel():
    with pytest.raises(pr.ValidationError):
        pr.add_promotion({"channel": "Not A Channel", "promotionName": "x", "roomType": ROOM_TYPE,
                          "discountPct": 10})


def test_add_promotion_rejects_unknown_room_type():
    with pytest.raises(pr.ValidationError):
        pr.add_promotion({"channel": "Booking.com", "promotionName": "x", "roomType": "Not A Room",
                          "discountPct": 10})


def test_add_promotion_rejects_missing_room_type():
    with pytest.raises(pr.ValidationError):
        pr.add_promotion({"channel": "Booking.com", "promotionName": "x", "roomType": None,
                          "discountPct": 10})


def test_add_promotion_rejects_out_of_range_discount():
    with pytest.raises(pr.ValidationError):
        pr.add_promotion({"channel": "Booking.com", "promotionName": "x", "roomType": ROOM_TYPE,
                          "discountPct": 150})


def test_update_promotion_round_trips():
    promo = pr.add_promotion({"channel": "Booking.com", "promotionName": "Mobile Rate",
                              "roomType": ROOM_TYPE, "discountPct": 10})
    updated = pr.update_promotion(promo["id"], {"channel": "Expedia", "promotionName": "Mobile Rate",
                                                "roomType": ROOM_TYPE_2, "discountPct": 20})
    assert updated["channel"] == "Expedia"
    assert updated["discountPct"] == 20
    assert updated["roomType"] == ROOM_TYPE_2


def test_update_promotion_returns_none_for_missing_id():
    assert pr.update_promotion(999999, {"channel": "Booking.com", "promotionName": "x",
                                        "roomType": ROOM_TYPE, "discountPct": 10}) is None


def test_delete_promotion_returns_false_for_missing_id():
    assert pr.delete_promotion(999999) is False


def test_delete_promotion_round_trips():
    promo = pr.add_promotion({"channel": "Booking.com", "promotionName": "Mobile Rate",
                              "roomType": ROOM_TYPE, "discountPct": 10})
    assert pr.delete_promotion(promo["id"]) is True
    assert pr.list_promotions() == []


def test_delete_promotions_removes_every_listed_id():
    first = pr.add_promotion({"channel": "Booking.com", "promotionName": "A",
                              "roomType": ROOM_TYPE, "discountPct": 10})
    second = pr.add_promotion({"channel": "Booking.com", "promotionName": "B",
                               "roomType": ROOM_TYPE_2, "discountPct": 10})
    kept = pr.add_promotion({"channel": "Expedia", "promotionName": "C",
                             "roomType": ROOM_TYPE, "discountPct": 10})
    deleted = pr.delete_promotions([first["id"], second["id"]])
    assert deleted == 2
    remaining = {p["id"] for p in pr.list_promotions()}
    assert remaining == {kept["id"]}


def test_delete_promotions_ignores_unknown_ids():
    promo = pr.add_promotion({"channel": "Booking.com", "promotionName": "A",
                              "roomType": ROOM_TYPE, "discountPct": 10})
    deleted = pr.delete_promotions([promo["id"], 999999])
    assert deleted == 1
    assert pr.list_promotions() == []


def test_delete_promotions_with_empty_list_deletes_nothing():
    pr.add_promotion({"channel": "Booking.com", "promotionName": "A",
                      "roomType": ROOM_TYPE, "discountPct": 10})
    assert pr.delete_promotions([]) == 0
    assert len(pr.list_promotions()) == 1


# --- stay / book period ----------------------------------------------------

def test_stay_and_book_period_default_to_none():
    promo = pr.add_promotion({"channel": "Booking.com", "promotionName": "x",
                              "roomType": ROOM_TYPE, "discountPct": 10})
    assert promo["stayStartDate"] is None
    assert promo["stayEndDate"] is None
    assert promo["bookStartDate"] is None
    assert promo["bookEndDate"] is None


def test_stay_and_book_period_round_trip():
    promo = pr.add_promotion({
        "channel": "Booking.com", "promotionName": "x", "roomType": ROOM_TYPE, "discountPct": 10,
        "stayStartDate": "2027-01-01", "stayEndDate": "2027-01-31",
        "bookStartDate": "2026-12-01", "bookEndDate": "2026-12-15",
    })
    assert promo["stayStartDate"] == "2027-01-01"
    assert promo["stayEndDate"] == "2027-01-31"
    assert promo["bookStartDate"] == "2026-12-01"
    assert promo["bookEndDate"] == "2026-12-15"
    reloaded = [p for p in pr.list_promotions() if p["id"] == promo["id"]][0]
    assert reloaded["stayEndDate"] == "2027-01-31"


def test_add_promotion_rejects_stay_period_with_only_start():
    with pytest.raises(pr.ValidationError):
        pr.add_promotion({"channel": "Booking.com", "promotionName": "x", "roomType": ROOM_TYPE,
                          "discountPct": 10, "stayStartDate": "2027-01-01"})


def test_add_promotion_rejects_stay_period_end_before_start():
    with pytest.raises(pr.ValidationError):
        pr.add_promotion({"channel": "Booking.com", "promotionName": "x", "roomType": ROOM_TYPE,
                          "discountPct": 10, "stayStartDate": "2027-01-31", "stayEndDate": "2027-01-01"})


def test_add_promotion_rejects_malformed_book_period_date():
    with pytest.raises(pr.ValidationError):
        pr.add_promotion({"channel": "Booking.com", "promotionName": "x", "roomType": ROOM_TYPE,
                          "discountPct": 10, "bookStartDate": "01/01/2027", "bookEndDate": "2027-01-31"})


def test_update_promotion_can_clear_a_previously_set_period():
    promo = pr.add_promotion({
        "channel": "Booking.com", "promotionName": "x", "roomType": ROOM_TYPE, "discountPct": 10,
        "stayStartDate": "2027-01-01", "stayEndDate": "2027-01-31",
    })
    updated = pr.update_promotion(promo["id"], {
        "channel": "Booking.com", "promotionName": "x", "roomType": ROOM_TYPE, "discountPct": 10,
    })
    assert updated["stayStartDate"] is None
    assert updated["stayEndDate"] is None


# --- note -------------------------------------------------------------------

def test_note_defaults_to_none():
    promo = pr.add_promotion({"channel": "Booking.com", "promotionName": "x",
                              "roomType": ROOM_TYPE, "discountPct": 10})
    assert promo["note"] is None


def test_note_round_trips():
    promo = pr.add_promotion({"channel": "Booking.com", "promotionName": "x", "roomType": ROOM_TYPE,
                              "discountPct": 10, "note": "Needs manager approval"})
    assert promo["note"] == "Needs manager approval"
    reloaded = [p for p in pr.list_promotions() if p["id"] == promo["id"]][0]
    assert reloaded["note"] == "Needs manager approval"


def test_blank_note_normalizes_to_none():
    promo = pr.add_promotion({"channel": "Booking.com", "promotionName": "x", "roomType": ROOM_TYPE,
                              "discountPct": 10, "note": "   "})
    assert promo["note"] is None


def test_note_rejects_too_long_text():
    with pytest.raises(pr.ValidationError):
        pr.add_promotion({"channel": "Booking.com", "promotionName": "x", "roomType": ROOM_TYPE,
                          "discountPct": 10, "note": "x" * (pr.MAX_TEXT_LENGTH + 1)})


def test_update_promotion_can_clear_a_previously_set_note():
    promo = pr.add_promotion({"channel": "Booking.com", "promotionName": "x", "roomType": ROOM_TYPE,
                              "discountPct": 10, "note": "Some note"})
    updated = pr.update_promotion(promo["id"], {
        "channel": "Booking.com", "promotionName": "x", "roomType": ROOM_TYPE, "discountPct": 10,
    })
    assert updated["note"] is None
