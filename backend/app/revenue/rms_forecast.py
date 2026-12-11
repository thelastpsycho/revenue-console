"""PMS forecast sections with a persistent stale-while-refresh cache.

Endpoint behaviour confirmed by live probes (2026-10-11, revised 2026-10-15):
- ReportForecastOccupancy was earlier assumed capped at 7 days per call
  (true for the `Days` param), but the PMS UI's own "Forecast Occupancy"
  report instead calls it with a `TrxDate`/`TrxDate2` date-range pair, which
  returns the whole range in one request - timed live at 396 days in 20s.
  No chunking needed; see `_post_range`.
- ReportForecastOccupancyMarketSegment honours `Days` up to a server-side
  cap of 100 - confirmed live 2026-10-15: `Days=200` and `Days=366` both
  silently returned the same 100 unique dates as `Days=100`. No TrxDate2
  range support found (unlike ReportForecastOccupancy), but 100-day chunks
  still cut a typical 90-day load from ~7 sequential calls to 1 (~10s vs the
  ~44s the old 14-day chunking took).
- ReportExpectedRoomOccupied ignores `Days` entirely, but takes a separate
  `Mode` param - a string day-count ("7"/"20"/"30"...), not the enum/bool
  it looks like - that sets the window directly: floored at 7, clamped at
  30 (Mode "31"/"60"/"90" all return the same 30-day window). Found by
  watching the PMS UI's own "Allotment - Forecast" report call the sibling
  endpoint the same way. One row per room type, "MM-DD" columns plus
  NoOfRooms (that type's room count). It builds a server-side temp table
  named by hotel + timestamp, so concurrent calls collide ("Invalid object
  name 'xtempRoomAvail_...'") - chunks are fetched one after another, but
  30-day chunks means ~4x fewer of them than the old 7-day-only approach.

Room revenue only - no F&B/outlet fields are returned.
"""

from datetime import date, timedelta

from ..integrations.pms.api_client import PMSApiClient
from ..integrations.pms.fast_allotment_updater import LABEL_BY_CHECKBOX_VALUE, TYPE_ID_ALIASES
from . import booking_events as be

# Every raw PMS room-type code these forecast endpoints can return: the 13
# representative codes allotment pushes to, plus the bed-configuration
# variants TYPE_ID_ALIASES folds into them (e.g. PRTG -> PRKG). Needed to
# tell a room-type field apart from the other numeric columns these rows
# carry (ExtraBed, TotalRoom, RoomAvailable, Occupancy...).
_ROOM_TYPE_CODES = set(LABEL_BY_CHECKBOX_VALUE) | set(TYPE_ID_ALIASES)


def _canonicalize_counts(values):
    """Fold bed-configuration variants into their representative online room
    type, summing counts - matching pms_processor.py's physical-inventory
    grouping (DLK+DLT -> Deluxe, PRKG+PRKP+PRTG+PRTP -> Premiere, ...).
    Non-room-type fields pass through unchanged."""
    out = {}
    for k, v in values.items():
        if k in _ROOM_TYPE_CODES:
            canon = TYPE_ID_ALIASES.get(k, k)
            out[canon] = out.get(canon, 0) + (v or 0)
        else:
            out[k] = v
    return out


# ReportExpectedRoomOccupied's Mode window, clamped server-side at 30 days.
ROOM_CHUNK = 30
# ReportForecastOccupancyMarketSegment's own server-side cap (see module
# docstring) - a 90-day load now takes 1 chunk instead of 7.
SEGMENT_CHUNK = 100
# 366 covers a full rolling 12-month window (worst case a leap Feb). "hotel"
# is one range call regardless of length; "segments" chunks every 100 days
# (still slow per-chunk, ~10s each); "roomTypes" chunks every 30 days and
# stays the slowest of the three - avoid requesting it over a wide range.
MAX_DAYS = 366


def _starts(start, days, chunk):
    return [start + timedelta(days=i) for i in range(0, days, chunk)]


