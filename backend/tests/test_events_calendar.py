"""Events calendar: informational date tags with last-year series matching."""
import pytest

from app import create_app
from app.revenue import events_calendar as ev


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(ev, "get_data_path", lambda name: str(tmp_path / name))
    return tmp_path


def add(name, start, end=None, **kw):
    return ev.add_event({"name": name, "startDate": start, "endDate": end or start, **kw})


def test_add_update_delete_and_list_by_range():
    e = add("Nyepi 2027", "2027-03-08", category="religious", markets="ID, AU", series="Nyepi", note=" quiet day ")
    assert e["markets"] == ["ID", "AU"] and e["series"] == "nyepi" and e["note"] == "quiet day"
    add("Imlek 2027", "2027-02-06", category="holiday", series="imlek")
    assert [x["name"] for x in ev.list_events("2027-03-01", "2027-03-31")] == ["Nyepi 2027"]
    assert len(ev.list_events()) == 2
    updated = ev.update_event(e["id"], {"name": "Nyepi", "startDate": "2027-03-09", "category": "religious"})
    assert updated["startDate"] == updated["endDate"] == "2027-03-09" and updated["series"] is None
    assert ev.update_event(9999, {"name": "x", "startDate": "2027-01-01"}) is None
    assert ev.delete_event(e["id"]) and not ev.delete_event(e["id"])


@pytest.mark.parametrize("payload", [
    {"startDate": "2027-01-01"},                                   # no name
    {"name": "x", "startDate": "2027-01-05", "endDate": "2027-01-01"},
    {"name": "x", "startDate": "nope"},
    {"name": "x", "startDate": "2027-01-01", "category": "party"},
    {"name": "x", "startDate": "2027-01-01", "endDate": "2027-12-31"},  # too long
    {"name": "x", "startDate": "2027-01-01", "markets": ["A$U"]},
])
def test_invalid_events_are_rejected(payload):
    with pytest.raises(ev.ValidationError):
        ev.add_event(payload)


def test_moving_events_link_to_last_year_through_their_series():
    add("Ramadan 2026", "2026-02-18", "2026-03-19", category="religious", series="ramadan")
    add("Ramadan 2027", "2027-02-08", "2027-03-09", category="religious", series="ramadan")
    add("Bali Conference", "2027-02-10", "2027-02-12", category="event")
    tags = ev.events_by_date("2027-02-09", "2027-02-11")
    assert sorted(tags) == ["2027-02-09", "2027-02-10", "2027-02-11"]
    ramadan = next(t for t in tags["2027-02-10"] if t["series"] == "ramadan")
    assert ramadan["lastYear"] == {"name": "Ramadan 2026", "startDate": "2026-02-18", "endDate": "2026-03-19"}
    conf = next(t for t in tags["2027-02-10"] if t["name"] == "Bali Conference")
    assert conf["lastYear"] is None
    assert len(tags["2027-02-09"]) == 1


def test_series_without_last_year_entry_has_no_last_year():
    add("Imlek 2027", "2027-02-06", series="imlek")
    assert ev.events_by_date("2027-02-06", "2027-02-06")["2027-02-06"][0]["lastYear"] is None


def test_events_never_touch_the_season_calendar(tmp_path, monkeypatch):
    from app.revenue import season_calendar
    monkeypatch.setattr(season_calendar, "get_data_path", lambda name: str(tmp_path / name))
    before = season_calendar.list_periods()
    add("Nyepi 2027", "2027-03-08", category="religious")
    assert season_calendar.list_periods() == before


def test_routes(monkeypatch):
    monkeypatch.setenv("ALLOW_INSECURE_LOCAL_DEV", "1")
    monkeypatch.delenv("APP_SESSION_SECRET", raising=False)
    monkeypatch.setenv("APP_HOST", "127.0.0.1")
    app = create_app()
    app.testing = True
    client = app.test_client()
    r = client.post("/api/events", json={"name": "Nyepi 2027", "startDate": "2027-03-08", "category": "religious"})
    assert r.status_code == 200, r.get_json()
    assert client.get("/api/events").get_json()["events"][0]["name"] == "Nyepi 2027"
    tags = client.get("/api/events/by-date?start=2027-03-01&end=2027-03-31").get_json()["dates"]
    assert list(tags) == ["2027-03-08"]
    assert client.get("/api/events/by-date?start=2027-03-01").status_code == 400
    assert client.post("/api/events", json={"name": ""}).status_code == 400
    event_id = r.get_json()["event"]["id"]
    assert client.delete(f"/api/events/{event_id}").status_code == 200
    assert client.delete(f"/api/events/{event_id}").status_code == 404
