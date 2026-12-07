"""Editable catalog of OTA promotions (app/revenue/promotions): channel,
promotion name and room types, with Commission % looked up from the channel
catalog and Final Rate / Net to Hotel computed from each room type's current
BAR rate. Record-keeping only - no pipeline effect."""

from flask import Blueprint, jsonify, request

from ..accounts.permissions import require_permission
from ..revenue import promotions

bp = Blueprint('promotions', __name__)


def _error(message, status):
    return jsonify({"status": "error", "message": message}), status


@bp.route('/api/promotions', methods=['GET'])
def list_promotions():
    bar_levels = promotions.list_bar_levels()
    bar_level = request.args.get('barLevel') or None
    if bar_level and bar_level not in bar_levels:
        return _error(f"Unknown BAR level \"{bar_level}\"", 400)
    return jsonify({"status": "success", "promotions": promotions.list_promotions(bar_level),
                    "roomTypes": sorted(promotions.ROOM_TYPES),
                    "channels": promotions.list_channels(),
                    "barLevels": bar_levels})


@bp.route('/api/promotions', methods=['POST'])
@require_permission('manage_promotions')
def add_promotion():
    try:
        promotion = promotions.add_promotion(request.get_json(silent=True) or {})
    except promotions.ValidationError as exc:
        return _error(str(exc), 400)
    return jsonify({"status": "success", "promotion": promotion})


@bp.route('/api/promotions/<int:promotion_id>', methods=['PUT'])
@require_permission('manage_promotions')
def update_promotion(promotion_id):
    try:
        promotion = promotions.update_promotion(promotion_id, request.get_json(silent=True) or {})
    except promotions.ValidationError as exc:
        return _error(str(exc), 400)
    if promotion is None:
        return _error("Promotion not found", 404)
    return jsonify({"status": "success", "promotion": promotion})


@bp.route('/api/promotions/<int:promotion_id>', methods=['DELETE'])
@require_permission('manage_promotions')
def delete_promotion(promotion_id):
    if not promotions.delete_promotion(promotion_id):
        return _error("Promotion not found", 404)
    return jsonify({"status": "success"})


@bp.route('/api/promotions/bulk-delete', methods=['POST'])
@require_permission('manage_promotions')
def bulk_delete_promotions():
    data = request.get_json(silent=True) or {}
    ids = data.get('ids')
    if not isinstance(ids, list) or not ids or not all(isinstance(i, int) for i in ids):
        return _error("ids must be a non-empty list of integers", 400)
    deleted = promotions.delete_promotions(ids)
    return jsonify({"status": "success", "deleted": deleted})


@bp.route('/api/promotions/channels', methods=['POST'])
@require_permission('manage_promotions')
def add_channel():
    try:
        channel = promotions.add_channel(request.get_json(silent=True) or {})
    except promotions.ValidationError as exc:
        return _error(str(exc), 400)
    return jsonify({"status": "success", "channel": channel})


@bp.route('/api/promotions/channels/<string:channel>', methods=['PUT'])
@require_permission('manage_promotions')
def update_channel(channel):
    try:
        updated = promotions.update_channel(channel, request.get_json(silent=True) or {})
    except promotions.ValidationError as exc:
        return _error(str(exc), 400)
    if updated is None:
        return _error("Channel not found", 404)
    return jsonify({"status": "success", "channel": updated})


@bp.route('/api/promotions/channels/<string:channel>', methods=['DELETE'])
@require_permission('manage_promotions')
def delete_channel(channel):
    if not promotions.delete_channel(channel):
        return _error("Channel not found", 404)
    return jsonify({"status": "success"})
