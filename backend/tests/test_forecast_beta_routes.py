"""Forecast-beta HTTP surface: permission gating, the kill switch, and that
each route calls through to app.forecast_beta.service correctly."""
import time
from datetime import date, timedelta

import pytest

from app import create_app
from app.accounts import permissions
from app.accounts import users as accounts_users
from app.forecast_beta import db as beta_db
from app.pipeline import fast_pipeline_log_store as log_store
from app.revenue import booking_events as be
from app.revenue import season_calendar as sc

TODAY = date(2026, 11, 1)


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    path = lambda name: str(tmp_path / name)
    monkeypatch.setattr(be, "get_data_path", path)
    monkeypatch.setattr(sc, "get_data_path", path)
    monkeypatch.setattr(beta_db, "get_data_path", path)
    monkeypatch.setattr(log_store, "get_data_path", path)
    log_store.init_db()  # module-level init_db() already ran against the real path at import time
    monkeypatch.setattr(be, "_today", lambda: TODAY)
    monkeypatch.setattr(be, "_company_backfill_attempted", False)
    monkeypatch.setattr(accounts_users, "get_data_path", path)
    monkeypatch.setenv("APP_SESSION_SECRET", "b" * 48)
    monkeypatch.delenv("ALLOW_INSECURE_LOCAL_DEV", raising=False)
    from app.routes import forecast_beta_routes
    monkeypatch.setattr(forecast_beta_routes.service, "get_data_path", path)
    with forecast_beta_routes.service._job_lock:
        forecast_beta_routes.service._job_status.update(
            running=False, kind=None, startedAt=None, finishedAt=None, results=None, error=None)
    return tmp_path


def _client(perms):
    accounts_users.create_user({"username": "test-operator", "password": "correct-password-1", "permissions": perms})
    app = create_app()
    app.testing = True
    c = app.test_client()
    csrf = c.post("/api/auth/login", json={"username": "test-operator", "password": "correct-password-1"}).get_json()["csrf_token"]
    c.environ_base["HTTP_X_CSRF_TOKEN"] = csrf
    return c


def test_forecast_requires_the_view_forecast_beta_permission():
    c = _client([])
    resp = c.get("/api/forecast-beta/forecast")
    assert resp.status_code == 403


def test_forecast_succeeds_with_permission_and_defaults_the_date_range():
    c = _client(["view_forecast_beta"])
    resp = c.get("/api/forecast-beta/forecast")
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["status"] == "success"
    assert body["start"] == TODAY.isoformat()
    from app.routes import forecast_beta_routes
    assert body["end"] == (TODAY + timedelta(days=forecast_beta_routes.DEFAULT_FORECAST_DAYS)).isoformat()
    # no model trained yet - every row reports unavailable rather than erroring
    assert all(not row["modelAvailable"] for row in body["forecast"])


def test_forecast_rejects_an_unknown_room_type():
    c = _client(["view_forecast_beta"])
    resp = c.get("/api/forecast-beta/forecast?roomType=Nonsense")
    assert resp.status_code == 400


def test_model_health_route_reports_empty_state_before_any_training():
    c = _client(["view_forecast_beta"])
    resp = c.get("/api/forecast-beta/model-health")
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["models"] == []
    assert body["backtests"] == []
    assert body["parser"]["runsParsed"] == 0


def test_parse_bar_history_route_runs_with_no_pipeline_runs_yet():
    c = _client(["view_forecast_beta"])
    resp = c.post("/api/forecast-beta/parse-bar-history")
    assert resp.status_code == 200
    assert resp.get_json()["results"] == []


def _wait_for_job(client, timeout=5):
    deadline = time.time() + timeout
    job = None
    while time.time() < deadline:
        job = client.get("/api/forecast-beta/job-status").get_json()["job"]
        if not job["running"]:
            return job
        time.sleep(0.01)
    raise AssertionError("background job did not finish in time")


