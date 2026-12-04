"""Phase 3: price sensitivity. Builds a synthetic world where a fixed
number of *extra* rooms are booked late (after the control lead) in direct
proportion to the BAR rank actually charged, uncorrelated with any other
feature the Phase 1 model sees - so the residual after that model's
price-neutral forecast should cleanly recover the BAR-rank effect."""
from datetime import date, timedelta

import pytest

from app.forecast_beta import comp_rates
from app.forecast_beta import dataset as beta_dataset
from app.forecast_beta import db as beta_db
from app.forecast_beta import model as beta_model
from app.forecast_beta import price_sensitivity as ps
from app.revenue import booking_events as be
from app.revenue import season_calendar as sc

TODAY = date(2026, 11, 1)
ROOM = "Deluxe Room"
CONTROL_LEAD = 30


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    path = lambda name: str(tmp_path / name)
    monkeypatch.setattr(be, "get_data_path", path)
    monkeypatch.setattr(sc, "get_data_path", path)
    monkeypatch.setattr(beta_db, "get_data_path", path)
    monkeypatch.setattr(be, "_today", lambda: TODAY)
    monkeypatch.setattr(be, "_company_backfill_attempted", False)
    for var in ("IMAP_HOST", "IMAP_USERNAME", "IMAP_PASSWORD"):
        monkeypatch.delenv(var, raising=False)
    return tmp_path


def _insert_bar_history_row(stay_date, final_bar, run_id):
    with beta_db.db() as conn:
        conn.execute("""
            INSERT INTO bar_history (run_id, run_started_at, stay_date, room_type, final_bar, pushed)
            VALUES (?, ?, ?, ?, ?, 1)
        """, (run_id, f"{stay_date}T00:00:00", stay_date, ROOM, final_bar))


def _insert_comp_row(stay_date, rate=1_900_000):
    comp_rates.upsert_rates([{
        "shop_date": stay_date, "stay_date": stay_date, "hotel": "Hotel A",
        "rate": rate, "currency": "IDR", "meal_basis": "BB", "los": 1, "channel": "Booking.com",
    }])


def _booking(rid, booked, arrival):
    departure = (date.fromisoformat(arrival) + timedelta(days=1)).isoformat()
    return {
        "ReservationId": rid, "FolioId": rid * 10, "IsMasterFolio": True,
        "ReservationDate": f"{booked}T00:00:00", "ArrivalDate": f"{arrival}T00:00:00",
        "DepartureDate": f"{departure}T00:00:00", "Nights": 1, "ReservationStatus": "D",
        "TypeId": "DLT", "RateType": "BAR", "MarketId": 8, "MarketDescription": "Online",
        "RoomRate": 1_000_000.0, "Currency": "IDR", "TimeZone": 8,
        "UpdatedDate": f"{booked}T03:00:00.0000000+00:00",
    }


def _seed_world(n_days, true_k=2, run_id_base=1):
    """n_days of history ending the day before TODAY. Each date gets a
    fixed dow-driven baseline booked 60 days out (on the books well before
    the control lead) plus true_k rooms per BAR rank booked only 10 days
    out (after the control lead, so they land in "final" but not in OTB at
    control_lead) - the bar_rank effect this test expects to recover."""
    start = TODAY - timedelta(days=n_days)
    rows = []
    rid = 1
    for offset in range(n_days):
        stay = start + timedelta(days=offset)
        stay_iso = stay.isoformat()
        rank = 1 + (offset % 6)
        final_bar = {1: "BAR2", 2: "BAR3", 3: "BAR4", 4: "BAR5", 5: "BAR6", 6: "BAR7"}[rank]
        dow_base = 10 + (offset % 4) * 2
        for _ in range(dow_base):
            rows.append(_booking(rid, (stay - timedelta(days=60)).isoformat(), stay_iso))
            rid += 1
        for _ in range(true_k * rank):
            rows.append(_booking(rid, (stay - timedelta(days=10)).isoformat(), stay_iso))
            rid += 1
        _insert_bar_history_row(stay_iso, final_bar, run_id_base + offset)
        _insert_comp_row(stay_iso)
    be.upsert(rows)
    return start


def test_data_sufficiency_requires_the_minimum_number_of_days():
    assert ps.data_sufficiency(ROOM) == {
        "barHistoryDays": 0, "compRatesDays": 0, "daysCovered": 0, "sufficient": False,
    }
    for i in range(ps.MIN_SEASON_DAYS):
        day = (TODAY - timedelta(days=i + 1)).isoformat()
        _insert_bar_history_row(day, "BAR4", i)
        _insert_comp_row(day)
    assert ps.data_sufficiency(ROOM)["sufficient"] is True


def test_run_sensitivity_reports_insufficient_without_enough_days():
    result = ps.run_sensitivity(ROOM)
    assert result["sufficientData"] is False
    assert result["daysCovered"] == 0
    assert result["roomsPerBarRank"] is None


def test_run_sensitivity_reports_insufficient_when_gate_passes_but_no_rows_resolve():
    # Enough days covered, but no Phase 1 model trained for any of them -
    # build_price_rows can't produce a usable row for a single one.
    for i in range(ps.MIN_SEASON_DAYS):
        day = (TODAY - timedelta(days=i + 1)).isoformat()
        _insert_bar_history_row(day, "BAR4", i)
        _insert_comp_row(day)
    result = ps.run_sensitivity(ROOM, control_lead=CONTROL_LEAD)
    assert result["daysCovered"] == ps.MIN_SEASON_DAYS
    assert result["sufficientData"] is False
    assert result["rows"] == 0


