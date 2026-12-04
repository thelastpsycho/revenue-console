"""Phase 1 dataset builder: pickup/OTB figures must agree with
booking_events' own as-of reconstruction (same source pace/pickup use), and
the room-type label must be translated to the PMS type_id code booking_events
actually filters on."""
from datetime import date

import pytest

from app.forecast_beta import dataset as ds
from app.revenue import booking_events as be
from app.revenue import season_calendar as sc

TODAY = date(2026, 10, 20)


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(be, "get_data_path", lambda name: str(tmp_path / name))
    monkeypatch.setattr(sc, "get_data_path", lambda name: str(tmp_path / name))
    monkeypatch.setattr(be, "_today", lambda: TODAY)
    monkeypatch.setattr(be, "_company_backfill_attempted", False)
    return tmp_path


def api_row(rid, booked, arrival, departure, status="D", type_id="DLT", rate=1_000_000.0,
            group_id=None, group_description=None):
    return {
        "ReservationId": rid, "FolioId": rid * 10, "IsMasterFolio": True,
        "ReservationDate": f"{booked}T00:00:00", "ArrivalDate": f"{arrival}T00:00:00",
        "DepartureDate": f"{departure}T00:00:00",
        "Nights": (date.fromisoformat(departure) - date.fromisoformat(arrival)).days,
        "ReservationStatus": status, "TypeId": type_id, "RateType": "BAR", "MarketId": 8,
        "MarketDescription": "Online", "CompanyId": None, "CompanyName": None,
        "GroupId": group_id, "GroupDescription": group_description,
        "NationalityId": None, "NationalityDescription": None,
        "RoomRate": rate, "Currency": "IDR", "TimeZone": 8,
        "UpdatedDate": f"{booked}T03:00:00.0000000+00:00",
    }


def test_room_type_label_is_translated_to_pms_type_code():
    be.upsert([api_row(1, "2026-09-01", "2026-10-05", "2026-10-06", type_id="DLT")])
    rooms = ds._rooms("2026-10-05", "2026-10-20", room_type="Deluxe Room")
    assert rooms == 1
    # the bed-configuration variant canonicalizes to the same code too
    be.upsert([api_row(2, "2026-09-01", "2026-10-05", "2026-10-06", type_id="DLK")])
    assert ds._rooms("2026-10-05", "2026-10-20", room_type="Deluxe Room") == 2
    # a Premiere booking must not show up under the Deluxe Room code
    assert ds._rooms("2026-10-05", "2026-10-20", room_type="Premiere Room") == 0


def test_build_row_computes_otb_pickup_and_final_for_a_resolved_stay_date():
    # Booked well in advance, still on the books at every lead - final should
    # equal OTB at lead 0 since nothing changes after that.
    be.upsert([api_row(1, "2026-08-01", "2026-10-05", "2026-10-06", type_id="DLT")])
    periods = sc.build_lookup()
    coverage = be.status()["coverageFrom"]
    history = be.version_history()

    row = ds.build_row("2026-10-05", 0, "Deluxe Room", periods, coverage, history, TODAY)
    assert row["otb"] == 1
    assert row["finalRooms"] == 1
    assert row["pickup"] == 0
    assert row["stayDate"] == "2026-10-05"
    assert row["leadBucket"] == 0


def test_build_row_returns_none_when_lead_is_in_the_future():
    periods = sc.build_lookup()
    coverage = be.status()["coverageFrom"]
    history = be.version_history()
    # Stay date 2026-10-25 at lead 180 means as_of is far in the past relative
    # to the stay date, but still in the future relative to "today" only when
    # the stay itself is in the future - use a stay date past TODAY at lead 0.
    row = ds.build_row("2026-10-25", 0, "Deluxe Room", periods, coverage, history, TODAY)
    assert row is None


def test_build_row_captures_pickup_between_lead_and_final():
    # Booked 3 days before arrival - at lead 14 there is no booking yet (OTB 0),
    # at lead 0 (day of arrival) it's on the books, so pickup = 1.
    be.upsert([api_row(1, "2026-10-02", "2026-10-05", "2026-10-06", type_id="DLT")])
    periods = sc.build_lookup()
    coverage = be.status()["coverageFrom"]
    history = be.version_history()

    row_far = ds.build_row("2026-10-05", 14, "Deluxe Room", periods, coverage, history, TODAY)
    row_near = ds.build_row("2026-10-05", 0, "Deluxe Room", periods, coverage, history, TODAY)
    assert row_far["otb"] == 0
    assert row_near["otb"] == 1
    assert row_near["pickup"] == 0  # measured from its own lead's OTB, not row_far's
    assert row_near["finalRooms"] == 1


def test_build_training_rows_spans_the_requested_window_and_lead_buckets():
    be.upsert([api_row(1, "2026-08-01", "2026-10-05", "2026-10-06", type_id="DLT")])
    rows = ds.build_training_rows("Deluxe Room", start_date="2026-10-04", end_date="2026-10-05",
                                  lead_buckets=(0, 7))
    stay_leads = {(r["stayDate"], r["leadBucket"]) for r in rows}
    assert stay_leads == {("2026-10-04", 0), ("2026-10-04", 7), ("2026-10-05", 0), ("2026-10-05", 7)}


def test_group_share_reflects_group_block_bookings():
    be.upsert([
        api_row(1, "2026-08-01", "2026-10-05", "2026-10-06", type_id="DLT",
               group_id=5, group_description="ACME Conference"),
        api_row(2, "2026-08-01", "2026-10-05", "2026-10-06", type_id="DLT"),
    ])
    periods = sc.build_lookup()
    coverage = be.status()["coverageFrom"]
    history = be.version_history()
    row = ds.build_row("2026-10-05", 0, "Deluxe Room", periods, coverage, history, TODAY)
    assert row["otb"] == 2
    assert row["groupShare"] == pytest.approx(0.5)
