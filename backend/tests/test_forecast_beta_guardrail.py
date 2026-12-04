"""Guardrail: the beta's kill switch only toggles whether its own blueprint
is registered - the live yield engine's output must be byte-identical with
the beta on or off, since nothing in app/forecast_beta/ is imported by, or
patches, revenue/yield_engine.py."""
import contextlib
import io

import pandas as pd
import pytest

from app import create_app
from app import forecast_beta
from app.revenue import allotment_rules
from app.revenue import season_calendar
from app.revenue import yield_engine as engine


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(season_calendar, "get_data_path", lambda name: str(tmp_path / name))
    monkeypatch.setattr(allotment_rules, "get_data_path", lambda name: str(tmp_path / name))
    return tmp_path


def _yield_output():
    row = {**dict.fromkeys(engine.ROOM_CAPS, 0), "Date": pd.Timestamp("2026-10-01"),
          "Occupancy": 80, "Season": "High", "DemandLevel": "Medium",
          "Deluxe Room": 40, "Premiere Room": 60}
    with contextlib.redirect_stdout(io.StringIO()):
        result = engine.apply_yield_matrix(pd.DataFrame([row]), allocation_policy={},
                                           include_simple_rooms=False)
    return result.to_dict(orient="records")


# Computed once, as the reference the parametrized runs below are checked against.
_BASELINE = _yield_output()


@pytest.mark.parametrize("enabled", [True, False])
def test_app_creation_does_not_change_yield_engine_behavior(enabled, monkeypatch):
    # ENABLED is read once at process start in real deployments (it gates
    # app/__init__.py's blueprint registration) - monkeypatching the
    # attribute directly simulates that, since re-setting the env var after
    # app.forecast_beta has already been imported wouldn't do anything.
    monkeypatch.setattr(forecast_beta, "ENABLED", enabled)
    create_app()  # registering (or not) the beta blueprint must have no side effect
    assert _yield_output() == _BASELINE


def test_kill_switch_toggles_only_the_blueprint(monkeypatch):
    monkeypatch.setattr(forecast_beta, "ENABLED", False)
    disabled_routes = {r.rule for r in create_app().url_map.iter_rules()}
    monkeypatch.setattr(forecast_beta, "ENABLED", True)
    enabled_routes = {r.rule for r in create_app().url_map.iter_rules()}
    beta_routes = enabled_routes - disabled_routes
    assert beta_routes and all("forecast-beta" in r for r in beta_routes)
    # Every non-beta route is identical either way.
    assert disabled_routes == enabled_routes - beta_routes