def _post(client, name, trx_date, days):
    return client._api_post(name, {"TrxDate": trx_date.isoformat(), "Days": days,
                                   "HotelId": client.hotel_id, "UserId": client.user_id})


def _post_range(client, name, start, end):
    return client._api_post(name, {"TrxDate": start.isoformat(), "TrxDate2": end.isoformat(),
                                   "HotelId": client.hotel_id, "UserId": client.user_id})


def _post_room_types(client, trx_date):
    # Always ask for the full 30-day window - the overhang beyond `days`
    # (from the last chunk, or Mode's own 7-day floor) is trimmed by
    # fetch_section's date filter, same as the other endpoints' chunks.
    return client._api_post("ReportExpectedRoomOccupied", {"TrxDate": trx_date.isoformat(), "Mode": str(ROOM_CHUNK),
                                                            "HotelId": client.hotel_id, "UserId": client.user_id})


def _hotel(rows):
    return [{
        "date": r["TrxDate"][:10],
        "roomsSold": r.get("RoomUsed"),
        "roomCount": r.get("RoomCount"),
        "occupancy": r.get("Occupancy"),
        "revenue": r.get("RoomRevenue"),
        "adr": r.get("AverageRoomRate"),
        "complimentary": r.get("Complimentary"),
        "houseUse": r.get("HouseUse"),
        "lastYear": r.get("LastYearTransient"),
    } for r in rows]


def _segments(rows):
    return [{
        "date": r["TrxDate"][:10],
        "marketId": r.get("MarketId"),
        "market": r.get("MarketDescription"),
        "rooms": r.get("OnhandReservation"),
        "complimentary": r.get("OnhandCompliment"),
        "houseUse": r.get("OnhandHouseUse"),
        "revenue": r.get("OnhandRevenue"),
    } for r in rows]


def _room_types(rows):
    """Unpivots the "MM-DD" columns back to full dates using each row's own
    StartDate/EndDate (so a chunk spanning New Year resolves correctly, and
    the row's actual span is used rather than an assumed chunk size).

    The PMS reports one row per raw bed-configuration code (TypeId), not per
    online-sellable room type - canonicalized and summed per (date, type) the
    same way _canonicalize_counts does for availability, or a date with both
    PRKG and PRTG rows would show as two separate "Premiere" entries."""
    merged = {}
    for r in rows:
        type_id = TYPE_ID_ALIASES.get(r["TypeId"], r["TypeId"])
        start = date.fromisoformat(r["StartDate"][:10])
        end = date.fromisoformat(r["EndDate"][:10])
        for i in range((end - start).days + 1):
            d = start + timedelta(days=i)
            key = f"{d:%m-%d}"
            if key not in r:
                continue
            entry = merged.setdefault((d.isoformat(), type_id),
                                       {"date": d.isoformat(), "typeId": type_id, "rooms": 0, "roomCount": 0})
            entry["rooms"] += r[key] or 0
            entry["roomCount"] += r.get("NoOfRooms") or 0
    return list(merged.values())


def _ota_rows(rows):
    """Per-OTA/online-channel MTD/YTD production, with built-in YoY (StatisticOnlineTravelAgentDistribution)."""
    return [{
        "companyId": r.get("CompanyId"), "company": r.get("CompanyName"),
        "roomsMtd": r.get("RoomNightsMtd"), "revenueMtd": r.get("RevenueMtd"), "adrMtd": r.get("AverageRoomRateMtd"),
        "roomsYtd": r.get("RoomNightsYtd"), "revenueYtd": r.get("RevenueYtd"), "adrYtd": r.get("AverageRoomRateYtd"),
        "roomsMtdLy": r.get("RoomNightsMtdLy"), "revenueMtdLy": r.get("RevenueMtdLy"),
        "roomsYtdLy": r.get("RoomNightsYtdLy"), "revenueYtdLy": r.get("RevenueYtdLy"),
    } for r in rows]


