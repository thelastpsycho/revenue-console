"""Online allotment holds (inventory/allotment_holds.py) and the change log
(infrastructure/change_log.py)."""

from flask import Blueprint, g, jsonify, request

from ..accounts.permissions import require_permission
from ..infrastructure import change_log
from ..inventory import allotment_holds

bp = Blueprint('allotment_holds', __name__)


def _actor():
    return (getattr(g, "current_user", None) or {}).get("username")


def _rooms_label(codes):
    if set(codes) == set(allotment_holds.ROOM_TYPES):
        return "all room types"
    return ", ".join(allotment_holds.ROOM_TYPES.get(c, c) for c in codes)


@bp.route('/api/allotment/holds', methods=['GET'])
def list_allotment_holds():
    return jsonify({"status": "success", "holds": allotment_holds.list_holds(),
                    "roomTypes": [{"value": k, "label": v} for k, v in allotment_holds.ROOM_TYPES.items()]})


@bp.route('/api/allotment/holds', methods=['POST'])
@require_permission('manage_allotment_holds')
def add_allotment_hold():
    data = request.get_json(silent=True) or {}
    try:
        hold = allotment_holds.add_hold(data, created_by=_actor())
    except allotment_holds.HoldValidationError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400
    except (OSError, ValueError) as exc:
        return jsonify({"status": "error", "message": f"Could not save the hold: {exc}"}), 500
    change_log.record(
        "allotment_hold", "add", f"Allotment hold added for {_rooms_label(hold['rooms'])}",
        room=",".join(hold["rooms"]), start=hold["start"], end=hold["end"],
        source="allotment_holds", actor=_actor(), details={"note": hold["note"], "id": hold["id"]})
    return jsonify({"status": "success", "hold": hold})


@bp.route('/api/allotment/holds/<hold_id>', methods=['DELETE'])
@require_permission('manage_allotment_holds')
def remove_allotment_hold(hold_id):
    try:
        removed = allotment_holds.remove_hold(hold_id)
    except (OSError, ValueError) as exc:
        return jsonify({"status": "error", "message": f"Could not remove the hold: {exc}"}), 500
    if not removed:
        return jsonify({"status": "error", "message": "Hold not found"}), 404
    change_log.record(
        "allotment_hold", "remove", f"Allotment hold removed for {_rooms_label(removed['rooms'])}",
        room=",".join(removed["rooms"]), start=removed["start"], end=removed["end"],
        source="allotment_holds", actor=_actor(), details={"note": removed.get("note"), "id": hold_id})
    return jsonify({"status": "success"})


@bp.route('/api/change-log', methods=['GET'])
@require_permission('view_change_log')
def get_change_log():
    category = request.args.get("category") or None
    if category and category not in change_log.CATEGORIES:
        return jsonify({"status": "error", "message": "Unknown category"}), 400
    try:
        limit = int(request.args.get("limit", 100))
        offset = int(request.args.get("offset", 0))
    except ValueError:
        return jsonify({"status": "error", "message": "limit/offset must be numbers"}), 400
    result = change_log.list_entries(category=category, stay_date=request.args.get("date") or None,
                                     limit=limit, offset=offset)
    return jsonify({"status": "success", **result})
