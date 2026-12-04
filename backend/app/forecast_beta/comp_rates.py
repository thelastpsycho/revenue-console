"""Phase 2: comp-set rates from a daily Lighthouse Excel report, read from
an IMAP mailbox folder a mail rule filters the report into.

Column mapping below is reverse-engineered from a real export
(the-anvaya-beach-resort-bali_bookingdotcom_lowest_los1_2guests.xlsx, 2026-12-04),
not the plan's hypothetical flat table:

- The workbook has five sheets (Overview, Rates, vs. Yesterday, vs. 3 days
  ago, vs. 7 days ago). Only "Rates" is parsed - it has one row per stay
  date and one column per hotel (including our own, kept for reference but
  excluded from the comp-set average/min - see comp_gap_for_date).
- A few metadata rows (title, "Updated" timestamp, guest count) sit above
  the real header row, and their count isn't fixed - the header row is
  found by scanning for "Day"/"Date" in columns B/C rather than by a fixed
  row index.
- Unavailable cells show up as "Sold out", "3rd Party only", "--", or even
  "LOS2" (lowest rate found requires a 2-night minimum stay, not the LOS 1
  requested) - rather than enumerate every placeholder string Lighthouse
  might use, any non-numeric cell is simply skipped.
- LOS/channel/currency come from the sheet's free-text title (e.g.
  "Lowest rate - The Anvaya Beach Resort Bali \\n LOS 1, Booking.com, IDR -
  Primary compset"), best-effort - a changed title loses that metadata, not
  the rates themselves.
- meal_basis is always None: this report shops the lowest rate at ANY board
  basis, not a locked one. The plan calls for locking meal basis so our BAR
  (priced at one fixed basis) compares like-for-like; this particular report
  doesn't do that, so comp_gap_for_date's numbers should be read as "lowest
  available rate, whatever meal plan that happens to be" rather than a
  precise apples-to-apples gap, until/unless a differently-configured
  report is set up.

The structural checks (the "Rates" sheet and its Day/Date header existing)
still raise LayoutError and refuse to guess, per the plan - only the
free-text title parsing is deliberately lenient, since that's metadata, not
data integrity.

IMAP connection settings are shared with stop_sale/mailer.py's imap_config()
(IMAP_HOST/PORT/SECURITY/USERNAME/PASSWORD) - this is normally the same
mailbox the stop-sale Sent-folder copy already uses. IMAP_LIGHTHOUSE_FOLDER
is the one new env var: the folder a mail rule filters the Lighthouse report
into (default "Lighthouse").
"""

import email
import io
import os
import re
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime

from openpyxl import load_workbook

from ..stop_sale.mailer import _close_imap, _open_imap
from ..stop_sale.mailer import imap_config as _mailbox_config
from . import db as beta_db

LIGHTHOUSE_FOLDER_ENV = "IMAP_LIGHTHOUSE_FOLDER"
DEFAULT_FOLDER = "Lighthouse"

RATES_SHEET_NAME = "Rates"
# The vendor's exact label for our own hotel's column in the Rates sheet -
# kept in storage (useful on its own: "what does the rate shopper see as our
# price"), but excluded from the comp-set average/min in comp_gap_for_date.
OUR_HOTEL_NAME = "The Anvaya Beach Resort Bali"
# Non-hotel columns the Rates sheet carries alongside the per-hotel rates.
_NON_HOTEL_COLUMN_LABELS = {"market demand"}
_TITLE_LOS_RE = re.compile(r"\bLOS\s*(\d+)", re.IGNORECASE)
_TITLE_CURRENCY_RE = re.compile(r"\b([A-Z]{3})\b")


class LayoutError(ValueError):
    """The "Rates" sheet or its header row is missing - something changed
    structurally, not just cosmetically. Never guessed at a new layout; the
    caller is expected to surface this, not swallow it."""


def ingest_config():
    """Mailbox + folder to read Lighthouse reports from, or None if IMAP
    isn't configured at all (same optionality as stop_sale's Sent-folder copy)."""
    cfg = _mailbox_config()
    if cfg is None:
        return None
    return {**cfg, "folder": os.environ.get(LIGHTHOUSE_FOLDER_ENV, "").strip() or DEFAULT_FOLDER}