def _source_rows(rows):
    """Reservation-source (Email, Phone, Walk-in, ...) Today/MTD/YTD production (StatisticSourceOfReservation)."""
    return [{
        "id": r.get("Id"), "description": r.get("Description"),
        "rooms": r.get("RoomNights"), "revenue": r.get("RoomRevenue"),
        "roomsMtd": r.get("RoomNightsMtd"), "revenueMtd": r.get("RoomRevenueMtd"),
        "roomsYtd": r.get("RoomNightsYtd"), "revenueYtd": r.get("RoomRevenueYtd"),
    } for r in rows]


def _segment_rows(rows):
    """Market-segment Today/MTD/YTD actuals (StatisticMarketSegmentWithBudget -
    despite the name, this returns actuals; no budget figures are present)."""
    return [{
        "marketId": r.get("MarketId"), "market": r.get("MarketDescription"),
        "rooms": r.get("RoomNights"), "revenue": r.get("RoomRevenue"),
        "roomsMtd": r.get("RoomNightsMtd"), "revenueMtd": r.get("RoomRevenueMtd"),
        "roomsYtd": r.get("RoomNightsYtd"), "revenueYtd": r.get("RoomRevenueYtd"),
    } for r in rows]


# Section cache: persistent across worker restarts, with database-backed leases.
# All endpoints remain read-only towards the PMS.
import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from ..infrastructure.paths import get_data_path

CACHE_TTL = 300
LEASE_SECONDS = 1800
SECTIONS = ("hotel", "segments", "roomTypes", "availability")


