"""Rate what-if (learning only): capture of BAR changes, measurement against
control nights, the learned table's insufficient-data gating, the what-if,
the safe daily hook and the read-only routes."""
import pathlib
from datetime import date, timedelta

import pytest

from app import create_app
from app.accounts import users as accounts_users
from app.forecast_beta import db as beta_db
from app.forecast_beta import rate_elasticity as re_mod
from app.pipeline import fast_pipeline_log_store as log_store
from app.revenue import booking_events as be
from app.revenue import season_calendar as sc

TODAY = date(2026, 11, 1)


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    path = lambda name: str(tmp_path / name)
    monkeypatch.setattr(be, "get_data_path", path)
    monkeypatch.setattr(sc, "get_data_path", path)
    monkeypatch.setattr(beta_db, "get_data_path", path)
    monkeypatch.setattr(re_mod, "get_data_path", path)
    monkeypatch.setattr(log_store, "get_data_path", path)
    log_store.init_db()
    monkeypatch.setattr(be, "_today", lambda: TODAY)
    monkeypatch.setattr(be, "_company_backfill_attempted", False)
    monkeypatch.setattr(accounts_users, "get_data_path", path)
    monkeypatch.setenv("APP_SESSION_SECRET", "b" * 48)
    monkeypatch.delenv("ALLOW_INSECURE_LOCAL_DEV", raising=False)
    return tmp_path


def d(offset):
    return (TODAY + timedelta(days=offset)).isoformat()


class FakeLookup:
    """rooms(stay, as_of) = base pickup per day elapsed since TODAY; nights in
    `boosted` pick up `boost` extra rooms per day."""
    def __init__(self, per_day=1, boosted=(), boost=0):
        self.per_day, self.boosted, self.boost = per_day, set(boosted), boost

    def rooms(self, day, as_of, room_type=None, group=None):
        elapsed = (date.fromisoformat(as_of) - TODAY).days
        rate = self.per_day + (self.boost if day in self.boosted else 0)
        return 50 + rate * elapsed


def _snapshot_all(day_offset, bars):
    re_mod.capture_snapshot(TODAY + timedelta(days=day_offset), live=bars)


def test_first_snapshot_records_no_changes_and_starts_learning():
    assert re_mod.capture_snapshot(TODAY, live={(d(20), "Deluxe Room"): "BAR7"}) == 0
    status = re_mod.status()
    assert status["changesSeen"] == 0
    assert status["learningSince"] == TODAY.isoformat()
    assert status["learningOnly"] is True
    assert "don't use for decisions" in status["label"]


def test_a_changed_bar_becomes_an_event_with_its_context():
    stay = d(20)
    re_mod.capture_snapshot(TODAY, live={(stay, "Deluxe Room"): "BAR7", (d(21), "Deluxe Room"): "BAR7"})
    new = re_mod.capture_snapshot(TODAY + timedelta(days=1),
                                  live={(stay, "Deluxe Room"): "BAR9", (d(21), "Deluxe Room"): "BAR7"})
    assert new == 1
    ev = re_mod.status()["recentChanges"][0]
    assert ev["stay_date"] == stay and ev["room_type"] == "Deluxe Room"
    assert ev["bar_before"] == "BAR7" and ev["bar_after"] == "BAR9"
    assert ev["steps"] == 2  # two levels cheaper
    assert ev["lead_days"] == 19
    assert ev["season"] in re_mod.SEASONS
    assert ev["changed_on"] == d(1)


def test_same_move_from_pipeline_log_and_snapshot_is_counted_once(monkeypatch):
    stay = d(30)
    monkeypatch.setattr(re_mod.bar_history, "list_history", lambda *a, **k: [
        {"run_id": 1, "run_started_at": TODAY.isoformat() + "T08:00", "stay_date": stay,
         "room_type": "Deluxe Room", "final_bar": "BAR6", "pushed": 1},
        {"run_id": 2, "run_started_at": d(1) + "T08:00", "stay_date": stay,
         "room_type": "Deluxe Room", "final_bar": "BAR8", "pushed": 1},
    ])
    assert re_mod.events_from_bar_history() == 1
    re_mod.capture_snapshot(TODAY + timedelta(days=1), live={(stay, "Deluxe Room"): "BAR6"})
    assert re_mod.capture_snapshot(TODAY + timedelta(days=2), live={(stay, "Deluxe Room"): "BAR8"}) == 0
    assert re_mod.status()["changesSeen"] == 1


