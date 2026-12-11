"""Occupancy is always the PMS's ReportForecastOccupancy, whatever date range
is asked for - see rms_forecast.hotel_occupancy and booking_events.pace_table."""
from datetime import date, timedelta

import pytest

from app.revenue import booking_events as be, report_cache, rms_budget, rms_forecast as fc
from test_rms import api_row, client  # noqa: F401  (client is a fixture)

TODAY = date(2026, 12, 11)


def _days(start, n):
    return [(start + timedelta(days=i)).isoformat() for i in range(n)]


def _state(refreshing=False, loaded=True):
    return {"loaded": loaded, "refreshing": refreshing, "stale": refreshing,
            "fetchedAt": None, "error": None}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for module in (be, rms_budget, fc):
        monkeypatch.setattr(module, "get_data_path", lambda name: str(tmp_path / name))
    monkeypatch.setattr(be, "_today", lambda: TODAY)
    monkeypatch.setattr(be, "_inventory_occupancy", lambda: {})
    report_cache._cache.clear()
    with be._db() as conn:
        be._set_meta(conn, "backfillFrom", "2023-01-01")
        be._set_meta(conn, "lastSuccessfulSync", be._now())


def shared_window_only(sold=450, count=493, calls=None):
    """Like the real cache: only the shared rolling window has ever been
    fetched, so any other exact start/days key is empty and still loading."""
    def forecast(start, days, force=False, sections=fc.SECTIONS):
        if calls is not None:
            calls.append((start, days))
        if start == TODAY and days == fc.HOTEL_WINDOW_DAYS:
            return {"hotel": [{"date": d, "roomsSold": sold, "roomCount": count} for d in _days(TODAY, days)],
                    "sections": {"hotel": _state()}}
        return {"hotel": [], "sections": {"hotel": _state(refreshing=True, loaded=False)}}
    return forecast


def test_ad_hoc_range_is_answered_from_the_shared_window(monkeypatch):
    """The bug: pace for 20 Dec + 17 days (never fetched as that exact key)
    came back with no PMS occupancy at all."""
    calls = []
    monkeypatch.setattr(fc, "cached_forecast", shared_window_only(calls=calls))
    occ = fc.hotel_occupancy(date(2026, 12, 20), date(2027, 1, 5))
    assert len(occ["rows"]) == 17 and not occ["pending"]
    assert occ["rows"]["2026-12-26"]["occupancy"] == pytest.approx(450 / 493 * 100)
    assert calls == [(TODAY, fc.HOTEL_WINDOW_DAYS)]  # no exact-range fetch needed


def test_dates_outside_the_window_fall_back_to_an_exact_fetch(monkeypatch):
    calls = []
    monkeypatch.setattr(fc, "cached_forecast", shared_window_only(calls=calls))
    occ = fc.hotel_occupancy(date(2026, 12, 1), date(2026, 12, 12))
    assert set(occ["rows"]) == {"2026-12-11", "2026-12-12"} and occ["pending"]
    assert calls[-1] == (date(2026, 12, 1), 12)


def test_earlier_cached_ranges_fill_gaps(monkeypatch):
    with fc._cache_db() as conn:
        conn.execute("INSERT INTO forecast_cache(key, payload, fetched) VALUES (?, ?, ?)",
                     ("2026-12-01:5:hotel", '[{"date": "2026-12-03", "roomsSold": 300, "roomCount": 493}]', 1.0))
    monkeypatch.setattr(fc, "cached_forecast", shared_window_only())
    occ = fc.hotel_occupancy(date(2026, 12, 3), date(2026, 12, 3))
    assert occ["rows"]["2026-12-03"]["roomsSold"] == 300


def test_wait_blocks_until_the_shared_window_loads(monkeypatch):
    responses = [{"hotel": [], "sections": {"hotel": _state(refreshing=True, loaded=False)}}] * 2
    loaded = shared_window_only()(TODAY, fc.HOTEL_WINDOW_DAYS)
    seq = iter(responses + [loaded])
    monkeypatch.setattr(fc, "cached_forecast", lambda *a, **k: next(seq))
    monkeypatch.setattr(fc.time, "sleep", lambda s: None)
    occ = fc.hotel_occupancy(TODAY, TODAY, wait_seconds=30)
    assert occ["rows"][TODAY.isoformat()]["roomsSold"] == 450


def test_pace_rows_carry_pms_occupancy_not_rooms_over_capacity(monkeypatch):
    monkeypatch.setattr(fc, "cached_forecast", shared_window_only(sold=1, count=10))
    be.upsert([api_row(1, "2026-11-01", "2026-12-20", "2026-12-22"),
               api_row(2, "2026-11-01", "2026-12-20", "2026-12-22")])
    rows = be.pace_table("2026-12-20", "2026-12-21")
    assert rows[0]["rooms"] == 2
    assert rows[0]["occupancy"] == rows[0]["pmsOccupancy"] == 10
    assert rows[0]["occupancySource"] == "pms"


def test_pace_filters_leave_occupancy_null(monkeypatch):
    monkeypatch.setattr(fc, "cached_forecast", shared_window_only())
    rows = be.pace_table("2026-12-20", "2026-12-20", group="fit")
    assert rows[0]["occupancy"] is None and rows[0]["occupancySource"] is None


def test_pending_pms_uses_inventory_and_is_not_cached(monkeypatch):
    empty = {"hotel": [], "sections": {"hotel": _state(refreshing=True, loaded=False)}}
    monkeypatch.setattr(fc, "cached_forecast", lambda *a, **k: empty)
    monkeypatch.setattr(be, "_inventory_occupancy", lambda: {"2026-12-20": 47.5})
    rows = be.pace_table("2026-12-20", "2026-12-20")
    assert rows[0]["occupancy"] == 47.5 and rows[0]["occupancySource"] == "inventory"
    assert rows[0]["pmsOccupancy"] is None
    # Once the PMS window lands, the very next call returns it (nothing cached).
    monkeypatch.setattr(fc, "cached_forecast", shared_window_only())
    rows = be.pace_table("2026-12-20", "2026-12-20")
    assert rows[0]["occupancySource"] == "pms"


def test_no_store_propagates_to_the_calling_report():
    calls = []

    @report_cache.cached_report
    def inner():
        report_cache.no_store()
        return 1

    @report_cache.cached_report
    def outer():
        calls.append(1)
        return inner()

    outer(); outer()
    assert len(calls) == 2


def test_occupancy_route(client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(fc, "cached_forecast", shared_window_only())
    data = client.get("/api/rms/occupancy?start=2026-12-26&end=2026-12-27").get_json()
    assert [r["roomsSold"] for r in data["rows"]] == [450, 450]
    assert data["rows"][0]["source"] == "pms"
    assert client.get("/api/rms/occupancy?start=2026-12-27&end=2026-12-26").status_code == 400
