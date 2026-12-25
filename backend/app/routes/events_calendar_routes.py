"""Events calendar (app/revenue/events_calendar): informational date tags
(Nyepi, Imlek, Ramadan, school holidays, conferences) shown on pace and the
forecast. Never changes BAR or season tiers - that's season_calendar_routes."""

from datetime import date

from flask import Blueprint, jsonify, request

from ..accounts.permissions import require_permission
from ..revenue import events_calendar

bp = Blueprint('events_calendar', __name__)


def _error(message, status):
    return jsonify({"status": "error", "message": message}), status


@bp.route('/api/events', methods=['GET'])
@require_permission('view_rms')
def list_events():
    start = request.args.get("start") or None
    end = request.args.get("end") or None
    try:
        if start:
            date.fromisoformat(start)
        if end:
            date.fromisoformat(end)
    except ValueError:
        return _error("start/end must be YYYY-MM-DD", 400)
    return jsonify({"status": "success", "events": events_calendar.list_events(start, end),
                    "categories": [{"value": k, "label": events_calendar.CATEGORY_LABELS[k]}
                                   for k in events_calendar.CATEGORIES]})


@bp.route('/api/events/by-date', methods=['GET'])
@require_permission('view_rms')
def events_by_date():
    """Events per date for start..end, each with its last-year same-series event."""
    try:
        start = date.fromisoformat(request.args["start"])
        end = date.fromisoformat(request.args["end"])
        result = events_calendar.events_by_date(start, end)
    except KeyError:
        return _error("start and end are required (YYYY-MM-DD)", 400)
    except events_calendar.ValidationError as exc:
        return _error(str(exc), 400)
    except ValueError:
        return _error("start/end must be YYYY-MM-DD", 400)
    return jsonify({"status": "success", "start": start.isoformat(), "end": end.isoformat(), "dates": result})


@bp.route('/api/events', methods=['POST'])
@require_permission('manage_events')
def add_event():
    try:
        event = events_calendar.add_event(request.get_json(silent=True) or {})
    except events_calendar.ValidationError as exc:
        return _error(str(exc), 400)
    return jsonify({"status": "success", "event": event})


@bp.route('/api/events/<int:event_id>', methods=['PUT'])
@require_permission('manage_events')
def update_event(event_id):
    try:
        event = events_calendar.update_event(event_id, request.get_json(silent=True) or {})
    except events_calendar.ValidationError as exc:
        return _error(str(exc), 400)
    if event is None:
        return _error("Event not found", 404)
    return jsonify({"status": "success", "event": event})


@bp.route('/api/events/<int:event_id>', methods=['DELETE'])
@require_permission('manage_events')
def delete_event(event_id):
    if not events_calendar.delete_event(event_id):
        return _error("Event not found", 404)
    return jsonify({"status": "success"})
