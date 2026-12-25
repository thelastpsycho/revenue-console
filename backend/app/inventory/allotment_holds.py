"""Online allotment holds: date ranges (and room types) that allotment
pushes to the PMS must leave alone, e.g. while inventory is managed by hand
for a group or an event. The allotment twin of integrations/dedge/bar_holds.py.

Holds are persisted to allotment_hold_dates.json in the runtime data dir and
applied wherever an allotment plan is built (the Fast API Pipeline's API
push, and both Selenium updaters), so every way of pushing allotment respects
them. Held dates are simply dropped from the plan; once a hold ends or is
removed, the next run pushes those dates as usual.

Every hold needs an end date, and holds whose end date has passed
(hotel-local date) are dropped automatically - a forgotten hold can't keep
inventory frozen forever.

Room types are keyed by the PMS type code (e.g. DLT, PRKG, DLS), which all
three updaters share.
"""

import json
import os
import threading
import uuid
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from ..infrastructure.paths import get_data_path

HOLDS_FILE = "allotment_hold_dates.json"
MAX_HOLD_DAYS = 400
MAX_NOTE_LENGTH = 200

# PMS type code -> label. Must match fast_allotment_updater.FULL_ROOM_TYPE_CONFIG
# (asserted in the tests) - kept here so this module has no Selenium imports.
ROOM_TYPES = {
    "DLT": "Deluxe",
    "PRKG": "Premiere",
    "DLS": "Deluxe Suite Room",
    "FAM": "Family Premiere Room",
    "PSU": "Premiere Suite Room",
    "BFS": "Beach Front Private Suite Room",
    "ASW": "The Anvaya Suite Whirpool",
    "AVS": "The Anvaya Suite No Pool",
    "ASP": "The Anvaya Suite With Pool",
    "AVR": "The Anvaya Residence",
    "AVP": "The Anvaya Villa",
    "DLTP": "Deluxe Pool Access",
    "PRKL": "Premiere Room Lagoon Access",
}

_lock = threading.Lock()


class HoldValidationError(ValueError):
    pass


def _today():
    return datetime.now(ZoneInfo("Asia/Makassar")).date()


def _parse_day(value, field):
    try:
        return datetime.strptime(str(value), "%Y-%m-%d").date()
    except (TypeError, ValueError):
        raise HoldValidationError(f"{field} must be a date (YYYY-MM-DD)")


def _load():
    path = get_data_path(HOLDS_FILE)
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        holds = json.load(f)
    return holds if isinstance(holds, list) else []


def _save(holds):
    path = get_data_path(HOLDS_FILE)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(holds, f, indent=2)
    os.replace(tmp, path)


def _active(holds, today):
    return [h for h in holds if _parse_day(h["end"], "end") >= today]


def list_holds(today=None):
    today = today or _today()
    with _lock:
        return sorted(_active(_load(), today), key=lambda h: (h["start"], h["end"]))


def add_hold(data, today=None, created_by=None):
    today = today or _today()
    start = _parse_day(data.get("start"), "Start date")
    if not data.get("end"):
        raise HoldValidationError("End date is required, so the hold releases itself")
    end = _parse_day(data.get("end"), "End date")
    if end < start:
        raise HoldValidationError("End date is before the start date")
    if end < today:
        raise HoldValidationError("Those dates are already in the past")
    if (end - start).days + 1 > MAX_HOLD_DAYS:
        raise HoldValidationError(f"A hold can cover at most {MAX_HOLD_DAYS} days")

    rooms = data.get("rooms", list(ROOM_TYPES))
    if (not isinstance(rooms, list) or not rooms
            or any(r not in ROOM_TYPES for r in rooms)):
        raise HoldValidationError("Rooms must be a non-empty list of PMS room type codes")
    note = data.get("note") or ""
    if not isinstance(note, str) or len(note) > MAX_NOTE_LENGTH:
        raise HoldValidationError(f"Note must be text of at most {MAX_NOTE_LENGTH} characters")

    hold = {
        "id": uuid.uuid4().hex[:12],
        "start": start.isoformat(),
        "end": end.isoformat(),
        "rooms": [r for r in ROOM_TYPES if r in rooms],
        "note": note.strip(),
        "createdAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "createdBy": created_by,
    }
    with _lock:
        holds = _active(_load(), today)
        holds.append(hold)
        _save(holds)
    return hold


def remove_hold(hold_id, today=None):
    """Returns the removed hold, or None if there was no such hold."""
    today = today or _today()
    with _lock:
        holds = _load()
        removed = next((h for h in holds if h.get("id") == hold_id), None)
        if removed is None:
            return None
        _save(_active([h for h in holds if h is not removed], today))
        return removed


def held_dates_by_type(today=None):
    """{PMS type code: {"YYYY-MM-DD", ...}} of dates allotment pushes must skip."""
    held = {code: set() for code in ROOM_TYPES}
    for hold in list_holds(today):
        day = _parse_day(hold["start"], "start")
        end = _parse_day(hold["end"], "end")
        while day <= end:
            for code in hold["rooms"]:
                held.setdefault(code, set()).add(day.isoformat())
            day += timedelta(days=1)
    return held


def is_held(held, type_code, iso_day):
    return iso_day in held.get(type_code, ())
