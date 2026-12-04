"""SQLite storage for the forecast-beta package: parsed BAR history, trained
pickup models, backtest results, parser diagnostics, comp-set rates and
price-sensitivity results. Its own database file, forecast_beta.db - never
shared with a live pipeline database."""

import threading
from contextlib import contextmanager

import sqlite3

from ..infrastructure.paths import get_data_path

DB_FILE = "forecast_beta.db"
_lock = threading.Lock()


def _connect():
    conn = sqlite3.connect(get_data_path(DB_FILE))
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS bar_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id INTEGER NOT NULL,
            run_started_at TEXT,
            stay_date TEXT NOT NULL,
            room_type TEXT NOT NULL,
            remaining INTEGER,
            scarcity_band TEXT,
            base_bar TEXT,
            final_bar TEXT NOT NULL,
            pushed INTEGER NOT NULL DEFAULT 0,
            UNIQUE (run_id, stay_date, room_type)
        );
        CREATE INDEX IF NOT EXISTS idx_bar_history_date ON bar_history(stay_date, room_type);

        CREATE TABLE IF NOT EXISTS bar_history_parsed_runs (
            run_id INTEGER PRIMARY KEY,
            parsed_at TEXT NOT NULL,
            unparsed_count INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS bar_history_parse_errors (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id INTEGER NOT NULL,
            message TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS pickup_models (
            room_type TEXT NOT NULL,
            lead_bucket INTEGER NOT NULL,
            feature_names TEXT NOT NULL,
            coefficients TEXT NOT NULL,
            alpha REAL NOT NULL,
            trained_at TEXT NOT NULL,
            training_rows INTEGER NOT NULL,
            training_estimated_rows INTEGER NOT NULL,
            PRIMARY KEY (room_type, lead_bucket)
        );

        CREATE TABLE IF NOT EXISTS backtest_results (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            room_type TEXT NOT NULL,
            lead_bucket INTEGER NOT NULL,
            computed_at TEXT NOT NULL,
            folds INTEGER NOT NULL,
            rows INTEGER NOT NULL,
            mae_model REAL,
            mae_stly REAL,
            mae_naive REAL,
            beats_stly INTEGER,
            beats_naive INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_backtest_room_lead ON backtest_results(room_type, lead_bucket, computed_at);

        CREATE TABLE IF NOT EXISTS comp_rates (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            shop_date TEXT NOT NULL,
            stay_date TEXT NOT NULL,
            hotel TEXT NOT NULL,
            rate REAL NOT NULL,
            currency TEXT,
            meal_basis TEXT,
            los INTEGER,
            channel TEXT,
            UNIQUE (shop_date, stay_date, hotel, channel)
        );
        CREATE INDEX IF NOT EXISTS idx_comp_rates_stay ON comp_rates(stay_date);

        CREATE TABLE IF NOT EXISTS comp_rates_ingest_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            filename TEXT,
            fetched_at TEXT NOT NULL,
            rows INTEGER NOT NULL DEFAULT 0,
            error TEXT
        );

        -- Operator-entered BAR-level -> actual price mapping. Nothing else in
        -- this codebase stores a real currency amount per BAR level (D-EDGE
        -- holds that externally) - this is the one place the beta needs it,
        -- to compute "our rate vs. comp-set" instead of comparing a bare
        -- BAR2..BAR7 label against an actual rate.
        CREATE TABLE IF NOT EXISTS bar_rate_card (
            room_type TEXT NOT NULL,
            bar_level TEXT NOT NULL,
            rate REAL NOT NULL,
            currency TEXT NOT NULL DEFAULT 'IDR',
            updated_at TEXT NOT NULL,
            PRIMARY KEY (room_type, bar_level)
        );

        CREATE TABLE IF NOT EXISTS price_sensitivity_results (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            room_type TEXT NOT NULL,
            computed_at TEXT NOT NULL,
            rows INTEGER NOT NULL,
            days_covered INTEGER NOT NULL,
            sufficient_data INTEGER NOT NULL,
            intercept REAL,
            rooms_per_bar_rank REAL,
            rooms_per_10pct_gap REAL
        );
        CREATE INDEX IF NOT EXISTS idx_price_sensitivity_room ON price_sensitivity_results(room_type, computed_at);
    """)
    return conn


@contextmanager
def db():
    conn = _connect()
    try:
        with conn:  # commits, or rolls back on error
            yield conn
    finally:
        conn.close()
