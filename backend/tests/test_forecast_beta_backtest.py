"""Phase 1 walk-forward backtest: baseline formulas (STLY pace, naive
historical-average pickup) and the expanding-window evaluation that gates
whether a model's forecast is ever shown as a recommendation."""
from datetime import date, timedelta

import pytest

from app.forecast_beta import backtest as bt
from app.forecast_beta import db as beta_db
from app.forecast_beta import model as beta_model


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(beta_db, "get_data_path", lambda name: str(tmp_path / name))
    return tmp_path


def _row(stay_date, otb, pickup, final_rooms, stly_otb=10, stly_final=12, has_stly=1):
    d = date.fromisoformat(stay_date)
    return {
        "stayDate": stay_date, "leadBucket": 14, "otb": otb, "pickup": pickup, "finalRooms": final_rooms,
        "pickup7d": 1, "stlyOtb": stly_otb, "stlyFinal": stly_final, "hasStly": has_stly,
        "dowSin": 0.0, "dowCos": 1.0, "monthSin": 0.5, "monthCos": 0.5,
        "seasonHigh": 0, "seasonPeak": 0, "seasonShoulder": 0, "groupShare": 0.0,
        "quality": "observed",
    }


def test_stly_predict_scales_otb_by_last_years_pickup_ratio():
    row = _row("2026-10-05", otb=10, pickup=5, final_rooms=15, stly_otb=20, stly_final=30)
    assert bt.stly_predict(row) == pytest.approx(10 * (30 / 20))


def test_stly_predict_falls_back_to_otb_when_unavailable():
    row = _row("2026-10-05", otb=10, pickup=5, final_rooms=15, stly_otb=0, has_stly=0)
    assert bt.stly_predict(row) == 10


def test_naive_predict_uses_average_pickup_for_same_lead_and_weekday():
    train = [_row("2026-09-01", otb=10, pickup=4, final_rooms=14),
             _row("2026-09-08", otb=12, pickup=6, final_rooms=18)]
    row = _row("2026-10-05", otb=20, pickup=0, final_rooms=0)
    assert bt.naive_predict(train, row) == pytest.approx(20 + (4 + 6) / 2)


def test_walk_forward_needs_at_least_two_distinct_months():
    rows = [_row(f"2026-09-{d:02d}", otb=10, pickup=5, final_rooms=15) for d in range(1, 10)]
    assert bt.walk_forward(rows, "Deluxe Room", 14, min_train_rows=1) is None


def _synthetic_rows(months=4, days_per_month=25):
    """final = otb + 5 always; a model that learns the constant +5 pickup
    should have zero error, while naive (average pickup so far) also
    converges to ~5 given this data and STLY (using a very different last-
    year ratio) should be noticeably worse."""
    rows = []
    start = date(2026, 1, 1)
    for m in range(months):
        for day_offset in range(days_per_month):
            d = start + timedelta(days=m * 30 + day_offset)
            otb = 10 + day_offset % 5
            rows.append(_row(d.isoformat(), otb=otb, pickup=5, final_rooms=otb + 5,
                             stly_otb=10, stly_final=10))  # STLY implies zero pickup - wrong on purpose
    return rows


def test_walk_forward_scores_a_perfect_model_better_than_a_misleading_stly_baseline():
    rows = _synthetic_rows()
    result = bt.walk_forward(rows, "Deluxe Room", 14, min_train_rows=5)
    assert result is not None
    assert result["roomType"] == "Deluxe Room"
    assert result["leadBucket"] == 14
    assert result["folds"] >= 1
    assert result["maeModel"] < result["maeStly"]
    assert result["beatsStly"] is True


def test_store_result_and_latest_results_round_trip():
    result = {"roomType": "Deluxe Room", "leadBucket": 14, "folds": 3, "rows": 50,
             "maeModel": 1.2, "maeStly": 2.5, "maeNaive": 1.8, "beatsStly": True, "beatsNaive": True}
    bt.store_result(result)
    bt.store_result({**result, "maeModel": 0.9})  # a newer run for the same bucket

    latest = bt.latest_results("Deluxe Room")
    assert len(latest) == 1
    assert latest[0]["mae_model"] == 0.9  # only the most recent row per (room, lead) is returned


def test_latest_results_keeps_room_types_and_lead_buckets_separate():
    bt.store_result({"roomType": "Deluxe Room", "leadBucket": 14, "folds": 1, "rows": 10,
                     "maeModel": 1.0, "maeStly": 2.0, "maeNaive": 1.5, "beatsStly": True, "beatsNaive": True})
    bt.store_result({"roomType": "Premiere Room", "leadBucket": 14, "folds": 1, "rows": 10,
                     "maeModel": 3.0, "maeStly": 2.0, "maeNaive": 1.5, "beatsStly": False, "beatsNaive": False})
    assert {r["room_type"] for r in bt.latest_results()} == {"Deluxe Room", "Premiere Room"}
