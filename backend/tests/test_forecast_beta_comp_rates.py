"""Phase 2: comp-set rates. The column mapping is reverse-engineered from a
real Lighthouse export (the-anvaya-beach-resort-bali_bookingdotcom_lowest_los1_2guests.xlsx) -
these tests build synthetic workbooks in that same shape (a "Rates" sheet,
metadata rows of varying count above a Day/Date header, one column per
hotel including our own). fetch_and_ingest() is tested against a fake IMAP
connection, not a real mailbox."""
import io
from datetime import date, datetime

import openpyxl
import pytest

from app.forecast_beta import comp_rates
from app.forecast_beta import db as beta_db

DEFAULT_TITLE = "Lowest rate - The Anvaya Beach Resort Bali \n LOS 1, Booking.com, IDR - Primary compset"


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(beta_db, "get_data_path", lambda name: str(tmp_path / name))
    for var in ("IMAP_HOST", "IMAP_USERNAME", "IMAP_PASSWORD", "SMTP_USERNAME", "SMTP_PASSWORD",
               "IMAP_LIGHTHOUSE_FOLDER"):
        monkeypatch.delenv(var, raising=False)
    return tmp_path


def _rates_workbook(hotel_names, data_rows, title=DEFAULT_TITLE, metadata_rows=3, sheet_name="Rates"):
    """Mimics the real "Rates" sheet: a title row, a variable number of
    other metadata rows, then the Day/Date/Market demand/<hotel...> header,
    then one row per stay date. data_rows: [(stay_date, market_demand,
    *rate_per_hotel), ...] in the same order as hotel_names."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet_name
    ws.append([None, None, None, None, None, title])
    for _ in range(metadata_rows - 1):
        ws.append([])
    ws.append([None, "Day", "Date", "Market demand", *hotel_names])
    for stay_date, demand, *rates in data_rows:
        ws.append([None, stay_date.strftime("%a"), stay_date, demand, *rates])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _other_sheet_workbook(sheet_name, headers, rows):
    """A workbook with no "Rates" sheet at all - e.g. only "Overview"."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet_name
    ws.append(list(headers))
    for row in rows:
        ws.append(list(row))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


HOTELS = (comp_rates.OUR_HOTEL_NAME, "Bali Dynasty Resort", "Hard Rock Hotel Bali")


def test_parse_report_reads_the_rates_sheet_one_row_per_hotel():
    data = _rates_workbook(HOTELS, [
        (date(2026, 12, 10), 0.44, 3_315_000, 2_386_748, 2_972_970),
    ])
    rows = comp_rates.parse_report(data, shop_date="2026-12-04")
    assert len(rows) == 3
    assert rows[0] == {
        "shop_date": "2026-12-04", "stay_date": "2026-12-10", "hotel": comp_rates.OUR_HOTEL_NAME,
        "rate": 3_315_000.0, "currency": "IDR", "meal_basis": None, "los": 1, "channel": "Booking.com",
    }
    assert {r["hotel"] for r in rows} == set(HOTELS)


def test_parse_report_skips_non_numeric_placeholder_cells():
    data = _rates_workbook(HOTELS, [
        (date(2026, 12, 10), 0.44, 3_315_000, "Sold out", "3rd Party only"),
        (date(2026, 12, 11), 0.40, "--", "LOS2", 2_000_000),
    ])
    rows = comp_rates.parse_report(data, shop_date="2026-12-04")
    # day 1: only our hotel had a number; day 2: only Hard Rock had a number
    assert len(rows) == 2
    by_date = {r["stay_date"]: r["hotel"] for r in rows}
    assert by_date["2026-12-10"] == comp_rates.OUR_HOTEL_NAME
    assert by_date["2026-12-11"] == "Hard Rock Hotel Bali"


def test_parse_report_defaults_shop_date_to_today_when_not_given():
    data = _rates_workbook(HOTELS, [(date(2026, 12, 10), 0.44, 3_315_000, 2_386_748, 2_972_970)])
    rows = comp_rates.parse_report(data)
    assert rows[0]["shop_date"] == date.today().isoformat()


def test_parse_report_tolerates_a_varying_number_of_metadata_rows_above_the_header():
    for metadata_rows in (1, 3, 5):
        data = _rates_workbook(HOTELS, [(date(2026, 12, 10), 0.44, 3_315_000, 2_386_748, 2_972_970)],
                               metadata_rows=metadata_rows)
        rows = comp_rates.parse_report(data, shop_date="2026-12-04")
        assert len(rows) == 3