def _as_iso_date(value):
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()[:10]
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _is_numeric_rate(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _find_rates_sheet(workbook):
    for name in workbook.sheetnames:
        if name.strip().lower() == RATES_SHEET_NAME.lower():
            return workbook[name]
    return None


def _find_title(rows, max_scan_rows=4):
    """The free-text title cell (e.g. "Lowest rate - ... LOS 1, Booking.com,
    IDR - Primary compset") - its column position varies between sheets, so
    this scans for any cell mentioning "LOS" rather than a fixed index."""
    for row in rows[:max_scan_rows]:
        for cell in row:
            if isinstance(cell, str) and "los" in cell.lower():
                return cell
    return None


def _parse_title(title_text):
    """Best-effort LOS/channel/currency from the report's title. Metadata
    only - a wording change here must never block ingesting that day's
    actual rates, so this always returns (possibly all-None), never raises."""
    if not title_text:
        return {"los": None, "channel": None, "currency": None}
    los_match = _TITLE_LOS_RE.search(title_text)
    los = int(los_match.group(1)) if los_match else None
    # The segment after "LOS n," typically reads "<channel>, <CUR> - ...".
    tail = title_text.split(",", 1)[1] if "," in title_text else ""
    parts = [p.strip() for p in tail.split(",") if p.strip()]
    channel = parts[0] if parts else None
    currency = None
    if len(parts) > 1:
        currency_match = _TITLE_CURRENCY_RE.match(parts[1])
        if currency_match:
            currency = currency_match.group(1)
    return {"los": los, "channel": channel, "currency": currency}


def _find_header_row(rows):
    """(row_index, header_row) of the first row whose columns B/C read
    "Day"/"Date" - the metadata rows above it vary in count between reports."""
    for i, row in enumerate(rows):
        if len(row) > 2 and row[1] == "Day" and row[2] == "Date":
            return i, row
    return None, None


def parse_report(file_bytes, shop_date=None):
    """[{shop_date, stay_date, hotel, rate, currency, meal_basis, los,
    channel}, ...] from the Lighthouse "Rates" sheet: one row per (stay
    date, hotel) that has a numeric rate that day - "Sold out"/"3rd Party
    only"/"--"/"LOS2"/etc. cells are skipped, not stored as zero or guessed
    at. shop_date defaults to today (UTC) if not given; fetch_and_ingest()
    passes the email's own Date header instead, since the sheet's "Updated"
    cell has no year and is ambiguous to parse reliably.

    Raises LayoutError if the "Rates" sheet or its Day/Date header row is
    missing. LOS/channel/currency parsing from the title is best-effort and
    never raises - see module docstring."""
    shop_date = shop_date or date.today().isoformat()
    workbook = load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
    sheet = _find_rates_sheet(workbook)
    if sheet is None:
        raise LayoutError(f'No "{RATES_SHEET_NAME}" sheet found - sheets present: {workbook.sheetnames}')
    rows = list(sheet.iter_rows(values_only=True))

    header_index, header_row = _find_header_row(rows)
    if header_index is None:
        raise LayoutError('Could not find the "Day"/"Date" header row in the Rates sheet')
    hotel_columns = [
        (i, label.strip()) for i, label in enumerate(header_row)
        if i > 2 and isinstance(label, str) and label.strip()
        and label.strip().lower() not in _NON_HOTEL_COLUMN_LABELS
    ]
    if not hotel_columns:
        raise LayoutError("No hotel columns found after the Day/Date/Market demand columns")

    meta = _parse_title(_find_title(rows[:header_index]))

    parsed = []
    for row in rows[header_index + 1:]:
        if len(row) < 3 or row[2] is None:
            continue
        stay_date = _as_iso_date(row[2])
        if not stay_date:
            continue
        for col_index, hotel in hotel_columns:
            value = row[col_index] if col_index < len(row) else None
            if not _is_numeric_rate(value):
                continue
            parsed.append({
                "shop_date": shop_date, "stay_date": stay_date, "hotel": hotel,
                "rate": float(value), "currency": meta["currency"] or "IDR",
                "meal_basis": None, "los": meta["los"], "channel": meta["channel"],
            })
    return parsed


def upsert_rates(rows):
    with beta_db.db() as conn:
        for r in rows:
            conn.execute("""
                INSERT INTO comp_rates (shop_date, stay_date, hotel, rate, currency, meal_basis, los, channel)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(shop_date, stay_date, hotel, channel) DO UPDATE SET
                    rate = excluded.rate, currency = excluded.currency,
                    meal_basis = excluded.meal_basis, los = excluded.los
            """, (r["shop_date"], r["stay_date"], r["hotel"], float(r["rate"]), r.get("currency") or "IDR",
                  r.get("meal_basis"), r.get("los"), r.get("channel")))
    return len(rows)


def _shop_date_from_email(msg):
    """The email's own Date header, as the shop date - the sheet's "Updated"
    cell (e.g. "04/12 10:22") has no year and is ambiguous day/month order,
    so it's not used. Falls back to today if the header is missing/unparseable."""
    try:
        return parsedate_to_datetime(msg.get("Date")).date().isoformat()
    except (TypeError, ValueError):
        return date.today().isoformat()


def _attachments_from_message(msg):
    attachments = []
    for part in msg.walk():
        filename = part.get_filename()
        if filename and filename.lower().endswith((".xlsx", ".xlsm")):
            payload = part.get_payload(decode=True)
            if payload:
                attachments.append((filename, payload))
    return attachments


def _record_ingest(filename, rows, error):
    with beta_db.db() as conn:
        conn.execute("INSERT INTO comp_rates_ingest_log (filename, fetched_at, rows, error) VALUES (?, ?, ?, ?)",
                     (filename, datetime.now(timezone.utc).isoformat(timespec="seconds"), rows, error))


def fetch_and_ingest():
    """Reads every UNSEEN message in the configured Lighthouse folder,
    parses its .xlsx attachment(s) and upserts into comp_rates. A message is
    marked \\Seen only once every attachment in it parsed and stored
    successfully, so a layout mismatch can be fixed and retried on the next
    run instead of silently losing that day's report."""
    cfg = ingest_config()
    if cfg is None:
        return {"configured": False, "messages": 0, "rows": 0, "errors": []}

    conn = _open_imap(cfg)
    result = {"configured": True, "messages": 0, "rows": 0, "errors": []}
    try:
        typ, _resp = conn.select(cfg["folder"])
        if typ != "OK":
            result["errors"].append(f"Could not open IMAP folder {cfg['folder']!r}")
            return result
        typ, data = conn.search(None, "UNSEEN")
        if typ != "OK":
            result["errors"].append("IMAP search failed")
            return result
        for msg_id in data[0].split():
            typ, msg_data = conn.fetch(msg_id, "(RFC822)")
            if typ != "OK" or not msg_data or not msg_data[0]:
                result["errors"].append(f"Could not fetch message {msg_id!r}")
                continue
            msg = email.message_from_bytes(msg_data[0][1])
            attachments = _attachments_from_message(msg)
            if not attachments:
                continue
            shop_date = _shop_date_from_email(msg)
            result["messages"] += 1
            every_attachment_ok = True
            for filename, payload in attachments:
                try:
                    rows = parse_report(payload, shop_date=shop_date)
                    upsert_rates(rows)
                    result["rows"] += len(rows)
                    _record_ingest(filename, len(rows), None)
                except LayoutError as exc:
                    every_attachment_ok = False
                    result["errors"].append(f"{filename}: {exc}")
                    _record_ingest(filename, 0, str(exc))
            if every_attachment_ok:
                conn.store(msg_id, "+FLAGS", "\\Seen")
    finally:
        _close_imap(conn)
    return result


def list_rates(start_date=None, end_date=None, hotel=None):
    query = "SELECT * FROM comp_rates WHERE 1=1"
    params = []
    if start_date:
        query += " AND stay_date >= ?"
        params.append(start_date)
    if end_date:
        query += " AND stay_date <= ?"
        params.append(end_date)
    if hotel:
        query += " AND hotel = ?"
        params.append(hotel)
    query += " ORDER BY stay_date, shop_date DESC"
    with beta_db.db() as conn:
        rows = conn.execute(query, params).fetchall()
    return [dict(r) for r in rows]


def ingest_history(limit=20):
    with beta_db.db() as conn:
        rows = conn.execute(
            "SELECT * FROM comp_rates_ingest_log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


# --------------------------------------------------------------- rate card

def list_rate_card():
    with beta_db.db() as conn:
        rows = conn.execute("SELECT * FROM bar_rate_card ORDER BY room_type, bar_level").fetchall()
    return [dict(r) for r in rows]


def get_rate_card_map():
    return {(r["room_type"], r["bar_level"]): r["rate"] for r in list_rate_card()}


def set_rate_card_entry(room_type, bar_level, rate, currency="IDR"):
    with beta_db.db() as conn:
        conn.execute("""
            INSERT INTO bar_rate_card (room_type, bar_level, rate, currency, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(room_type, bar_level) DO UPDATE SET
                rate = excluded.rate, currency = excluded.currency, updated_at = excluded.updated_at
        """, (room_type, bar_level, float(rate), currency, datetime.now(timezone.utc).isoformat(timespec="seconds")))


# ----------------------------------------------------------------- the gap

def comp_gap_for_date(stay_date, room_type, our_bar_level, shop_date=None):
    """{ourRate, compAvg, compMin, gapVsAvgPct, gapVsMinPct} for one stay
    date - None fields whenever the rate card or comp_rates has nothing to
    compare yet, rather than inventing a number. Our own hotel's column in
    the Rates sheet (OUR_HOTEL_NAME) is excluded from the comp-set average/
    min - comparing ourselves to ourselves isn't a gap."""
    our_rate = get_rate_card_map().get((room_type, our_bar_level))
    comps = [r for r in list_rates(stay_date, stay_date) if r["hotel"] != OUR_HOTEL_NAME]
    if shop_date:
        comps = [r for r in comps if r["shop_date"] == shop_date]
    comp_values = [r["rate"] for r in comps]
    comp_avg = sum(comp_values) / len(comp_values) if comp_values else None
    comp_min = min(comp_values) if comp_values else None
    gap_vs_avg = ((our_rate / comp_avg) - 1) * 100 if our_rate and comp_avg else None
    gap_vs_min = ((our_rate / comp_min) - 1) * 100 if our_rate and comp_min else None
    return {
        "stayDate": stay_date, "roomType": room_type, "ourBarLevel": our_bar_level,
        "ourRate": our_rate, "compAvg": comp_avg, "compMin": comp_min, "compCount": len(comp_values),
        "gapVsAvgPct": gap_vs_avg, "gapVsMinPct": gap_vs_min,
    }
