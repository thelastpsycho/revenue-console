"""Beta: shadow-mode demand forecast and BAR recommendation.

Reads booking_events.db, season_calendar.db, fast_pipeline_logs.db and
inventory_allocation.db read-only; keeps its own database, forecast_beta.db.
Never writes to the live databases, and the live yield engine
(revenue/yield_engine.py) never reads from this package - it only advises,
on its own /beta/forecast page. See docs/forecast-beta-plan.md.

FORECAST_BETA_ENABLED=false in backend/.env is the kill switch: it stops the
blueprint being registered at all (see app/__init__.py).
"""

import os

ENABLED = os.environ.get("FORECAST_BETA_ENABLED", "true").strip().lower() not in ("false", "0", "")
