"""Stay control suggestions: min stay, CTA, CTD from PMS occupancy."""
from datetime import date, timedelta

import pytest

from app.revenue import stay_controls as sc

TODAY = date(2027, 1, 10)


def rows(occ_by_offset, pickup=None):
    """occ_by_offset: {day offset from TODAY: PMS occupancy %}."""
    return [{"date": (TODAY + timedelta(days=k)).isoformat(), "pmsOccupancy": v,
             "pickupRooms": (pickup or {}).get(k)} for k, v in occ_by_offset.items()]


def run(occ, pickup=None, days=7):
    return sc.suggest(TODAY, TODAY + timedelta(days=days - 1), today=TODAY,
                      pace_rows=rows(occ, pickup), high=85)["suggestions"]


def test_busy_night_next_to_a_soft_one_gets_min_stay_2():
    out = run({0: 50, 1: 60, 2: 90, 3: 75, 4: 50, 5: 50, 6: 50}, pickup={2: 12})
    assert [(s["date"], s["type"], s["value"]) for s in out] == [("2027-01-12", "min_stay", 2)]
    assert out[0]["confidence"] == "high" and "60%" in out[0]["reason"]


def test_middle_of_a_sell_out_run_gets_cta_not_min_stay():
    out = run({0: 50, 1: 95, 2: 96, 3: 95, 4: 80, 5: 80, 6: 80})
    # The first peak night borders a 50% night, so it gets Min 2; the middle one gets CTA.
    assert [(s["date"], s["type"]) for s in out] == [("2027-01-11", "min_stay"), ("2027-01-12", "cta")]


def test_soft_night_after_a_peak_night_gets_ctd():
    out = run({0: 80, 1: 80, 2: 95, 3: 60, 4: 80, 5: 80, 6: 80})
    types = {(s["date"], s["type"]) for s in out}
    assert ("2027-01-13", "ctd") in types
    assert ("2027-01-12", "min_stay") in types  # the peak night itself sits next to the soft one


def test_unknown_occupancy_is_never_guessed():
    out = sc.suggest(TODAY, TODAY + timedelta(days=2), today=TODAY,
                     pace_rows=rows({0: None, 1: None, 2: None}), high=85)
    assert out["suggestions"] == [] and out["nightsWithoutOccupancy"] == 3


def test_past_dates_are_skipped_and_range_is_validated():
    out = sc.suggest(TODAY - timedelta(days=5), TODAY, today=TODAY, pace_rows=rows({0: 50}), high=85)
    assert out["start"] == TODAY.isoformat()
    with pytest.raises(ValueError):
        sc.suggest(TODAY, TODAY + timedelta(days=200), today=TODAY, pace_rows=[])
