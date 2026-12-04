"""Phase 1b: shadow_bar.py is a necessary read-only duplicate of
yield_engine.apply_yield_matrix's BAR matrix (yield_engine.py itself is left
untouched - see docs/forecast-beta-plan.md's guardrails). This test runs the
real apply_yield_matrix on a (season, demand, scarcity) grid and checks it
against shadow_bar's own lookup, so the two can't silently drift apart."""
import contextlib
import io

import pandas as pd
import pytest

from app.forecast_beta import shadow_bar
from app.revenue import allotment_rules
from app.revenue import season_calendar
from app.revenue import yield_engine as engine

SEASONS = ("Normal", "Shoulder", "High", "Peak")
DEMANDS = ("Low", "Medium", "High")
ROOM_TYPES = ("Deluxe Room", "Premiere Room")
OCCUPANCY_FOR_DEMAND = {"Low": 30, "Medium": 80, "High": 95}


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(season_calendar, "get_data_path", lambda name: str(tmp_path / name))
    monkeypatch.setattr(allotment_rules, "get_data_path", lambda name: str(tmp_path / name))
    return tmp_path


def _run_live(room_type, season, demand, remaining):
    row = {**dict.fromkeys(engine.ROOM_CAPS, 0), "Date": pd.Timestamp("2026-10-01"),
          "Occupancy": OCCUPANCY_FOR_DEMAND[demand], "Season": season, "DemandLevel": demand}
    row[room_type] = remaining
    # Keep the other BAR room type's remaining inventory generous so it
    # never triggers the Deluxe override path and muddies this row's result.
    other = "Premiere Room" if room_type == "Deluxe Room" else "Deluxe Room"
    row[other] = engine.ROOM_CAPS[other]
    with contextlib.redirect_stdout(io.StringIO()):
        result = engine.apply_yield_matrix(pd.DataFrame([row]), allocation_policy={},
                                           include_simple_rooms=False).iloc[0]
    column = "Deluxe BAR Rate" if room_type == "Deluxe Room" else "Premiere BAR Rate"
    return result[column]


@pytest.mark.parametrize("room_type", ROOM_TYPES)
@pytest.mark.parametrize("season", SEASONS)
@pytest.mark.parametrize("demand", DEMANDS)
def test_base_matrix_parity_at_ample_inventory(room_type, season, demand):
    """At ample remaining inventory (no scarcity escalation), the shadow
    lookup must return exactly the live engine's base BAR."""
    remaining = engine.ROOM_CAPS[room_type]  # 100% remaining - comfortably above the Low threshold
    live_bar = _run_live(room_type, season, demand, remaining)
    shadow_bar_value, shadow_demand, band = shadow_bar.recommended_bar(
        room_type, season, OCCUPANCY_FOR_DEMAND[demand], remaining)
    assert shadow_bar_value == live_bar
    assert shadow_demand == demand
    assert band == "Moderate/High"


@pytest.mark.parametrize("room_type", ROOM_TYPES)
@pytest.mark.parametrize("season", SEASONS)
@pytest.mark.parametrize("pct,expected_band", [(0.03, "Very Low"), (0.1, "Low")])
def test_scarcity_escalation_parity(room_type, season, pct, expected_band):
    """At low/very-low remaining inventory, the shadow's scarcity bump must
    match the live engine's escalation exactly, including the seasonal
    BAR2 floor (Normal season caps escalation at BAR3)."""
    capacity = engine.ROOM_CAPS[room_type]
    remaining = int(capacity * pct)
    demand = "Medium"
    live_bar = _run_live(room_type, season, demand, remaining)
    shadow_bar_value, _, band = shadow_bar.recommended_bar(
        room_type, season, OCCUPANCY_FOR_DEMAND[demand], remaining)
    assert shadow_bar_value == live_bar
    assert band == expected_band


def test_demand_level_matches_yield_engine_bins():
    # yield_engine bins Occupancy with pd.cut([0, 70, 85, 100], ...); the
    # boundary values themselves (70, 85) fall in the lower bucket.
    assert shadow_bar.demand_level(70) == "Low"
    assert shadow_bar.demand_level(70.01) == "Medium"
    assert shadow_bar.demand_level(85) == "Medium"
    assert shadow_bar.demand_level(85.01) == "High"
    assert shadow_bar.demand_level(100) == "High"


def test_compare_reports_a_live_to_shadow_bar_upgrade():
    result = shadow_bar.compare("Deluxe Room", "High", live_occupancy_pct=80, live_remaining=160,
                                forecast_occupancy_pct=95, forecast_remaining=160)
    assert result["liveBar"] == "BAR3"   # High season, Medium demand
    assert result["shadowBar"] == "BAR2"  # High season, High demand
    assert result["diffRanks"] == 1
    assert "80%" in result["reason"] and "95%" in result["reason"]