@contextmanager
def _cache_db():
    conn = sqlite3.connect(get_data_path("rms_forecast_cache.db"), timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("""CREATE TABLE IF NOT EXISTS forecast_cache (
            key TEXT PRIMARY KEY, payload TEXT, fetched REAL, started REAL, error TEXT)""")
        with conn:
            yield conn
    finally:
        conn.close()


def fetch_section(start, days, section, client_factory=PMSApiClient):
    """Independent sections prevent a slow segment report blocking hotel totals."""
    client = client_factory().login()
    end = start + timedelta(days=days - 1)
    if section == "roomTypes":
        # The PMS temp table collides even across different requests/processes.
        import fcntl
        with open(get_data_path("rms_room_report.lock"), "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            rows = _room_types([r for s in _starts(start, days, ROOM_CHUNK) for r in _post_room_types(client, s)])
    elif section == "availability":
        rows = [{"date": r["Date"][:10] if "Date" in r else r["TrxDate"][:10], "values": _canonicalize_counts(
            {k: v for k, v in r.items() if isinstance(v, (int, float)) and k not in ("HotelId", "ROW_ID")})}
            for r in client.get_available_room_inventory(start.isoformat(), days)]
    elif section == "hotel":
        rows = _hotel(_post_range(client, "ReportForecastOccupancy", start, end))
    else:
        # A single session stays on its owning thread; sections run concurrently.
        raw = [r for s in _starts(start, days, SEGMENT_CHUNK)
               for r in _post(client, "ReportForecastOccupancyMarketSegment", s, min(SEGMENT_CHUNK, (end - s).days + 1))]
        rows = _segments(raw)
    return sorted((r for r in rows if start.isoformat() <= r["date"] <= end.isoformat()), key=lambda r: r["date"])


def _refresh(key, start, days, section, lease):
    try:
        payload = json.dumps(fetch_section(start, days, section))
        with _cache_db() as conn:
            conn.execute("UPDATE forecast_cache SET payload=?, fetched=?, started=NULL, error=NULL WHERE key=? AND started=?",
                         (payload, time.time(), key, lease))
    except Exception:
        # Provider errors may contain internal response details. Keep the UI actionable and generic.
        import logging
        logging.getLogger(__name__).exception("RMS forecast section failed: %s", section)
        with _cache_db() as conn:
            conn.execute("UPDATE forecast_cache SET started=NULL, error=? WHERE key=? AND started=?",
                         ("PMS report unavailable. Retry refresh; the last successful result is retained.", key, lease))


def cached_forecast(start, days, force=False, sections=SECTIONS):
    from datetime import datetime, timezone
    now = time.time()
    result = {"start": start.isoformat(), "end": (start + timedelta(days=days - 1)).isoformat(), "sections": {}}
    jobs = []
    with _cache_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        for section in sections:
            key = f"{start}:{days}:{section}"
            row = conn.execute("SELECT * FROM forecast_cache WHERE key=?", (key,)).fetchone()
            stale = not row or not row["fetched"] or now - row["fetched"] > CACHE_TTL
            running = bool(row and row["started"] and now - row["started"] < LEASE_SECONDS)
            # Failed sections retry only on explicit refresh, avoiding a polling retry storm.
            if not running and (force or (stale and not (row and row["error"]))):
                conn.execute("INSERT INTO forecast_cache(key, started) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET started=excluded.started, error=NULL", (key, now))
                jobs.append((key, start, days, section, now))
                running = True
            result[section] = json.loads(row["payload"]) if row and row["payload"] else []
            result["sections"][section] = {
                "loaded": bool(row and row["payload"] is not None), "refreshing": running, "stale": stale,
                "fetchedAt": datetime.fromtimestamp(row["fetched"], timezone.utc).isoformat() if row and row["fetched"] else None,
                "error": None if running else row["error"] if row else None,
            }
    for args in jobs:
        threading.Thread(target=_refresh, args=args, daemon=True, name="rms-forecast").start()
    return result


# Occupancy everywhere in the console is the PMS's own ReportForecastOccupancy
# (roomsSold/roomCount). cached_forecast() keys its cache by the exact
# start/days requested, so a never-seen range (any ad-hoc pace query) came back
# empty while its fetch ran in the background - and callers silently lost
# occupancy. hotel_occupancy() instead keeps ONE shared rolling window warm
# (today + HOTEL_WINDOW_DAYS) and answers any range from it, topped up with
# whatever other hotel rows earlier requests left in the cache.
HOTEL_WINDOW_DAYS = 366


def _cached_hotel_rows():
    """Every hotel-section row in the cache, newest fetch winning per date."""
    out = {}
    try:
        with _cache_db() as conn:
            rows = conn.execute("SELECT payload FROM forecast_cache WHERE key LIKE '%:hotel' "
                                "AND payload IS NOT NULL ORDER BY fetched").fetchall()
    except sqlite3.Error:
        return out
    for row in rows:
        try:
            for r in json.loads(row["payload"]):
                out[r["date"]] = r
        except (ValueError, KeyError, TypeError):
            continue
    return out


def _loaded(result):
    state = result["sections"]["hotel"]
    return state.get("loaded", bool(result["hotel"]))


def hotel_occupancy(start, end, wait_seconds=0):
    """PMS occupancy for every date in start..end (date objects).

    Returns {"rows": {iso_date: {"roomsSold", "roomCount", "occupancy"}},
             "state": <shared window's section state>, "pending": bool}.
    pending=True means a PMS fetch that could still fill a missing date is
    running. wait_seconds blocks (polling the cache) until the shared window
    has loaded at least once - for callers like the MCP that must not answer
    without the PMS figure."""
    from . import booking_events as be
    today = be._today()
    window_end = today + timedelta(days=HOTEL_WINDOW_DAYS - 1)
    window = cached_forecast(today, HOTEL_WINDOW_DAYS, sections=("hotel",))
    deadline = time.time() + max(0, wait_seconds)
    while not _loaded(window) and window["sections"]["hotel"].get("refreshing") and time.time() < deadline:
        time.sleep(1)
        window = cached_forecast(today, HOTEL_WINDOW_DAYS, sections=("hotel",))
    merged = _cached_hotel_rows()
    merged.update({r["date"]: r for r in window["hotel"]})
    days = [(start + timedelta(days=i)).isoformat() for i in range((end - start).days + 1)]
    pending = bool(window["sections"]["hotel"].get("refreshing"))
    # Dates outside the rolling window (history, or beyond a year out) fall back
    # to an exact-range fetch, as before.
    if any(d not in merged for d in days) and (start < today or end > window_end):
        exact = cached_forecast(start, len(days), sections=("hotel",))
        merged.update({r["date"]: r for r in exact["hotel"]})
        pending = pending or bool(exact["sections"]["hotel"].get("refreshing"))
    rows = {}
    for d in days:
        r = merged.get(d)
        if r and r.get("roomsSold") is not None and r.get("roomCount"):
            rows[d] = {"roomsSold": r["roomsSold"], "roomCount": r["roomCount"],
                       "occupancy": r["roomsSold"] / r["roomCount"] * 100}
    return {"rows": rows, "state": window["sections"]["hotel"], "pending": pending}


CHANNEL_KEY = "channel"


def _refresh_channel(key, lease, client_factory=PMSApiClient):
    try:
        client = client_factory().login()
        trx_date = be._today()
        ota = _ota_rows(_post(client, "StatisticOnlineTravelAgentDistribution", trx_date, 7))
        sources = _source_rows(_post(client, "StatisticSourceOfReservation", trx_date, 7))
        segments = _segment_rows(_post(client, "StatisticMarketSegmentWithBudget", trx_date, 7))
        ota.sort(key=lambda r: -(r["revenueMtd"] or 0))
        sources.sort(key=lambda r: -(r["revenueMtd"] or 0))
        segments.sort(key=lambda r: -(r["revenueMtd"] or 0))
        payload = json.dumps({"ota": ota, "sources": sources, "segments": segments})
        with _cache_db() as conn:
            conn.execute("UPDATE forecast_cache SET payload=?, fetched=?, started=NULL, error=NULL WHERE key=? AND started=?",
                         (payload, time.time(), key, lease))
    except Exception:
        import logging
        logging.getLogger(__name__).exception("RMS channel mix failed")
        with _cache_db() as conn:
            conn.execute("UPDATE forecast_cache SET started=NULL, error=? WHERE key=? AND started=?",
                         ("PMS report unavailable. Retry refresh; the last successful result is retained.", key, lease))


def cached_channel(force=False):
    """Hotel-wide OTA + reservation-source + market-segment mix, MTD/YTD as of
    today - PMS actuals (StatisticOnlineTravelAgentDistribution/
    StatisticSourceOfReservation/StatisticMarketSegmentWithBudget), not a
    date-range forecast. Anchored to today rather than any requested
    stay-date/room/market filter, so every caller shares the one cache entry."""
    from datetime import datetime, timezone
    now = time.time()
    key = CHANNEL_KEY
    start_job = False
    with _cache_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM forecast_cache WHERE key=?", (key,)).fetchone()
        stale = not row or not row["fetched"] or now - row["fetched"] > CACHE_TTL
        running = bool(row and row["started"] and now - row["started"] < LEASE_SECONDS)
        if not running and (force or (stale and not (row and row["error"]))):
            conn.execute("INSERT INTO forecast_cache(key, started) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET started=excluded.started, error=NULL", (key, now))
            running = True
            start_job = True
        payload = json.loads(row["payload"]) if row and row["payload"] else {"ota": [], "sources": [], "segments": []}
        info = {
            "loaded": bool(row and row["payload"] is not None), "refreshing": running, "stale": stale,
            "fetchedAt": datetime.fromtimestamp(row["fetched"], timezone.utc).isoformat() if row and row["fetched"] else None,
            "error": None if running else row["error"] if row else None,
        }
    if start_job:
        threading.Thread(target=_refresh_channel, args=(key, now), daemon=True, name="rms-channel").start()
    return {**payload, **info}
