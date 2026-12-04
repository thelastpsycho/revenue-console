"""Phase 1b: a read-only copy of revenue/yield_engine.apply_yield_matrix's
base BAR matrix and scarcity-escalation logic (Deluxe/Premiere only - the
only two room types that go through BAR yielding), fed a forecasted
occupancy/remaining-inventory pair instead of the live on-the-books one.

yield_engine.py is left untouched (see docs/forecast-beta-plan.md's
guardrails), so this is necessarily a duplicate, not a shared import -
tests/test_forecast_beta_shadow_bar.py runs apply_yield_matrix itself on a
(season, demand) grid and checks it against this copy, so the two can't
silently drift apart without a test failing.

Deliberately out of scope here, matching the plan: bar_level_shift (the
manual yielder's whole-matrix rank shift) and the full-occupancy-block/
upgrade-routing allocation logic - none of those affect the BAR level
itself for a date that isn't already blocked.
"""

ROOM_TYPES = ("Deluxe Room", "Premiere Room")

# Mirrors yield_engine.ROOM_CAPS for just the two BAR-yielded room types.
ROOM_CAPS = {"Deluxe Room": 160, "Premiere Room": 260}
VERY_LOW_THRESHOLD_PCT = 0.05
LOW_THRESHOLD_PCT = 0.2
DEMAND_BINS = (70, 85, 100)
DEMAND_LABELS = ("Low", "Medium", "High")

YIELD_MATRIX = {
    "Deluxe Room": {
        "Normal":   {"High": "BAR4", "Medium": "BAR5", "Low": "BAR7"},
        "Shoulder": {"High": "BAR3", "Medium": "BAR4", "Low": "BAR6"},
        "High":     {"High": "BAR2", "Medium": "BAR3", "Low": "BAR5"},
        "Peak":     {"High": "BAR2", "Medium": "BAR3", "Low": "BAR4"},
    },
    "Premiere Room": {
        "Normal":   {"High": "BAR4", "Medium": "BAR5", "Low": "BAR7"},
        "Shoulder": {"High": "BAR3", "Medium": "BAR4", "Low": "BAR6"},
        "High":     {"High": "BAR2", "Medium": "BAR3", "Low": "BAR5"},
        "Peak":     {"High": "BAR2", "Medium": "BAR3", "Low": "BAR4"},
    },
}

BAR_RATE_ORDER = {"BAR7": 6, "BAR6": 5, "BAR5": 4, "BAR4": 3, "BAR3": 2, "BAR2": 1}
BAR_RATE_REVERSE = {rank: bar for bar, rank in BAR_RATE_ORDER.items()}


def demand_level(occupancy_pct):
    for upper, label in zip(DEMAND_BINS, DEMAND_LABELS):
        if occupancy_pct <= upper:
            return label
    return DEMAND_LABELS[-1]


def _adjust_for_scarcity(base_bar, remaining, room_type, season):
    capacity = ROOM_CAPS[room_type]
    base_rank = BAR_RATE_ORDER.get(base_bar, 4)
    min_rank = 1 if season in ("Peak", "High", "Shoulder") else 2
    if remaining <= capacity * VERY_LOW_THRESHOLD_PCT:
        band, new_rank = "Very Low", max(min_rank, base_rank - 2)
    elif remaining <= capacity * LOW_THRESHOLD_PCT:
        band, new_rank = "Low", max(min_rank, base_rank - 1)
    else:
        band, new_rank = "Moderate/High", base_rank
    return BAR_RATE_REVERSE.get(new_rank, base_bar), band


def recommended_bar(room_type, season, occupancy_pct, remaining):
    """(bar, demand_level, scarcity_band) for one occupancy/remaining-
    inventory pair - the same two-step lookup apply_yield_matrix runs per row."""
    demand = demand_level(occupancy_pct)
    base_bar = YIELD_MATRIX[room_type][season][demand]
    bar, band = _adjust_for_scarcity(base_bar, remaining, room_type, season)
    return bar, demand, band


def compare(room_type, season, live_occupancy_pct, live_remaining, forecast_occupancy_pct, forecast_remaining):
    """Live vs. shadow BAR for one date/room type - the beta page's core row."""
    live_bar, live_demand, _ = recommended_bar(room_type, season, live_occupancy_pct, live_remaining)
    shadow_bar, shadow_demand, scarcity_band = recommended_bar(
        room_type, season, forecast_occupancy_pct, forecast_remaining)
    reason = (f"OTB {live_occupancy_pct:.0f}% -> forecast {forecast_occupancy_pct:.0f}%: "
             f"{live_demand} -> {shadow_demand}")
    return {
        "roomType": room_type, "season": season,
        "liveBar": live_bar, "shadowBar": shadow_bar,
        "diffRanks": BAR_RATE_ORDER.get(live_bar, 0) - BAR_RATE_ORDER.get(shadow_bar, 0),
        "reason": reason, "scarcityBand": scarcity_band,
    }
