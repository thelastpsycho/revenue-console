"""Phase 1/1b orchestration: training + backtesting end to end on a small
synthetic booking cache, the shadow BAR comparison against a synthetic live
inventory_allocation.db snapshot, and the alerts heuristic."""
import sqlite3
import time
from datetime import date, timedelta

import pytest

from app.forecast_beta import db as beta_db
from app.forecast_beta import model as beta_model
from app.forecast_beta import service
from app.revenue import booking_events as be
from app.revenue import season_calendar as sc

TODAY = date(2026, 11, 1)


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(be, "get_data_path", lambda name: str(tmp_path / name))
    monkeypatch.setattr(sc, "get_data_path", lambda name: str(tmp_path / name))
    monkeypatch.setattr(beta_db, "get_data_path", lambda name: str(tmp_path / name))
    monkeypatch.setattr(service, "get_data_path", lambda name: str(tmp_path / name))
    monkeypatch.setattr(be, "_today", lambda: TODAY)
    monkeypatch.setattr(be, "_company_backfill_attempted", False)
    with service._job_lock:
        service._job_status.update(running=False, kind=None, startedAt=None, finishedAt=None,
                                   results=None, error=None)
    return tmp_path


def api_row(rid, booked, arrival, departure, type_id="DLT", rate=1_000_000.0):
    return {
        "ReservationId": rid, "FolioId": rid * 10, "IsMasterFolio": True,
        "ReservationDate": f"{booked}T00:00:00", "ArrivalDate": f"{arrival}T00:00:00",
        "DepartureDate": f"{departure}T00:00:00",
        "Nights": (date.fromisoformat(departure) - date.fromisoformat(arrival)).days,
        "ReservationStatus": "D", "TypeId": type_id, "RateType": "BAR", "MarketId": 8,
        "MarketDescription": "Online", "RoomRate": rate, "Currency": "IDR", "TimeZone": 8,
        "UpdatedDate": f"{booked}T03:00:00.0000000+00:00",
    }


def _seed_bookings(n_days=120, rooms_per_day=8):
    """Each stay date gets a handful of bookings made a fixed number of days
    ahead, enough history for every lead bucket <= 14 to have rows."""
    start = TODAY - timedelta(days=n_days)
    rows = []
    rid = 1
    for offset in range(n_days):
        stay = start + timedelta(days=offset)
        for _ in range(rooms_per_day):
            booked = stay - timedelta(days=10)
            rows.append(api_row(rid, booked.isoformat(), stay.isoformat(), (stay + timedelta(days=1)).isoformat()))
            rid += 1
    be.upsert(rows)


def test_train_models_persists_a_model_per_lead_bucket_with_enough_data():
    _seed_bookings()
    results = service.train_models(room_type="Deluxe Room", lead_buckets=(0, 7),
                                   start_date=(TODAY - timedelta(days=120)).isoformat())
    by_lead = {r["leadBucket"]: r for r in results}
    assert by_lead[0]["trainingRows"] > 0
    assert by_lead[0].get("skipped") is not True
    assert beta_model.load_model("Deluxe Room", 0) is not None
    assert beta_model.load_model("Deluxe Room", 7) is not None


def test_train_models_skips_a_bucket_without_enough_rows():
    _seed_bookings()
    # A single-day window gives at most one row per lead bucket - nowhere
    # near MIN_TRAINING_ROWS, so training is skipped rather than overfitting
    # a near-useless model.
    results = service.train_models(room_type="Deluxe Room", lead_buckets=(0,),
                                   start_date=TODAY.isoformat(), end_date=TODAY.isoformat())
    assert results[0].get("skipped") is True
    assert beta_model.load_model("Deluxe Room", 0) is None


def test_run_backtest_stores_results_when_history_spans_multiple_months():
    _seed_bookings(n_days=90)
    service.run_backtest(room_type="Deluxe Room", lead_buckets=(0,), start_date=(TODAY - timedelta(days=90)).isoformat())
    from app.forecast_beta import backtest as bt
    results = bt.latest_results("Deluxe Room")
    assert results  # at least one (room, lead) pair got a stored result


