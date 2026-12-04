"""Phase 1: one ridge-regularized least-squares model per (room type, lead
bucket) - small and readable enough that every coefficient can be shown on
the beta page (e.g. "Peak season adds +N rooms of pickup at 60 days out"),
instead of a black-box fit. Plain numpy, not scikit-learn - pandas already
pulls numpy in as a dependency, so this adds nothing new to requirements.txt.
"""

import json
from datetime import datetime, timezone

import numpy as np

from . import db as beta_db
from .dataset import FEATURES

DEFAULT_ALPHA = 1.0
MIN_TRAINING_ROWS = 20


def _design_matrix(rows):
    x = np.array([[1.0] + [float(row[f]) for f in FEATURES] for row in rows])
    y = np.array([float(row["pickup"]) for row in rows])
    return x, y


def fit_ridge(x, y, alpha=DEFAULT_ALPHA):
    """Closed-form ridge solution for x @ beta ~= y, penalizing every
    coefficient except the intercept (column 0)."""
    n_features = x.shape[1]
    penalty = np.eye(n_features) * alpha
    penalty[0, 0] = 0
    return np.linalg.solve(x.T @ x + penalty, x.T @ y)


def predict_pickup(coefficients, row):
    x = np.array([1.0] + [float(row[f]) for f in FEATURES])
    return float(x @ coefficients)


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def train_lead_bucket(room_type, lead_bucket, rows, alpha=DEFAULT_ALPHA):
    """Fits and persists the model for one (room type, lead bucket). Returns
    None (leaving any existing model untouched) if there isn't enough data -
    an under-trained model is worse than no recommendation at all."""
    if len(rows) < MIN_TRAINING_ROWS:
        return None
    x, y = _design_matrix(rows)
    coefficients = fit_ridge(x, y, alpha)
    estimated_rows = sum(1 for r in rows if r.get("quality") == "estimated")
    with beta_db.db() as conn:
        conn.execute("""
            INSERT INTO pickup_models (room_type, lead_bucket, feature_names, coefficients, alpha,
                trained_at, training_rows, training_estimated_rows)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(room_type, lead_bucket) DO UPDATE SET
                feature_names = excluded.feature_names, coefficients = excluded.coefficients,
                alpha = excluded.alpha, trained_at = excluded.trained_at,
                training_rows = excluded.training_rows, training_estimated_rows = excluded.training_estimated_rows
        """, (room_type, lead_bucket, json.dumps(list(FEATURES)), json.dumps(coefficients.tolist()), alpha,
              _now(), len(rows), estimated_rows))
    return {"roomType": room_type, "leadBucket": lead_bucket,
            "trainingRows": len(rows), "estimatedRows": estimated_rows}


def _row_from_db(row):
    return {
        "roomType": row["room_type"], "leadBucket": row["lead_bucket"],
        "featureNames": json.loads(row["feature_names"]), "coefficients": json.loads(row["coefficients"]),
        "alpha": row["alpha"], "trainedAt": row["trained_at"],
        "trainingRows": row["training_rows"], "trainingEstimatedRows": row["training_estimated_rows"],
    }


def load_model(room_type, lead_bucket):
    with beta_db.db() as conn:
        row = conn.execute("SELECT * FROM pickup_models WHERE room_type = ? AND lead_bucket = ?",
                           (room_type, lead_bucket)).fetchone()
    return _row_from_db(row) if row else None


def list_models(room_type=None):
    query = "SELECT * FROM pickup_models"
    params = ()
    if room_type:
        query += " WHERE room_type = ?"
        params = (room_type,)
    query += " ORDER BY room_type, lead_bucket"
    with beta_db.db() as conn:
        rows = conn.execute(query, params).fetchall()
    return [_row_from_db(r) for r in rows]


def nearest_lead_bucket(lead_days, lead_buckets):
    """The largest configured bucket that doesn't exceed lead_days, or the
    smallest bucket if the stay is closer than any of them - a model trained
    at a longer lead is the closer match to "we don't have this much lead
    time left" than extrapolating a shorter-lead model backwards."""
    eligible = [b for b in lead_buckets if b <= lead_days]
    return max(eligible) if eligible else min(lead_buckets)


def predict_final_rooms(room_type, row, lead_buckets):
    """Predicted final rooms for a dataset row, using the model for the
    nearest lead bucket <= its own. Returns None if that model hasn't been
    trained yet.

    Opens a fresh SQLite connection every call (via load_model) - fine for
    one-off use, but a batch caller (forecast_for_dates et al.) looping this
    over many rows should use models_for_room_type()/predict_final_rooms_cached()
    instead: profiled directly against production, re-querying per row (even
    though only a handful of distinct lead buckets exist) was the single
    biggest remaining cost after the per-row booking_events scans were fixed."""
    bucket = nearest_lead_bucket(row["leadBucket"], lead_buckets)
    model = load_model(room_type, bucket)
    if model is None:
        return None
    coefficients = np.array(model["coefficients"])
    return row["otb"] + predict_pickup(coefficients, row)


def models_for_room_type(room_type):
    """{lead_bucket: coefficients ndarray} for every trained model of this
    room type, loaded with one query - see predict_final_rooms_cached()."""
    return {m["leadBucket"]: np.array(m["coefficients"]) for m in list_models(room_type)}


def predict_final_rooms_cached(models, row, lead_buckets):
    """Like predict_final_rooms(), but against a pre-loaded {lead_bucket:
    coefficients} dict (models_for_room_type()) instead of a fresh database
    query on every call."""
    bucket = nearest_lead_bucket(row["leadBucket"], lead_buckets)
    coefficients = models.get(bucket)
    if coefficients is None:
        return None
    return row["otb"] + predict_pickup(coefficients, row)