def test_build_price_rows_excludes_unresolved_future_dates():
    _seed_world(n_days=ps.MIN_SEASON_DAYS + 5)
    # a future bar_history entry must never be used to "learn" from an outcome that hasn't happened
    _insert_bar_history_row((TODAY + timedelta(days=5)).isoformat(), "BAR2", 99999)
    rows = ps.build_price_rows(ROOM, control_lead=CONTROL_LEAD)
    assert all(r["stayDate"] < TODAY.isoformat() for r in rows)


def test_run_sensitivity_recovers_the_bar_rank_effect_on_residual_demand():
    start = _seed_world(n_days=ps.MIN_SEASON_DAYS + 20, true_k=2)
    training_rows = beta_dataset.build_training_rows(
        ROOM, start_date=start.isoformat(), lead_buckets=(CONTROL_LEAD,))
    trained = beta_model.train_lead_bucket(ROOM, CONTROL_LEAD, training_rows)
    assert trained is not None

    result = ps.run_sensitivity(ROOM, control_lead=CONTROL_LEAD, start_date=start.isoformat())
    assert result["sufficientData"] is True
    assert result["rows"] >= ps.MIN_ROWS
    # true_k was 2 rooms of extra demand per +1 BAR rank - ridge regularization
    # and finite-sample noise mean this won't be exact, but the sign and rough
    # magnitude should survive.
    assert 1.0 < result["roomsPerBarRank"] < 3.5

    stored = ps.latest_results(ROOM)
    assert len(stored) == 1
    assert stored[0]["rooms_per_bar_rank"] == pytest.approx(result["roomsPerBarRank"])


def test_recommended_bar_without_a_stored_sensitivity_result():
    result = ps.recommended_bar((TODAY + timedelta(days=10)).isoformat(), ROOM)
    assert result == {"available": False,
                      "reason": f"Not enough bar_history/comp_rates history yet (0 of {ps.MIN_SEASON_DAYS} days needed)."}


def test_recommended_bar_without_a_rate_card():
    ps._store_result({"roomType": ROOM, "rows": 100, "daysCovered": 300, "sufficientData": True,
                      "intercept": 5.0, "roomsPerBarRank": 3.0, "roomsPer10PctGap": 0.0})
    result = ps.recommended_bar((TODAY + timedelta(days=10)).isoformat(), ROOM)
    assert result == {"available": False, "reason": "No rate card entries for this room type yet."}


def test_recommended_bar_picks_the_higher_revenue_candidate():
    ps._store_result({"roomType": ROOM, "rows": 100, "daysCovered": 300, "sufficientData": True,
                      "intercept": 5.0, "roomsPerBarRank": 3.0, "roomsPer10PctGap": 0.0})
    comp_rates.set_rate_card_entry(ROOM, "BAR3", 2_000_000)  # rank 2, cheap, more rooms expected
    comp_rates.set_rate_card_entry(ROOM, "BAR5", 5_000_000)  # rank 4, far higher revenue per room

    target = TODAY + timedelta(days=14)
    # Minimal real training data so predict_final_rooms resolves to a number -
    # its exact value doesn't matter: it's additively common to every
    # candidate, so it can't change which one wins.
    rows = []
    rid = 1
    for i in range(30):
        stay = (TODAY - timedelta(days=i + 1))
        for _ in range(20):
            rows.append(_booking(rid, (stay - timedelta(days=20)).isoformat(), stay.isoformat()))
            rid += 1
    be.upsert(rows)
    training_rows = beta_dataset.build_training_rows(
        ROOM, start_date=(TODAY - timedelta(days=30)).isoformat(), lead_buckets=(14,))
    beta_model.train_lead_bucket(ROOM, 14, training_rows)

    result = ps.recommended_bar(target.isoformat(), ROOM)
    assert result["available"] is True
    assert result["recommendedBar"] == "BAR5"


def test_recommended_bar_respects_the_season_bar2_floor():
    # Normal season (TODAY + 14 days isn't in any seeded High/Peak range) -
    # BAR2 (rank 1) must never be offered, even if it would win on paper.
    ps._store_result({"roomType": ROOM, "rows": 100, "daysCovered": 300, "sufficientData": True,
                      "intercept": 5.0, "roomsPerBarRank": 3.0, "roomsPer10PctGap": 0.0})
    comp_rates.set_rate_card_entry(ROOM, "BAR2", 50_000_000)  # would dominate on revenue if allowed
    comp_rates.set_rate_card_entry(ROOM, "BAR3", 2_000_000)

    rows = []
    rid = 1
    for i in range(30):
        stay = TODAY - timedelta(days=i + 1)
        for _ in range(20):
            rows.append(_booking(rid, (stay - timedelta(days=20)).isoformat(), stay.isoformat()))
            rid += 1
    be.upsert(rows)
    training_rows = beta_dataset.build_training_rows(
        ROOM, start_date=(TODAY - timedelta(days=30)).isoformat(), lead_buckets=(14,))
    beta_model.train_lead_bucket(ROOM, 14, training_rows)

    result = ps.recommended_bar((TODAY + timedelta(days=14)).isoformat(), ROOM)
    assert result["available"] is True
    assert result["recommendedBar"] == "BAR3"