def _write_live_snapshot(tmp_path, stay_date, season="High", occupancy=82,
                         deluxe_remaining=40, deluxe_bar="BAR3"):
    conn = sqlite3.connect(tmp_path / "inventory_allocation.db")
    conn.execute("""CREATE TABLE daily_inventory_allocation (
        Date TEXT, Season TEXT, Occupancy REAL,
        "Deluxe Remaining Inventory" INTEGER, "Deluxe BAR Rate" TEXT,
        "Premiere Remaining Inventory" INTEGER, "Premiere BAR Rate" TEXT)""")
    conn.execute("INSERT INTO daily_inventory_allocation VALUES (?, ?, ?, ?, ?, ?, ?)",
                 (stay_date, season, occupancy, deluxe_remaining, deluxe_bar, 100, "BAR3"))
    conn.commit()
    conn.close()


def test_forecast_for_dates_skips_dates_without_a_trained_model():
    forecasts = service.forecast_for_dates(TODAY.isoformat(), TODAY.isoformat(), room_type="Deluxe Room")
    assert len(forecasts) == 1
    assert forecasts[0]["modelAvailable"] is False
    assert forecasts[0]["predictedFinalRooms"] is None


def test_shadow_bar_for_range_combines_live_snapshot_with_forecast(tmp_path):
    _seed_bookings()
    service.train_models(room_type="Deluxe Room", lead_buckets=(0,),
                         start_date=(TODAY - timedelta(days=120)).isoformat())
    stay_date = TODAY.isoformat()
    _write_live_snapshot(tmp_path, stay_date)

    comparisons = service.shadow_bar_for_range(stay_date, stay_date, room_type="Deluxe Room", lead_buckets=(0,))
    assert len(comparisons) == 1
    row = comparisons[0]
    assert row["stayDate"] == stay_date
    assert row["liveBar"] in ("BAR2", "BAR3", "BAR4", "BAR5", "BAR6", "BAR7")
    assert row["liveBarRecorded"] == "BAR3"


def test_shadow_bar_for_range_skips_dates_with_no_live_snapshot():
    comparisons = service.shadow_bar_for_range(TODAY.isoformat(), TODAY.isoformat(), room_type="Deluxe Room")
    assert comparisons == []  # no model trained AND no snapshot - both guards apply


def test_get_model_health_reports_models_backtests_and_parser_state():
    _seed_bookings()
    service.train_models(room_type="Deluxe Room", lead_buckets=(0,),
                         start_date=(TODAY - timedelta(days=120)).isoformat())
    health = service.get_model_health("Deluxe Room")
    assert len(health["models"]) == 1
    assert health["parser"]["runsParsed"] == 0


def _wait_for_job(timeout=5):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = service.job_status()
        if not job["running"]:
            return job
        time.sleep(0.01)
    raise AssertionError("background job did not finish in time")


def test_start_train_runs_in_the_background_and_reports_results():
    _seed_bookings()
    assert service.job_status()["running"] is False
    started = service.start_train(room_type="Deluxe Room", lead_buckets=(0,),
                                  start_date=(TODAY - timedelta(days=120)).isoformat())
    assert started is True

    job = _wait_for_job()
    assert job["kind"] == "train"
    assert job["error"] is None
    assert job["results"][0]["leadBucket"] == 0
    assert beta_model.load_model("Deluxe Room", 0) is not None


def test_start_train_refuses_a_second_job_while_one_is_running():
    with service._job_lock:
        service._job_status.update(running=True, kind="backtest")
    assert service.start_train() is False
    assert service.start_backtest() is False


def test_job_runner_captures_an_unexpected_exception_without_crashing():
    def _boom(*_args):
        raise RuntimeError("synthetic failure")
    started = service._start_job("train", _boom)
    assert started is True
    job = _wait_for_job()
    assert job["error"] == "RuntimeError: synthetic failure"
    assert job["results"] is None
