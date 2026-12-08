"""Editable catalog of OTA promotions in promotions.db (runtime data dir).

Record-keeping only - distinct from the yield engine / BAR updater pipeline.
A promotion is a channel, a name, a discount % and the single room type it
covers (a promotion that applies to several room types is recorded as one
row per room type, same as the OTA extranet). Commission % is a property of
the channel, not the promotion - it's looked up from the operator-editable
channel catalog in the same database (seeded with whatever channels are
known so far; the operator adds the rest from the Promotions page as they
confirm each channel's rate). Final Rate and Net to Hotel are computed on
every read from the room type's current BAR rate in bar_rates.db (see
_current_bar_rates), so they always track whatever is actually being sold
rather than going stale.

A promotion can also carry a stay period (the guest's travel dates that
qualify), a book period (the date range the booking must be made in) and a
free-text note - record-keeping only, same as everything else here. The
periods are each an optional start/end pair; unset means no restriction on
that dimension.
"""

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import date, datetime

from ..infrastructure.paths import get_data_path
from . import upgrade_reserves

DB_FILE = "promotions.db"
BAR_RATES_DB_FILE = "bar_rates.db"
LAST_APPLIED_FILE = "bar_last_applied.json"

ROOM_TYPES = set(upgrade_reserves.ROOM_TIERS)
MAX_TEXT_LENGTH = 200

# Only Deluxe and Premiere are dynamically re-levelled by the yield engine
# day to day (see forecast_beta/bar_history.py); bar_last_applied.json (kept
# by integrations/dedge/bar_updater.py) records what's actually live for
# them, keyed the same way. Every other room type is sold flat at BAR5 - the
# yield engine's own documented fallback (revenue/yield_engine.py's "Using
# BAR5" warning) for rooms it doesn't dynamically re-level.
DYNAMIC_ROOM_KEYS = {"Deluxe Room": "deluxe", "Premiere Room": "premiere"}
DEFAULT_BAR_LEVEL = "BAR5"

# bar_rates.db's room_type values come verbatim from the Rate Strategy
# workbook's header row (bar_rate_processor.py), which doesn't exactly match
# the canonical names in upgrade_reserves.ROOM_TIERS used everywhere else
# (allotment_rules, yield_engine, ...). Normalize the known variants here
# rather than in the workbook, since that file is an external fixed
# reference document re-synced independently of this app.
BAR_RATES_ROOM_TYPE_ALIASES = {
    "Anvaya Residence": "The Anvaya Residence",
    "Beach Front Private Suite": "Beach Front Private Suite Room",
    "Deluxe Suite": "Deluxe Suite Room",
    "Family Premiere": "Family Premiere Room",
    "Premiere Lagoon Access": "Premiere Room Lagoon Access",
    "Premiere Suite": "Premiere Suite Room",
    "The Anvaya Suite Whirl Pool": "The Anvaya Suite Whirpool",
    "The Anvaya Suite with Pool": "The Anvaya Suite With Pool",
}

# Seed only the channels confirmed so far - the operator adds the rest from
# the Promotions page's Channels panel as each OTA's commission rate is
# confirmed, the same way season_calendar's migrated-in rows get extended.
SEED_CHANNEL_COMMISSIONS = {
    "Booking.com": 18.0,
    "Expedia": 18.0,
}

# A second discount stacked on top of the first, same two combine modes as
# the BAR Calculator page (BarPricingView.vue's combineMode): "stack" adds
# the percentages directly (32% + 10% = 42%), "accumulative" compounds them
# (each applies to what's left after the other: 1-(0.68*0.9) = 38.8%).
VALID_COMBINE_MODES = ("accumulative", "stack")
DEFAULT_COMBINE_MODE = "accumulative"

_lock = threading.Lock()


class ValidationError(ValueError):
    pass


def _connect():
    conn = sqlite3.connect(get_data_path(DB_FILE))
    conn.row_factory = sqlite3.Row
    conn.execute("""
        CREATE TABLE IF NOT EXISTS promotions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            channel TEXT NOT NULL,
            promotion_name TEXT NOT NULL,
            room_type TEXT NOT NULL,
            discount_pct REAL NOT NULL
        )
    """)
    try:
        conn.execute("ALTER TABLE promotions ADD COLUMN additional_discount_pct REAL")
    except sqlite3.OperationalError:
        pass
    try:
        conn.execute(
            f"ALTER TABLE promotions ADD COLUMN combine_mode TEXT NOT NULL DEFAULT '{DEFAULT_COMBINE_MODE}'")
    except sqlite3.OperationalError:
        pass
    for column in ("stay_start_date", "stay_end_date", "book_start_date", "book_end_date", "note"):
        try:
            conn.execute(f"ALTER TABLE promotions ADD COLUMN {column} TEXT")
        except sqlite3.OperationalError:
            pass
    conn.execute("""
        CREATE TABLE IF NOT EXISTS channels (
            channel TEXT PRIMARY KEY,
            commission_pct REAL NOT NULL
        )
    """)
    count = conn.execute("SELECT COUNT(*) FROM channels").fetchone()[0]
    if count == 0:
        conn.executemany("INSERT INTO channels (channel, commission_pct) VALUES (?, ?)",
                          SEED_CHANNEL_COMMISSIONS.items())
    return conn