def test_parse_report_extracts_los_channel_currency_from_the_title():
    data = _rates_workbook(HOTELS, [(date(2026, 12, 10), 0.44, 3_315_000, 2_386_748, 2_972_970)])
    rows = comp_rates.parse_report(data, shop_date="2026-12-04")
    assert rows[0]["los"] == 1
    assert rows[0]["channel"] == "Booking.com"
    assert rows[0]["currency"] == "IDR"


def test_parse_report_falls_back_gracefully_when_the_title_is_unrecognizable():
    data = _rates_workbook(HOTELS, [(date(2026, 12, 10), 0.44, 3_315_000, 2_386_748, 2_972_970)],
                           title="Some completely different report title")
    rows = comp_rates.parse_report(data, shop_date="2026-12-04")
    assert len(rows) == 3  # rates still parsed - metadata is best-effort, never blocking
    assert rows[0]["los"] is None
    assert rows[0]["channel"] is None
    assert rows[0]["currency"] == "IDR"  # the hardcoded fallback


def test_parse_report_raises_layout_error_without_a_rates_sheet():
    data = _other_sheet_workbook("Overview", ("Day", "Date", "Lowest own hotel"), [("Fri", date(2026, 12, 10), 1)])
    with pytest.raises(comp_rates.LayoutError):
        comp_rates.parse_report(data)


def test_parse_report_raises_layout_error_without_a_day_date_header():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Rates"
    ws.append(["Nothing", "Recognizable", "Here"])
    buf = io.BytesIO()
    wb.save(buf)
    with pytest.raises(comp_rates.LayoutError):
        comp_rates.parse_report(buf.getvalue())


def test_upsert_and_list_rates_round_trip_and_upsert_replaces():
    rows = comp_rates.parse_report(
        _rates_workbook(HOTELS, [(date(2026, 12, 10), 0.44, 3_315_000, 2_386_748, 2_972_970)]),
        shop_date="2026-12-04")
    comp_rates.upsert_rates(rows)
    stored = comp_rates.list_rates("2026-12-10", "2026-12-10", hotel="Bali Dynasty Resort")
    assert len(stored) == 1
    assert stored[0]["rate"] == 2_386_748

    rows = [r for r in rows if r["hotel"] == "Bali Dynasty Resort"]
    rows[0]["rate"] = 2_500_000
    comp_rates.upsert_rates(rows)
    stored = comp_rates.list_rates("2026-12-10", "2026-12-10", hotel="Bali Dynasty Resort")
    assert len(stored) == 1
    assert stored[0]["rate"] == 2_500_000


def test_rate_card_round_trip():
    assert comp_rates.get_rate_card_map() == {}
    comp_rates.set_rate_card_entry("Deluxe Room", "BAR3", 2_500_000)
    assert comp_rates.get_rate_card_map() == {("Deluxe Room", "BAR3"): 2_500_000}
    comp_rates.set_rate_card_entry("Deluxe Room", "BAR3", 2_600_000)  # update, not a second row
    assert comp_rates.get_rate_card_map() == {("Deluxe Room", "BAR3"): 2_600_000}
    assert len(comp_rates.list_rate_card()) == 1


def test_comp_gap_is_none_when_rate_card_or_comp_rates_are_missing():
    gap = comp_rates.comp_gap_for_date("2026-12-10", "Deluxe Room", "BAR3")
    assert gap["ourRate"] is None
    assert gap["compAvg"] is None
    assert gap["gapVsAvgPct"] is None

    comp_rates.set_rate_card_entry("Deluxe Room", "BAR3", 2_500_000)
    gap = comp_rates.comp_gap_for_date("2026-12-10", "Deluxe Room", "BAR3")
    assert gap["ourRate"] == 2_500_000
    assert gap["compAvg"] is None  # still no comp rows for this date


def test_comp_gap_excludes_our_own_hotel_from_the_comp_set():
    comp_rates.set_rate_card_entry("Deluxe Room", "BAR3", 2_200_000)
    comp_rates.upsert_rates(comp_rates.parse_report(
        _rates_workbook(HOTELS, [(date(2026, 12, 10), 0.44, 9_999_999, 2_000_000, 1_800_000)]),
        shop_date="2026-12-04"))
    gap = comp_rates.comp_gap_for_date("2026-12-10", "Deluxe Room", "BAR3")
    # our own 9,999,999 row must not pull the comp-set average toward itself
    assert gap["compCount"] == 2
    assert gap["compAvg"] == pytest.approx(1_900_000)
    assert gap["compMin"] == 1_800_000
    assert gap["gapVsAvgPct"] == pytest.approx((2_200_000 / 1_900_000 - 1) * 100)
    assert gap["gapVsMinPct"] == pytest.approx((2_200_000 / 1_800_000 - 1) * 100)


