"""Phase 1 walk-forward backtest: the model is only worth showing as a
recommendation once it beats STLY pace and a naive baseline on held-out
months it never trained on.

The PMS's own forecast (revenue/rms_forecast.py) is deliberately NOT one of
these baselines - that endpoint has a 5-minute cache, not a persisted
history, so there is nothing to replay walk-forward against past months.
It's compared live instead (today's model forecast vs today's cached PMS
forecast), surfaced on the model-health panel rather than folded into this
historical MAE.
"""

from . import db as beta_db
from . import model as beta_model


def _month_key(stay_date):
    return stay_date[:7]


def naive_predict(train_rows, row):
    """OTB + the average historical pickup for the same lead bucket and
    day-of-week seen in training so far, falling back to the lead bucket's
    overall average pickup when that weekday hasn't been seen yet."""
    dow_key = (row["dowSin"], row["dowCos"])
    same_dow = [r["pickup"] for r in train_rows
               if r["leadBucket"] == row["leadBucket"] and (r["dowSin"], r["dowCos"]) == dow_key]
    pool = same_dow or [r["pickup"] for r in train_rows if r["leadBucket"] == row["leadBucket"]]
    avg_pickup = sum(pool) / len(pool) if pool else 0.0
    return row["otb"] + avg_pickup


def stly_predict(row):
    """This year's OTB x last year's final / last year's OTB - falls back to
    "no pickup expected" when STLY isn't available or last year had no OTB
    at the equivalent lead (can't divide by zero demand)."""
    if row["hasStly"] and row["stlyOtb"]:
        return row["otb"] * (row["stlyFinal"] / row["stlyOtb"])
    return row["otb"]


def walk_forward(rows, room_type, lead_bucket, alpha=beta_model.DEFAULT_ALPHA,
                 min_train_rows=beta_model.MIN_TRAINING_ROWS):
    """Expanding-window backtest for one (room type, lead bucket): each
    calendar month of stay dates is predicted using only rows from stay
    dates in earlier months. Returns None if there isn't enough history to
    hold out at least one month."""
    bucket_rows = sorted((r for r in rows if r["leadBucket"] == lead_bucket), key=lambda r: r["stayDate"])
    months = sorted({_month_key(r["stayDate"]) for r in bucket_rows})
    if len(months) < 2:
        return None

    errors = {"model": [], "stly": [], "naive": []}
    folds_run = 0
    for held_out_month in months[1:]:
        train_rows = [r for r in bucket_rows if _month_key(r["stayDate"]) < held_out_month]
        test_rows = [r for r in bucket_rows if _month_key(r["stayDate"]) == held_out_month]
        if len(train_rows) < min_train_rows or not test_rows:
            continue
        x, y = beta_model._design_matrix(train_rows)
        coefficients = beta_model.fit_ridge(x, y, alpha)
        folds_run += 1
        for row in test_rows:
            actual_final = row["finalRooms"]
            model_final = row["otb"] + beta_model.predict_pickup(coefficients, row)
            errors["model"].append(abs(actual_final - model_final))
            errors["stly"].append(abs(actual_final - stly_predict(row)))
            errors["naive"].append(abs(actual_final - naive_predict(train_rows, row)))

    evaluated = len(errors["model"])
    if not evaluated:
        return None
    mae_model = sum(errors["model"]) / evaluated
    mae_stly = sum(errors["stly"]) / evaluated
    mae_naive = sum(errors["naive"]) / evaluated
    return {
        "roomType": room_type, "leadBucket": lead_bucket, "folds": folds_run, "rows": evaluated,
        "maeModel": mae_model, "maeStly": mae_stly, "maeNaive": mae_naive,
        "beatsStly": mae_model < mae_stly, "beatsNaive": mae_model < mae_naive,
    }


def _now():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def store_result(result):
    with beta_db.db() as conn:
        conn.execute("""
            INSERT INTO backtest_results (room_type, lead_bucket, computed_at, folds, rows,
                mae_model, mae_stly, mae_naive, beats_stly, beats_naive)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (result["roomType"], result["leadBucket"], _now(), result["folds"], result["rows"],
              result["maeModel"], result["maeStly"], result["maeNaive"],
              int(result["beatsStly"]), int(result["beatsNaive"])))


def latest_results(room_type=None):
    query = """
        SELECT b.* FROM backtest_results b
        INNER JOIN (
            SELECT room_type, lead_bucket, MAX(id) AS max_id FROM backtest_results
            {where} GROUP BY room_type, lead_bucket
        ) latest ON latest.max_id = b.id
        ORDER BY b.room_type, b.lead_bucket
    """.format(where="WHERE room_type = ?" if room_type else "")
    params = (room_type,) if room_type else ()
    with beta_db.db() as conn:
        rows = conn.execute(query, params).fetchall()
    return [dict(r) for r in rows]
