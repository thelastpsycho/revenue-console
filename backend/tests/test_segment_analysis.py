"""Segment analysis: market segment x month vs STLY, LY final and budget."""
from datetime import date

import pytest

from app.revenue import booking_events as be, rms_budget, rms_forecast as fc, report_cache
from app.revenue.rms_reports import _month_windows, segment_by_month
from test_rms import api_row, client  # noqa: F401  (client fixture)

TODAY = date(2026, 10, 13)


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for module in (be, rms_budget, fc):
        monkeypatch.setattr(module, 'get_data_path', lambda name: str(tmp_path / name))
    monkeypatch.setattr(be, '_today', lambda: TODAY)
    monkeypatch.setattr(report_cache, 'TTL_SECONDS', 0)
    with be._db() as conn:
        be._set_meta(conn, 'backfillFrom', '2023-01-01')


def stays(first_id, n, booked, arrival, departure, market_id, rate=1_000_000.0):
    return [api_row(first_id + i, booked, arrival, departure, market_id=market_id, rate=rate) for i in range(n)]


def budget(market_id, start, days, rooms, revenue):
    conn = rms_budget._connect()
    for i in range(days):
        d = date.fromisoformat(start).toordinal() + i
        conn.execute('INSERT INTO daily_budget VALUES (?,?,?,?,?)',
                     (date.fromordinal(d).isoformat(), market_id, 'gross', rooms, revenue))
    conn.commit()
    conn.close()


def test_month_windows_clip_partial_months():
    assert _month_windows('2026-10-20', '2026-12-05') == [
        ('2026-10', '2026-10-20', '2026-10-31'), ('2026-11', '2026-11-01', '2026-11-30'),
        ('2026-12', '2026-12-01', '2026-12-05')]


def test_segment_months_compare_to_last_year_and_budget_and_name_the_drag():
    # This November: 2 government (market 3) and 6 online (market 8) one-night stays.
    rows = stays(1, 2, '2026-09-01', '2026-11-10', '2026-11-11', 3) + stays(100, 6, '2026-09-01', '2026-11-10', '2026-11-11', 8)
    # Last year, same weekday (364 days earlier = 2025-11-11): 7 government, 4 online, all booked well ahead.
    rows += stays(200, 7, '2025-08-01', '2025-11-11', '2025-11-12', 3) + stays(300, 4, '2025-08-01', '2025-11-11', '2025-11-12', 8)
    be.upsert(rows)
    budget(3, '2026-11-01', 30, 0.2, 200_000)  # 6 room-nights / 6m for the month
    result = segment_by_month('2026-11-01', '2026-11-30')
    month = result['months'][0]
    seg = {s['id']: s for s in month['segments']}
    gov, online = seg['3'], seg['8']
    assert (gov['rooms'], gov['revenue'], gov['adr']) == (2, 2_000_000, 1_000_000)
    assert gov['stly']['rooms'] == 7 and gov['vsStly'] == {'rooms': -5, 'revenue': -5_000_000}
    assert gov['lyFinal']['rooms'] == 7
    assert gov['budget']['rooms'] == pytest.approx(6) and gov['vsBudget']['rooms'] == pytest.approx(-4)
    assert online['vsStly']['rooms'] == 2 and online['budget'] is None
    assert month['biggestDragVsStly']['id'] == '3' and month['biggestGainVsStly']['id'] == '8'
    assert month['biggestDragVsBudget']['id'] == '3' and month['biggestGainVsBudget'] is None
    assert month['total'] == {'rooms': 8, 'revenue': 8_000_000}
    assert month['totalStly']['rooms'] == 11
    assert month['stlyQuality'] == 'estimated'  # LY predates the first observed sync
    assert month['hasBudget'] is True and month['partial'] is False


def test_future_comparison_period_has_no_ly_final():
    be.upsert(stays(1, 1, '2026-09-01', '2027-03-10', '2027-03-11', 8))
    month = segment_by_month('2027-03-01', '2027-03-31')['months'][0]
    assert month['lyFinalQuality'] != 'unavailable'  # March 2026 is in the past
    month = segment_by_month('2026-10-13', '2026-10-31')['months'][0]
    assert month['partial'] is True


def test_endpoint_validates_range(client):
    assert client.get('/api/rms/segments/monthly?start=2026-11-01&end=2026-10-01').status_code == 400
    ok = client.get('/api/rms/segments/monthly?start=2026-11-01&end=2026-12-31')
    assert ok.status_code == 200 and [m['month'] for m in ok.get_json()['months']] == ['2026-11', '2026-12']
