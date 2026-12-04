"""Phase 1 ridge regression: numeric correctness of the closed-form solve,
and the train/load/predict round trip through forecast_beta.db."""
import numpy as np
import pytest

from app.forecast_beta import db as beta_db
from app.forecast_beta import model as beta_model


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(beta_db, "get_data_path", lambda name: str(tmp_path / name))
    return tmp_path


def test_fit_ridge_recovers_exact_linear_relationship_with_zero_alpha():
    rng = np.random.default_rng(0)
    x = np.column_stack([np.ones(50), rng.normal(size=(50, 2))])
    true_beta = np.array([2.0, 3.0, -1.5])
    y = x @ true_beta
    fitted = beta_model.fit_ridge(x, y, alpha=0.0)
    np.testing.assert_allclose(fitted, true_beta, atol=1e-8)


def test_fit_ridge_shrinks_slopes_but_not_the_intercept():
    rng = np.random.default_rng(1)
    x = np.column_stack([np.ones(200), rng.normal(size=(200, 2))])
    true_beta = np.array([5.0, 2.0, -2.0])
    y = x @ true_beta + rng.normal(scale=0.01, size=200)
    unregularized = beta_model.fit_ridge(x, y, alpha=0.0)
    regularized = beta_model.fit_ridge(x, y, alpha=50.0)
    assert abs(regularized[0] - 5.0) < abs(unregularized[0] - 5.0) + 0.5  # intercept still ~right
    assert abs(regularized[1]) < abs(unregularized[1])  # slopes pulled toward zero
    assert abs(regularized[2]) < abs(unregularized[2])


def _row(otb=10, pickup=5, lead=14, quality="observed"):
    return {
        "otb": otb, "pickup7d": 2, "stlyOtb": 8, "hasStly": 1, "dowSin": 0.0, "dowCos": 1.0,
        "monthSin": 0.5, "monthCos": 0.5, "seasonHigh": 0, "seasonPeak": 0, "seasonShoulder": 0,
        "groupShare": 0.1, "pickup": pickup, "leadBucket": lead, "quality": quality,
    }


def test_train_lead_bucket_requires_a_minimum_number_of_rows():
    rows = [_row() for _ in range(beta_model.MIN_TRAINING_ROWS - 1)]
    assert beta_model.train_lead_bucket("Deluxe Room", 14, rows) is None
    assert beta_model.load_model("Deluxe Room", 14) is None


def test_train_and_load_round_trip():
    rows = [_row(otb=i, pickup=20 - i, quality="estimated" if i % 5 == 0 else "observed")
            for i in range(beta_model.MIN_TRAINING_ROWS + 5)]
    summary = beta_model.train_lead_bucket("Deluxe Room", 14, rows)
    assert summary["roomType"] == "Deluxe Room"
    assert summary["trainingRows"] == len(rows)
    assert summary["estimatedRows"] == sum(1 for r in rows if r["quality"] == "estimated")

    model = beta_model.load_model("Deluxe Room", 14)
    assert model["leadBucket"] == 14
    assert len(model["coefficients"]) == len(model["featureNames"]) + 1  # + intercept

    # a direct nearest-bucket match at lead 14 should use exactly this model
    predicted = beta_model.predict_final_rooms("Deluxe Room", _row(otb=3, lead=14), (14,))
    assert predicted is not None


def test_training_a_different_room_type_does_not_collide():
    rows = [_row() for _ in range(beta_model.MIN_TRAINING_ROWS)]
    beta_model.train_lead_bucket("Deluxe Room", 14, rows)
    assert beta_model.load_model("Premiere Room", 14) is None
    assert beta_model.load_model("Deluxe Room", 14) is not None


def test_nearest_lead_bucket_picks_the_largest_not_exceeding():
    buckets = (0, 3, 7, 14, 30)
    assert beta_model.nearest_lead_bucket(10, buckets) == 7
    assert beta_model.nearest_lead_bucket(14, buckets) == 14
    assert beta_model.nearest_lead_bucket(100, buckets) == 30
    assert beta_model.nearest_lead_bucket(-2, buckets) == 0  # smallest bucket as the floor


def test_predict_final_rooms_returns_none_without_a_trained_model():
    assert beta_model.predict_final_rooms("Deluxe Room", _row(lead=14), (14,)) is None