def test_ingest_config_is_none_without_imap_settings():
    assert comp_rates.ingest_config() is None


def test_ingest_config_defaults_and_overrides_the_folder(monkeypatch):
    monkeypatch.setenv("IMAP_HOST", "imap.example.com")
    monkeypatch.setenv("IMAP_USERNAME", "ops@example.com")
    monkeypatch.setenv("IMAP_PASSWORD", "secret")
    cfg = comp_rates.ingest_config()
    assert cfg["folder"] == "Lighthouse"
    monkeypatch.setenv("IMAP_LIGHTHOUSE_FOLDER", "Rate Shopping")
    assert comp_rates.ingest_config()["folder"] == "Rate Shopping"


def test_fetch_and_ingest_reports_not_configured_without_imap():
    result = comp_rates.fetch_and_ingest()
    assert result == {"configured": False, "messages": 0, "rows": 0, "errors": []}


class _FakeImapConn:
    """Minimal stand-in for imaplib's connection, scripted with canned
    select/search/fetch responses - no real mailbox involved."""

    def __init__(self, messages):
        self.messages = messages  # {msg_id_bytes: raw_rfc822_bytes}
        self.seen = []
        self.selected = None

    def select(self, folder):
        self.selected = folder
        return "OK", [b""]

    def search(self, _charset, _criteria):
        return "OK", [b" ".join(self.messages.keys())]

    def fetch(self, msg_id, _parts):
        if msg_id not in self.messages:
            return "NO", [None]
        return "OK", [(msg_id, self.messages[msg_id])]

    def store(self, msg_id, _flag_op, _flags):
        self.seen.append(msg_id)
        return "OK", [b""]


def _email_with_xlsx(filename, file_bytes, date_header=None):
    from email.message import EmailMessage
    from email.utils import formatdate
    msg = EmailMessage()
    msg["Subject"] = "Lighthouse rate report"
    msg["From"] = "lighthouse@example.com"
    msg["To"] = "ops@example.com"
    msg["Date"] = date_header or formatdate(localtime=True)
    msg.set_content("See attached.")
    msg.add_attachment(file_bytes, maintype="application",
                      subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet", filename=filename)
    return msg.as_bytes()


def test_fetch_and_ingest_parses_attachment_marks_seen_and_uses_the_email_date(monkeypatch):
    monkeypatch.setenv("IMAP_HOST", "imap.example.com")
    monkeypatch.setenv("IMAP_USERNAME", "ops@example.com")
    monkeypatch.setenv("IMAP_PASSWORD", "secret")
    good = _rates_workbook(HOTELS, [(date(2026, 12, 10), 0.44, 3_315_000, 2_386_748, 2_972_970)])
    fake = _FakeImapConn({b"1": _email_with_xlsx("report.xlsx", good, date_header="Fri, 04 Dec 2026 10:22:00 +0800")})
    monkeypatch.setattr(comp_rates, "_open_imap", lambda cfg: fake)
    monkeypatch.setattr(comp_rates, "_close_imap", lambda conn: None)

    result = comp_rates.fetch_and_ingest()
    assert result == {"configured": True, "messages": 1, "rows": 3, "errors": []}
    assert fake.seen == [b"1"]
    stored = comp_rates.list_rates("2026-12-10", "2026-12-10")
    assert all(r["shop_date"] == "2026-12-04" for r in stored)
    history = comp_rates.ingest_history()
    assert history[0]["rows"] == 3
    assert history[0]["error"] is None


def test_fetch_and_ingest_does_not_mark_seen_on_a_layout_error(monkeypatch):
    monkeypatch.setenv("IMAP_HOST", "imap.example.com")
    monkeypatch.setenv("IMAP_USERNAME", "ops@example.com")
    monkeypatch.setenv("IMAP_PASSWORD", "secret")
    bad = _other_sheet_workbook("Overview", ("Totally", "Different"), [("a", "b")])
    fake = _FakeImapConn({b"1": _email_with_xlsx("report.xlsx", bad)})
    monkeypatch.setattr(comp_rates, "_open_imap", lambda cfg: fake)
    monkeypatch.setattr(comp_rates, "_close_imap", lambda conn: None)

    result = comp_rates.fetch_and_ingest()
    assert result["messages"] == 1
    assert result["rows"] == 0
    assert len(result["errors"]) == 1
    assert fake.seen == []  # retried on the next run, not silently skipped
    history = comp_rates.ingest_history()
    assert history[0]["error"] is not None