def test_measure_compares_pickup_with_unchanged_control_nights():
    treated = d(21)
    base = {(d(k), "Deluxe Room"): "BAR7" for k in range(8, 50)}
    _snapshot_all(0, base)
    changed = dict(base)
    changed[(treated, "Deluxe Room")] = "BAR9"
    _snapshot_all(1, changed)
    lookup = FakeLookup(per_day=1, boosted=[treated], boost=2)
    n = re_mod.measure_events(today=TODAY + timedelta(days=9), lookup_factory=lambda s, e: lookup,
                              coverage_from=TODAY.isoformat())
    assert n == 1
    ev = re_mod.status()["recentChanges"][0]
    assert ev["treated_pickup"] == 21  # 3 rooms/day x 7 days
    assert ev["control_pickup"] == 7
    assert ev["effect_rooms"] == 14
    # only two same-weekday nights in the 8-30 day lead group -> day-type fallback
    assert ev["control_match"] == "dayType"
    assert ev["control_nights"] >= re_mod.MIN_CONTROL_NIGHTS


def test_controls_skip_nights_whose_bar_also_changed():
    treated, other = d(21), d(22)
    base = {(d(k), "Deluxe Room"): "BAR7" for k in range(8, 50)}
    _snapshot_all(0, base)
    changed = dict(base)
    changed[(treated, "Deluxe Room")] = "BAR9"
    changed[(other, "Deluxe Room")] = "BAR5"
    _snapshot_all(1, changed)
    lookup = FakeLookup(per_day=1, boosted=[treated, other], boost=5)
    re_mod.measure_events(today=TODAY + timedelta(days=9), lookup_factory=lambda s, e: lookup,
                          coverage_from=TODAY.isoformat())
    events = {e["stay_date"]: e for e in re_mod.status()["recentChanges"]}
    assert events[treated]["control_pickup"] == 7  # the other changed night isn't a control


def test_changes_before_booking_coverage_are_not_measured():
    _snapshot_all(0, {(d(20), "Deluxe Room"): "BAR7"})
    _snapshot_all(1, {(d(20), "Deluxe Room"): "BAR5"})
    re_mod.measure_events(today=TODAY + timedelta(days=9), lookup_factory=lambda s, e: FakeLookup(),
                          coverage_from=d(5))
    status = re_mod.status()
    assert status["changesMeasured"] == 1 and status["changesUsable"] == 0


