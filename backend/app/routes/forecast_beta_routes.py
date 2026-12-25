"""Forecast & Price Recommendation beta (app/forecast_beta): shadow-mode
demand forecast and BAR recommendation. Advisory only - nothing here pushes
to the PMS or D-EDGE. Gated by the view_forecast_beta permission and the
FORECAST_BETA_ENABLED kill switch (this blueprint isn't registered at all
when that's off - see app/__init__.py)."""

from datetime import timedelta

from flask import Blueprint, jsonify, request

from ..accounts.permissions import require_permission
from ..forecast_beta import bar_history, comp_rates, month_end, price_sensitivity, rate_elasticity, service, shadow_bar
from ..revenue import booking_events as be

bp = Blueprint('forecast_beta', __name__)

# A smaller default window keeps the page's initial load fast - gunicorn
# runs this app as --workers 1 --threads 8, so CPU-bound requests (this is
# one) effectively serialize under the GIL rather than running in parallel;
# a wider range is still one URL param away for anyone who wants it.
DEFAULT_FORECAST_DAYS = 30


def _error(message, status=400):
    return jsonify({"status": "error", "message": message}), status


def _date_range(args):
    start = args.get("start") or be._today().isoformat()
    end = args.get("end") or (be._today() + timedelta(days=DEFAULT_FORECAST_DAYS)).isoformat()
    return start, end


def _room_type(args):
    room_type = args.get("roomType")
    if room_type and room_type not in service.ROOM_TYPES:
        raise ValueError(f"roomType must be one of {', '.join(service.ROOM_TYPES)}")
    return room_type


@bp.route('/api/forecast-beta/forecast', methods=['GET'])
@require_permission('view_forecast_beta')
def forecast():
    try:
        room_type = _room_type(request.args)
    except ValueError as exc:
        return _error(str(exc))
    start, end = _date_range(request.args)
    return jsonify({"status": "success", "start": start, "end": end,
                    "forecast": service.forecast_for_dates(start, end, room_type)})


@bp.route('/api/forecast-beta/shadow-bar', methods=['GET'])
@require_permission('view_forecast_beta')
def shadow_bar_route():
    try:
        room_type = _room_type(request.args)
    except ValueError as exc:
        return _error(str(exc))
    start, end = _date_range(request.args)
    return jsonify({"status": "success", "start": start, "end": end,
                    "comparisons": service.shadow_bar_for_range(start, end, room_type)})


@bp.route('/api/forecast-beta/alerts', methods=['GET'])
@require_permission('view_forecast_beta')
def alerts():
    try:
        room_type = _room_type(request.args)
    except ValueError as exc:
        return _error(str(exc))
    start, end = _date_range(request.args)
    return jsonify({"status": "success", "start": start, "end": end,
                    "alerts": service.get_alerts(start, end, room_type)})


@bp.route('/api/forecast-beta/model-health', methods=['GET'])
@require_permission('view_forecast_beta')
def model_health():
    try:
        room_type = _room_type(request.args)
    except ValueError as exc:
        return _error(str(exc))
    return jsonify({"status": "success", **service.get_model_health(room_type)})


@bp.route('/api/forecast-beta/bar-history', methods=['GET'])
@require_permission('view_forecast_beta')
def bar_history_route():
    try:
        room_type = _room_type(request.args)
    except ValueError as exc:
        return _error(str(exc))
    start = request.args.get("start")
    end = request.args.get("end")
    return jsonify({"status": "success", "history": bar_history.list_history(start, end, room_type)})


@bp.route('/api/forecast-beta/train', methods=['POST'])
@require_permission('view_forecast_beta')
def train():
    body = request.get_json(silent=True) or {}
    try:
        room_type = _room_type(body)
    except ValueError as exc:
        return _error(str(exc))
    started = service.start_train(room_type, start_date=body.get("startDate"), end_date=body.get("endDate"))
    if not started:
        return _error("A training or backtest job is already running - check /job-status", 409)
    return jsonify({"status": "success", "started": True})


@bp.route('/api/forecast-beta/backtest', methods=['POST'])
@require_permission('view_forecast_beta')
def backtest():
    body = request.get_json(silent=True) or {}
    try:
        room_type = _room_type(body)
    except ValueError as exc:
        return _error(str(exc))
    started = service.start_backtest(room_type, start_date=body.get("startDate"), end_date=body.get("endDate"))
    if not started:
        return _error("A training or backtest job is already running - check /job-status", 409)
    return jsonify({"status": "success", "started": True})


@bp.route('/api/forecast-beta/job-status', methods=['GET'])
@require_permission('view_forecast_beta')
def job_status_route():
    return jsonify({"status": "success", "job": service.job_status()})


@bp.route('/api/forecast-beta/parse-bar-history', methods=['POST'])
@require_permission('view_forecast_beta')
def parse_bar_history_route():
    return jsonify({"status": "success", "results": service.parse_bar_history()})


# ------------------------------------------------------------- Phase 2: comp rates

@bp.route('/api/forecast-beta/comp-rates', methods=['GET'])
@require_permission('view_forecast_beta')
def comp_rates_route():
    start = request.args.get("start")
    end = request.args.get("end")
    hotel = request.args.get("hotel")
    return jsonify({"status": "success", "rates": comp_rates.list_rates(start, end, hotel)})