@contextmanager
def _db():
    conn = _connect()
    try:
        with conn:  # commits, or rolls back on error
            yield conn
    finally:
        conn.close()


def _load_last_applied():
    try:
        with open(get_data_path(LAST_APPLIED_FILE), "r", encoding="utf-8") as handle:
            state = json.load(handle)
        return state if isinstance(state, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


# Same display order BarPricingView.vue uses for its level picker.
BAR_LEVEL_ORDER = ["Publish"] + [f"BAR{i}" for i in range(1, 11)] + ["MyValue"]


def _bar_rates_by_room():
    """{room_type: {level: rate}}, with the Excel-header aliases normalized.

    Returns {} if bar_rates.db doesn't exist yet (BAR structure never
    processed) rather than failing.
    """
    path = get_data_path(BAR_RATES_DB_FILE)
    try:
        conn = sqlite3.connect(path)
        try:
            rows = conn.execute("SELECT room_type, level, rate FROM bar_rates").fetchall()
        finally:
            conn.close()
    except sqlite3.OperationalError:
        return {}

    by_room = {}
    for room_type, level, rate in rows:
        room_type = BAR_RATES_ROOM_TYPE_ALIASES.get(room_type, room_type)
        by_room.setdefault(room_type, {})[level] = rate
    return by_room


def list_bar_levels():
    """Every BAR level with data, in the same order as the BAR Calculator page."""
    by_room = _bar_rates_by_room()
    found = {level for levels in by_room.values() for level in levels}
    return [level for level in BAR_LEVEL_ORDER if level in found]


def _current_bar_rates(bar_level=None):
    """{room_type: rate or None} for the requested BAR level.

    bar_level=None (the default / "Current" in the UI) means whatever is
    actually selling: Deluxe Room and Premiere Room use today's applied
    level from bar_last_applied.json, every other room type uses the flat
    BAR5 level (see DYNAMIC_ROOM_KEYS / DEFAULT_BAR_LEVEL above) - this is
    the real, live rate, used for every add/edit/save.

    Passing an explicit bar_level (e.g. "BAR3") overrides that per-room
    logic uniformly for every room type - a what-if preview ("simulate this
    level everywhere") rather than a claim about what's actually live.
    """
    by_room = _bar_rates_by_room()

    if bar_level:
        return {room_type: levels.get(bar_level) for room_type, levels in by_room.items()}

    last_applied = _load_last_applied()
    today = date.today().isoformat()

    result = {}
    for room_type, levels in by_room.items():
        applied_key = DYNAMIC_ROOM_KEYS.get(room_type)
        level = None
        if applied_key:
            level = last_applied.get(applied_key, {}).get(today)
        level = level or DEFAULT_BAR_LEVEL
        result[room_type] = levels.get(level)
    return result


def _channel(row):
    return {"channel": row["channel"], "commissionPct": row["commission_pct"]}


def list_channels():
    with _lock, _db() as conn:
        rows = conn.execute("SELECT * FROM channels ORDER BY channel").fetchall()
        return [_channel(r) for r in rows]


def _clean_channel_commission(data):
    if not isinstance(data, dict):
        raise ValidationError("Channel must be an object")
    channel = _clean_text(data.get("channel"), "Channel")
    commission_pct = _clean_pct(data.get("commissionPct"), "Commission %")
    return channel, commission_pct


def add_channel(data):
    channel, commission_pct = _clean_channel_commission(data)
    with _lock, _db() as conn:
        if conn.execute("SELECT 1 FROM channels WHERE channel = ?", (channel,)).fetchone():
            raise ValidationError(f'"{channel}" is already in the channel list')
        conn.execute("INSERT INTO channels (channel, commission_pct) VALUES (?, ?)",
                     (channel, commission_pct))
        return _channel(conn.execute("SELECT * FROM channels WHERE channel = ?", (channel,)).fetchone())


def update_channel(channel, data):
    """Returns the updated channel, or None if it doesn't exist."""
    new_channel, commission_pct = _clean_channel_commission(data)
    with _lock, _db() as conn:
        if new_channel != channel and conn.execute(
                "SELECT 1 FROM channels WHERE channel = ?", (new_channel,)).fetchone():
            raise ValidationError(f'"{new_channel}" is already in the channel list')
        cur = conn.execute("UPDATE channels SET channel = ?, commission_pct = ? WHERE channel = ?",
                           (new_channel, commission_pct, channel))
        if not cur.rowcount:
            return None
        if new_channel != channel:
            conn.execute("UPDATE promotions SET channel = ? WHERE channel = ?", (new_channel, channel))
        return _channel(conn.execute("SELECT * FROM channels WHERE channel = ?", (new_channel,)).fetchone())


def delete_channel(channel):
    with _lock, _db() as conn:
        return conn.execute("DELETE FROM channels WHERE channel = ?", (channel,)).rowcount > 0


def _clean_text(value, label):
    if not isinstance(value, str):
        raise ValidationError(f"{label} must be text")
    value = value.strip()
    if not value:
        raise ValidationError(f"{label} is required")
    if len(value) > MAX_TEXT_LENGTH:
        raise ValidationError(f"{label} can be at most {MAX_TEXT_LENGTH} characters")
    return value


def _clean_pct(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValidationError(f"{label} must be a number")
    if not (0 <= value <= 100):
        raise ValidationError(f"{label} must be between 0 and 100")
    return float(value)


def _clean_note(value):
    if value in (None, ""):
        return None
    if not isinstance(value, str):
        raise ValidationError("Note must be text")
    value = value.strip()
    if not value:
        return None
    if len(value) > MAX_TEXT_LENGTH:
        raise ValidationError(f"Note can be at most {MAX_TEXT_LENGTH} characters")
    return value


def _clean_iso_date(value, label):
    if not isinstance(value, str) or not value:
        raise ValidationError(f"{label} must be a date")
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        raise ValidationError(f"{label} must be a valid date (YYYY-MM-DD)")
    return value


def _clean_date_range(data, start_key, end_key, label):
    """Both start and end, or neither - an unset range means no restriction."""
    start, end = data.get(start_key), data.get(end_key)
    if start in (None, "") and end in (None, ""):
        return None, None
    start = _clean_iso_date(start, f"{label} start date")
    end = _clean_iso_date(end, f"{label} end date")
    if end < start:
        raise ValidationError(f"{label} end date can't be before its start date")
    return start, end


def _clean_promotion(data, known_channels):
    if not isinstance(data, dict):
        raise ValidationError("Promotion must be an object")

    channel = _clean_text(data.get("channel"), "Channel")
    if channel not in known_channels:
        raise ValidationError(f'Unknown channel "{channel}" - add it to the channel list first')
    promotion_name = _clean_text(data.get("promotionName"), "Promotion name")
    room_type = data.get("roomType")
    if room_type not in ROOM_TYPES:
        raise ValidationError(f"Room type must be one of {', '.join(sorted(ROOM_TYPES))}")
    discount_pct = _clean_pct(data.get("discountPct"), "Discount %")

    additional_discount_pct = data.get("additionalDiscountPct")
    if additional_discount_pct in (None, ""):
        additional_discount_pct = None
    else:
        additional_discount_pct = _clean_pct(additional_discount_pct, "Additional discount %")

    combine_mode = data.get("combineMode") or DEFAULT_COMBINE_MODE
    if combine_mode not in VALID_COMBINE_MODES:
        raise ValidationError(f"Combine mode must be one of {', '.join(VALID_COMBINE_MODES)}")

    stay_start_date, stay_end_date = _clean_date_range(data, "stayStartDate", "stayEndDate", "Stay period")
    book_start_date, book_end_date = _clean_date_range(data, "bookStartDate", "bookEndDate", "Book period")
    note = _clean_note(data.get("note"))

    return {
        "channel": channel,
        "promotion_name": promotion_name,
        "room_type": room_type,
        "discount_pct": discount_pct,
        "additional_discount_pct": additional_discount_pct,
        "combine_mode": combine_mode,
        "stay_start_date": stay_start_date,
        "stay_end_date": stay_end_date,
        "book_start_date": book_start_date,
        "book_end_date": book_end_date,
        "note": note,
    }


def _effective_discount_pct(discount_pct, additional_discount_pct, combine_mode):
    """Combines the two discounts the same way BarPricingView.vue's
    combineMode does: "stack" adds them directly, "accumulative" compounds
    them (each applies to what's left after the other)."""
    if not additional_discount_pct:
        return discount_pct
    d1, d2 = discount_pct / 100, additional_discount_pct / 100
    total = (d1 + d2) if combine_mode == "stack" else (1 - (1 - d1) * (1 - d2))
    return round(total * 100, 4)


def _promotion(row, bar_rates, commissions):
    commission_pct = commissions.get(row["channel"])
    bar_rate = bar_rates.get(row["room_type"])
    effective_discount_pct = _effective_discount_pct(
        row["discount_pct"], row["additional_discount_pct"], row["combine_mode"])
    if bar_rate is None:
        final_rate = None
    else:
        final_rate = round(bar_rate * (1 - effective_discount_pct / 100), 2)
    if final_rate is None or commission_pct is None:
        net_to_hotel = None
    else:
        net_to_hotel = round(final_rate * (1 - commission_pct / 100), 2)
    return {
        "id": row["id"],
        "channel": row["channel"],
        "promotionName": row["promotion_name"],
        "roomType": row["room_type"],
        "barRate": bar_rate,
        "discountPct": row["discount_pct"],
        "additionalDiscountPct": row["additional_discount_pct"],
        "combineMode": row["combine_mode"],
        "effectiveDiscountPct": effective_discount_pct,
        "finalRate": final_rate,
        "commissionPct": commission_pct,
        "netToHotel": net_to_hotel,
        "stayStartDate": row["stay_start_date"],
        "stayEndDate": row["stay_end_date"],
        "bookStartDate": row["book_start_date"],
        "bookEndDate": row["book_end_date"],
        "note": row["note"],
    }


def list_promotions(bar_level=None):
    bar_rates = _current_bar_rates(bar_level)
    with _lock, _db() as conn:
        commissions = {r["channel"]: r["commission_pct"]
                       for r in conn.execute("SELECT * FROM channels").fetchall()}
        rows = conn.execute("SELECT * FROM promotions ORDER BY id").fetchall()
        return [_promotion(r, bar_rates, commissions) for r in rows]


def _known_channels(conn):
    return {r["channel"] for r in conn.execute("SELECT channel FROM channels").fetchall()}


def add_promotion(data):
    bar_rates = _current_bar_rates()
    with _lock, _db() as conn:
        clean = _clean_promotion(data, _known_channels(conn))
        commissions = {r["channel"]: r["commission_pct"]
                       for r in conn.execute("SELECT * FROM channels").fetchall()}
        cur = conn.execute(
            "INSERT INTO promotions (channel, promotion_name, room_type, discount_pct, "
            "additional_discount_pct, combine_mode, stay_start_date, stay_end_date, "
            "book_start_date, book_end_date, note) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (clean["channel"], clean["promotion_name"], clean["room_type"], clean["discount_pct"],
             clean["additional_discount_pct"], clean["combine_mode"], clean["stay_start_date"],
             clean["stay_end_date"], clean["book_start_date"], clean["book_end_date"], clean["note"]))
        row = conn.execute("SELECT * FROM promotions WHERE id = ?", (cur.lastrowid,)).fetchone()
        return _promotion(row, bar_rates, commissions)


def update_promotion(promotion_id, data):
    """Returns the updated promotion, or None if it doesn't exist."""
    bar_rates = _current_bar_rates()
    with _lock, _db() as conn:
        clean = _clean_promotion(data, _known_channels(conn))
        commissions = {r["channel"]: r["commission_pct"]
                       for r in conn.execute("SELECT * FROM channels").fetchall()}
        cur = conn.execute(
            "UPDATE promotions SET channel = ?, promotion_name = ?, room_type = ?, "
            "discount_pct = ?, additional_discount_pct = ?, combine_mode = ?, "
            "stay_start_date = ?, stay_end_date = ?, book_start_date = ?, book_end_date = ?, "
            "note = ? WHERE id = ?",
            (clean["channel"], clean["promotion_name"], clean["room_type"], clean["discount_pct"],
             clean["additional_discount_pct"], clean["combine_mode"], clean["stay_start_date"],
             clean["stay_end_date"], clean["book_start_date"], clean["book_end_date"], clean["note"],
             promotion_id))
        if not cur.rowcount:
            return None
        row = conn.execute("SELECT * FROM promotions WHERE id = ?", (promotion_id,)).fetchone()
        return _promotion(row, bar_rates, commissions)


def delete_promotion(promotion_id):
    with _lock, _db() as conn:
        return conn.execute("DELETE FROM promotions WHERE id = ?", (promotion_id,)).rowcount > 0


def delete_promotions(promotion_ids):
    """Deletes every id in promotion_ids, returning how many rows existed."""
    if not promotion_ids:
        return 0
    with _lock, _db() as conn:
        placeholders = ",".join("?" for _ in promotion_ids)
        cur = conn.execute(f"DELETE FROM promotions WHERE id IN ({placeholders})", list(promotion_ids))
        return cur.rowcount