def test_train_route_starts_a_background_job_reflected_in_model_health():
    c = _client(["view_forecast_beta"])
    rows = []
    rid = 1
    for offset in range(60):
        stay = (TODAY - timedelta(days=60) + timedelta(days=offset)).isoformat()
        booked = (date.fromisoformat(stay) - timedelta(days=5)).isoformat()
        for _ in range(6):
            rows.append({
                "ReservationId": rid, "FolioId": rid * 10, "IsMasterFolio": True,
                "ReservationDate": f"{booked}T00:00:00", "ArrivalDate": f"{stay}T00:00:00",
                "DepartureDate": f"{(date.fromisoformat(stay) + timedelta(days=1)).isoformat()}T00:00:00",
                "Nights": 1, "ReservationStatus": "D", "TypeId": "DLT", "RateType": "BAR", "MarketId": 8,
                "MarketDescription": "Online", "RoomRate": 1_000_000.0, "Currency": "IDR", "TimeZone": 8,
                "UpdatedDate": f"{booked}T03:00:00.0000000+00:00",
            })
            rid += 1
    be.upsert(rows)

    resp = c.post("/api/forecast-beta/train", json={
        "roomType": "Deluxe Room", "startDate": (TODAY - timedelta(days=60)).isoformat(),
    })
    assert resp.status_code == 200
    assert resp.get_json()["started"] is True

    job = _wait_for_job(c)
    assert job["kind"] == "train"
    assert job["error"] is None
    assert any(r["leadBucket"] == 0 for r in job["results"])

    health = c.get("/api/forecast-beta/model-health?roomType=Deluxe Room").get_json()
    assert any(m["leadBucket"] == 0 for m in health["models"])


def test_train_route_refuses_a_second_job_while_one_is_running():
    from app.forecast_beta import service as beta_service
    c = _client(["view_forecast_beta"])
    with beta_service._job_lock:
        beta_service._job_status.update(running=True, kind="train")
    try:
        resp = c.post("/api/forecast-beta/train", json={})
        assert resp.status_code == 409
    finally:
        with beta_service._job_lock:
            beta_service._job_status.update(running=False)


def test_registered_permission_key_exists_in_the_catalog():
    assert "view_forecast_beta" in permissions.PERMISSION_KEYS


# ------------------------------------------------------------- Phase 2: comp rates

def test_comp_rates_route_requires_the_permission():
    assert _client([]).get("/api/forecast-beta/comp-rates").status_code == 403


def test_comp_rates_route_defaults_to_empty():
    resp = _client(["view_forecast_beta"]).get("/api/forecast-beta/comp-rates")
    assert resp.status_code == 200
    assert resp.get_json()["rates"] == []


def test_comp_rates_ingest_route_reports_409_when_imap_not_configured(monkeypatch):
    for var in ("IMAP_HOST", "IMAP_USERNAME", "IMAP_PASSWORD", "SMTP_USERNAME", "SMTP_PASSWORD"):
        monkeypatch.delenv(var, raising=False)
    resp = _client(["view_forecast_beta"]).post("/api/forecast-beta/comp-rates/ingest")
    assert resp.status_code == 409


def test_rate_card_round_trips_through_the_api():
    c = _client(["view_forecast_beta"])
    assert c.get("/api/forecast-beta/rate-card").get_json()["rateCard"] == []

    resp = c.put("/api/forecast-beta/rate-card",
                json={"roomType": "Deluxe Room", "barLevel": "BAR3", "rate": 2_200_000})
    assert resp.status_code == 200
    card = resp.get_json()["rateCard"]
    assert len(card) == 1
    assert card[0]["room_type"] == "Deluxe Room" and card[0]["bar_level"] == "BAR3" and card[0]["rate"] == 2_200_000


def test_rate_card_update_rejects_an_unknown_bar_level():
    resp = _client(["view_forecast_beta"]).put(
        "/api/forecast-beta/rate-card", json={"roomType": "Deluxe Room", "barLevel": "BAR99", "rate": 1})
    assert resp.status_code == 400


def test_rate_card_update_rejects_a_non_positive_rate():
    resp = _client(["view_forecast_beta"]).put(
        "/api/forecast-beta/rate-card", json={"roomType": "Deluxe Room", "barLevel": "BAR3", "rate": 0})
    assert resp.status_code == 400


# -------------------------------------------------------- Phase 3: price sensitivity

def test_price_sensitivity_route_reports_data_sufficiency_before_any_history():
    resp = _client(["view_forecast_beta"]).get("/api/forecast-beta/price-sensitivity")
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["results"] == []
    assert all(s["sufficient"] is False for s in body["dataSufficiency"])


def test_price_sensitivity_run_route_reports_insufficient_data():
    resp = _client(["view_forecast_beta"]).post(
        "/api/forecast-beta/price-sensitivity/run", json={"roomType": "Deluxe Room"})
    assert resp.status_code == 200
    results = resp.get_json()["results"]
    assert len(results) == 1
    assert results[0]["sufficientData"] is False


def test_recommended_bar_route_requires_stay_date_and_room_type():
    c = _client(["view_forecast_beta"])
    assert c.get("/api/forecast-beta/price-sensitivity/recommended-bar?roomType=Deluxe Room").status_code == 400
    resp = c.get("/api/forecast-beta/price-sensitivity/recommended-bar?roomType=Deluxe Room&stayDate=2026-12-01")
    assert resp.status_code == 200
    assert resp.get_json()["available"] is False