@bp.route('/api/forecast-beta/comp-rates/ingest', methods=['POST'])
@require_permission('view_forecast_beta')
def comp_rates_ingest_route():
    result = comp_rates.fetch_and_ingest()
    if not result["configured"]:
        return _error("IMAP is not configured (IMAP_HOST/IMAP_USERNAME/IMAP_PASSWORD) - see backend/.env.example", 409)
    return jsonify({"status": "success", **result})


@bp.route('/api/forecast-beta/comp-rates/ingest-history', methods=['GET'])
@require_permission('view_forecast_beta')
def comp_rates_ingest_history_route():
    return jsonify({"status": "success", "history": comp_rates.ingest_history()})


@bp.route('/api/forecast-beta/rate-card', methods=['GET'])
@require_permission('view_forecast_beta')
def rate_card_route():
    return jsonify({"status": "success", "rateCard": comp_rates.list_rate_card()})


@bp.route('/api/forecast-beta/rate-card', methods=['PUT'])
@require_permission('view_forecast_beta')
def rate_card_update_route():
    body = request.get_json(silent=True) or {}
    try:
        room_type = _room_type(body)
    except ValueError as exc:
        return _error(str(exc))
    bar_level = body.get("barLevel")
    rate = body.get("rate")
    if not room_type or not bar_level:
        return _error("roomType and barLevel are required")
    if bar_level not in shadow_bar.BAR_RATE_ORDER:
        return _error(f"barLevel must be one of {', '.join(shadow_bar.BAR_RATE_ORDER)}")
    try:
        rate = float(rate)
    except (TypeError, ValueError):
        return _error("rate must be a number")
    if rate <= 0:
        return _error("rate must be positive")
    comp_rates.set_rate_card_entry(room_type, bar_level, rate, body.get("currency") or "IDR")
    return jsonify({"status": "success", "rateCard": comp_rates.list_rate_card()})


# -------------------------------------------------------- Phase 3: price sensitivity

@bp.route('/api/forecast-beta/price-sensitivity', methods=['GET'])
@require_permission('view_forecast_beta')
def price_sensitivity_route():
    try:
        room_type = _room_type(request.args)
    except ValueError as exc:
        return _error(str(exc))
    if room_type:
        results = price_sensitivity.latest_results(room_type)
        sufficiency = [price_sensitivity.data_sufficiency(room_type)]
    else:
        results = price_sensitivity.latest_results()
        sufficiency = [price_sensitivity.data_sufficiency(rt) for rt in service.ROOM_TYPES]
    return jsonify({"status": "success", "results": results, "dataSufficiency": sufficiency})


@bp.route('/api/forecast-beta/price-sensitivity/run', methods=['POST'])
@require_permission('view_forecast_beta')
def price_sensitivity_run_route():
    body = request.get_json(silent=True) or {}
    try:
        room_type = _room_type(body)
    except ValueError as exc:
        return _error(str(exc))
    room_types = [room_type] if room_type else list(service.ROOM_TYPES)
    results = [price_sensitivity.run_sensitivity(
        rt, start_date=body.get("startDate"), end_date=body.get("endDate")) for rt in room_types]
    return jsonify({"status": "success", "results": results})


@bp.route('/api/forecast-beta/price-sensitivity/recommended-bar', methods=['GET'])
@require_permission('view_forecast_beta')
def recommended_bar_route():
    try:
        room_type = _room_type(request.args)
    except ValueError as exc:
        return _error(str(exc))
    stay_date = request.args.get("stayDate")
    if not room_type or not stay_date:
        return _error("roomType and stayDate are required")
    return jsonify({"status": "success", **price_sensitivity.recommended_bar(stay_date, room_type)})


@bp.route('/api/forecast-beta/month-end', methods=['GET'])
@require_permission('view_forecast_beta')
def month_end_landing():
    """Where each of the next `months` months (default 6, max 12) is heading
    against budget - see forecast_beta/month_end.py."""
    try:
        months = int(request.args.get("months", month_end.DEFAULT_MONTHS))
    except ValueError:
        return _error("months must be a number")
    return jsonify({"status": "success", **month_end.landing(months)})


# Rate what-if - LEARNING ONLY. Read-only; the daily capture runs from the
# scheduler tick, never from a request.
@bp.route('/api/forecast-beta/rate-elasticity', methods=['GET'])
@require_permission('view_forecast_beta')
def rate_elasticity_route():
    try:
        room_type = _room_type(request.args)
    except ValueError as exc:
        return _error(str(exc))
    return jsonify({"status": "success", **rate_elasticity.status(room_type)})


@bp.route('/api/forecast-beta/rate-elasticity/what-if', methods=['GET'])
@require_permission('view_forecast_beta')
def rate_elasticity_what_if_route():
    args = request.args
    start, end = args.get("start"), args.get("end")
    room_type, target = args.get("roomType"), args.get("targetBar")
    if not (start and end and room_type and target):
        return _error("start, end, roomType and targetBar are required")
    try:
        result = rate_elasticity.what_if(start, end, room_type, target)
    except ValueError as exc:
        return _error(str(exc))
    return jsonify({"status": "success", **result})
