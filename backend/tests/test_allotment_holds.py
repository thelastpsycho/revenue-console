"""Online allotment holds (inventory/allotment_holds.py) and the change log
(infrastructure/change_log.py)."""
from datetime import date

import pytest

from app.infrastructure import change_log
from app.integrations.pms import fast_allotment_updater as fau
from app.inventory import allotment_holds

TODAY = date(2026, 10, 7)


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    path = lambda name: str(tmp_path / name)
    monkeypatch.setattr(allotment_holds, "get_data_path", path)
    monkeypatch.setattr(change_log, "get_data_path", path)
    monkeypatch.setattr(allotment_holds, "_today", lambda: TODAY)
    return tmp_path


def test_room_types_match_the_allotment_updaters():
    assert allotment_holds.ROOM_TYPES == {c["checkbox_value"]: c["label"] for c in fau.FULL_ROOM_TYPE_CONFIG.values()}


def test_add_list_remove():
    hold = allotment_holds.add_hold({"start": "2026-10-20", "end": "2026-10-22", "rooms": ["DLT"], "note": " Group "},
                                    created_by="andi")
    assert hold["rooms"] == ["DLT"] and hold["note"] == "Group" and hold["createdBy"] == "andi"
    assert [h["id"] for h in allotment_holds.list_holds()] == [hold["id"]]
    assert allotment_holds.remove_hold(hold["id"])["id"] == hold["id"]
    assert allotment_holds.remove_hold(hold["id"]) is None
    assert allotment_holds.list_holds() == []


def test_defaults_to_every_room_type():
    hold = allotment_holds.add_hold({"start": "2026-10-20", "end": "2026-10-20"})
    assert hold["rooms"] == list(allotment_holds.ROOM_TYPES)


@pytest.mark.parametrize("payload", [
    {"start": "2026-10-20"},  # an end date is required so the hold releases itself
    {"start": "2026-10-22", "end": "2026-10-20"},
    {"start": "2026-10-01", "end": "2026-10-02"},  # in the past
    {"start": "2026-10-20", "end": "2026-10-21", "rooms": ["NOPE"]},
    {"start": "2026-10-20", "end": "2026-10-21", "rooms": []},
    {"start": "2026-10-20", "end": "2028-10-21"},  # too long
])
def test_invalid_holds_are_rejected(payload):
    with pytest.raises(allotment_holds.HoldValidationError):
        allotment_holds.add_hold(payload)


def test_holds_release_themselves_after_the_end_date(monkeypatch):
    allotment_holds.add_hold({"start": "2026-10-08", "end": "2026-10-09"})
    monkeypatch.setattr(allotment_holds, "_today", lambda: date(2026, 10, 10))
    assert allotment_holds.list_holds() == []
    assert allotment_holds.held_dates_by_type() == {code: set() for code in allotment_holds.ROOM_TYPES}


def test_fast_plan_leaves_held_dates_out_without_bridging_them():
    rows = [{"Date": d, "Deluxe Online Inventory": 10} for d in ("2026-10-20", "2026-10-21", "2026-10-22")]
    held = {"DLT": {"2026-10-21"}}
    jobs, skipped = fau.build_jobs_for_room_type("deluxe", rows, {}, skip_unchanged=False, held=held)
    assert [(j["start_date"], j["end_date"]) for j in jobs] == [("2026/10/20", "2026/10/20"), ("2026/10/22", "2026/10/22")]
    assert skipped == 1
    # Another room type isn't affected by a Deluxe-only hold.
    rows = [{"Date": "2026-10-21", "Premiere Online Inventory": 5}]
    jobs, _ = fau.build_jobs_for_room_type("premiere", rows, {}, skip_unchanged=False, held=held)
    assert len(jobs) == 1


def test_change_log_records_and_filters_by_stay_date():
    change_log.record("allotment", "push", "Deluxe online allotment set to 10", room="DLT",
                      start="2026/10/20", end="2026/10/22", value=10, source="fast_pipeline:daily")
    change_log.record("bar", "push", "Deluxe set to BAR 7 on D-EDGE", room="deluxe",
                      start=date(2026, 11, 1), end=date(2026, 11, 1), value="BAR 7")
    change_log.record("allotment", "push", "Premiere closed - FAILED: timeout", room="PRKG",
                      start="2026-10-21", success=False)
    everything = change_log.list_entries()
    assert everything["total"] == 3 and everything["entries"][0]["success"] is False  # newest first
    on_21st = change_log.list_entries(stay_date="2026-10-21")
    assert {e["room"] for e in on_21st["entries"]} == {"DLT", "PRKG"}
    assert change_log.list_entries(category="bar")["entries"][0]["start_date"] == "2026-11-01"


def test_change_log_never_raises(monkeypatch):
    def broken(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(change_log, "_connect", broken)
    assert change_log.record("bar", "push", "x") is None


def test_live_pushes_are_logged_but_dry_runs_are_not(monkeypatch):
    class FakeClient:
        def __init__(self, *a, **k):
            pass

        def login(self):
            return self

        def save_allotment(self, **kwargs):
            return {"IsSuccess": True}

    monkeypatch.setattr(fau, "PMSApiClient", FakeClient)
    job = {"room_type": "deluxe", "label": "Deluxe", "checkbox_value": "DLT",
           "start_date": "2026/10/20", "end_date": "2026/10/21", "number_of_rooms": 0}
    fau.push_jobs_concurrent([job], dry_run=True)
    assert change_log.list_entries()["total"] == 0
    fau.push_jobs_concurrent([job], dry_run=False, source="manual:andi")
    entry = change_log.list_entries()["entries"][0]
    assert entry["summary"] == "Deluxe online allotment closed" and entry["source"] == "manual:andi"
    assert (entry["start_date"], entry["end_date"]) == ("2026-10-20", "2026-10-21")