def _insert_measured(n, season="Normal", lead=20, steps=1, effect=2.0, control=10.0):
    with re_mod._Conn() as conn:
        for i in range(n):
            conn.execute("""INSERT INTO rate_change_events (stay_date, room_type, changed_on, lead_days, weekday,
                season, bar_before, bar_after, steps, source, measured_at, treated_pickup, control_pickup,
                control_nights, effect_rooms) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                         (d(100 + i), "Deluxe Room", d(80 + i), lead, 0, season, "BAR7", f"BAR{7 + steps}",
                          steps, "snapshot", "x", control + effect, control, 5, effect))


def _cell(table, season, group):
    return next(c for c in table if c["season"] == season and c["leadGroup"] == group)


def test_learned_table_flags_insufficient_cells():
    _insert_measured(re_mod.MIN_CHANGES_PER_CELL - 1)
    cell = _cell(re_mod.learned_table(), "Normal", "8-30 days")
    assert cell["changes"] == re_mod.MIN_CHANGES_PER_CELL - 1
    assert cell["enoughData"] is False


def test_learned_table_reports_effect_per_cheaper_step_when_enough():
    _insert_measured(re_mod.MIN_CHANGES_PER_CELL, steps=2, effect=4.0, control=10.0)
    cell = _cell(re_mod.learned_table(), "Normal", "8-30 days")
    assert cell["enoughData"] is True
    assert cell["roomsPerCheaperStep"] == 2.0
    assert cell["pctPerCheaperStep"] == 20.0


def test_what_if_says_not_enough_data_yet(monkeypatch):
    _insert_measured(3)
    monkeypatch.setattr(re_mod, "_live_bars", lambda: {(d(20), "Deluxe Room"): "BAR7"})
    out = re_mod.what_if(d(20), d(20), "Deluxe Room", "BAR9")
    assert out["estimatedExtraRoomNights7d"] is None
    assert out["nights"][0]["reason"] == f"Not enough data yet (3 of {re_mod.MIN_CHANGES_PER_CELL} changes)"
    assert out["learningOnly"] is True


def test_what_if_estimates_only_with_enough_data(monkeypatch):
    _insert_measured(re_mod.MIN_CHANGES_PER_CELL, steps=1, effect=1.5)
    monkeypatch.setattr(re_mod, "_live_bars", lambda: {(d(20), "Deluxe Room"): "BAR7"})
    out = re_mod.what_if(d(20), d(20), "Deluxe Room", "BAR9")
    assert out["nights"][0]["estimate"] == 3.0
    assert out["estimatedExtraRoomNights7d"] == 3.0


def test_what_if_validates_input():
    with pytest.raises(ValueError):
        re_mod.what_if(d(1), d(2), "Deluxe Room", "cheap")
    with pytest.raises(ValueError):
        re_mod.what_if(d(1), d(2), "Suite", "BAR7")
    with pytest.raises(ValueError):
        re_mod.what_if(d(5), d(1), "Deluxe Room", "BAR7")


def test_capture_daily_never_raises_and_runs_once_per_day(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("log store down")
    monkeypatch.setattr(re_mod.bar_history, "parse_pending", boom)
    out = re_mod.capture_daily(TODAY)
    assert "error" in out
    assert "log store down" in re_mod.status()["lastCaptureError"]

    monkeypatch.setattr(re_mod.bar_history, "parse_pending", lambda *a, **k: [])
    monkeypatch.setattr(re_mod, "_live_bars", lambda: {})
    assert "error" not in re_mod.capture_daily(TODAY)
    assert re_mod.capture_daily(TODAY) == {"skipped": True}
    assert re_mod.status()["lastCaptureError"] is None


def test_scheduler_hook_swallows_failures(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("db locked")
    monkeypatch.setattr(re_mod, "_Conn", boom)
    assert re_mod.start_daily_capture_if_due(TODAY) is False


def test_live_pricing_code_never_imports_rate_elasticity():
    root = pathlib.Path(re_mod.__file__).resolve().parents[1]
    for rel in ("revenue/yield_engine.py", "integrations/dedge/bar_updater.py", "pipeline"):
        target = root / rel
        files = [target] if target.is_file() else list(target.rglob("*.py"))
        for f in files:
            assert "rate_elasticity" not in f.read_text(), f


def _client(perms):
    accounts_users.create_user({"username": "test-operator", "password": "correct-password-1", "permissions": perms})
    app = create_app()
    app.testing = True
    c = app.test_client()
    csrf = c.post("/api/auth/login", json={"username": "test-operator", "password": "correct-password-1"}).get_json()["csrf_token"]
    c.environ_base["HTTP_X_CSRF_TOKEN"] = csrf
    return c


def test_routes_require_permission():
    c = _client([])
    assert c.get("/api/forecast-beta/rate-elasticity").status_code == 403
    assert c.get("/api/forecast-beta/rate-elasticity/what-if").status_code == 403


def test_status_route_returns_learning_payload():
    c = _client(["view_forecast_beta"])
    body = c.get("/api/forecast-beta/rate-elasticity").get_json()
    assert body["status"] == "success" and body["learningOnly"] is True
    assert body["minChangesPerCell"] == re_mod.MIN_CHANGES_PER_CELL
    assert len(body["table"]) == len(re_mod.SEASONS) * len(re_mod.LEAD_GROUPS)


def test_what_if_route_validates_and_answers():
    c = _client(["view_forecast_beta"])
    assert c.get("/api/forecast-beta/rate-elasticity/what-if").status_code == 400
    resp = c.get(f"/api/forecast-beta/rate-elasticity/what-if?start={d(10)}&end={d(12)}"
                 "&roomType=Deluxe%20Room&targetBar=BAR8")
    assert resp.status_code == 200
    body = resp.get_json()
    assert len(body["nights"]) == 3 and body["estimatedExtraRoomNights7d"] is None
