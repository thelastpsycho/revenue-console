"""Simple RMS (phase 1): live PMS forecast and pace from booking_events.db.
Read-only towards the PMS - the only writes are to the local booking cache."""

from datetime import date, timedelta

from flask import Blueprint, jsonify, request, g
import time

from ..accounts.permissions import require_permission
from ..integrations.pms.fast_allotment_updater import LABEL_BY_CHECKBOX_VALUE
from ..revenue import (booking_events, cancellations, group_simulator, rms_forecast, stay_controls,
                       upsell_desk, upsell_spotter, rms_online, rms_workspace)

bp = Blueprint('rms', __name__)

@bp.before_request
def start_report_timer():
    g.report_started = time.perf_counter()


@bp.after_request
def report_timing(response):
    if hasattr(g, 'report_started'):
        from ..revenue.report_cache import record_timing
        elapsed = (time.perf_counter() - g.report_started) * 1000
        response.headers['Server-Timing'] = f'report;dur={elapsed:.2f}'
        response.headers['X-Report-Cache'] = getattr(g, 'report_cache', 'none')
        record_timing(request.url_rule.rule if request.url_rule else request.path, elapsed)
    return response


MAX_PACE_DAYS = 366


def _error(message, status):
    return jsonify({"status": "error", "message": message}), status


def _date_arg(name, default):
    value = request.args.get(name)
    if not value:
        return default
    return date.fromisoformat(value)


@bp.route('/api/rms/room-types', methods=['GET'])
def room_types():
    return jsonify({"status": "success", "labels": LABEL_BY_CHECKBOX_VALUE,
                    **booking_events.dimensions()})


@bp.route('/api/rms/forecast', methods=['GET'])
def forecast():
    try:
        start = _date_arg("start", booking_events._today())
        days = int(request.args.get("days", 14))
    except ValueError:
        return _error("start must be YYYY-MM-DD and days a number", 400)
    if not 1 <= days <= rms_forecast.MAX_DAYS:
        return _error(f"days must be between 1 and {rms_forecast.MAX_DAYS}", 400)
    sections_arg = request.args.get("sections")
    if sections_arg:
        sections = tuple(s for s in sections_arg.split(",") if s)
        if not sections or any(s not in rms_forecast.SECTIONS for s in sections):
            return _error(f"sections must be a subset of {', '.join(rms_forecast.SECTIONS)}", 400)
    else:
        sections = rms_forecast.SECTIONS
    result = rms_forecast.cached_forecast(start, days, force=request.args.get("refresh") == "1", sections=sections)
    return jsonify({"status": "success", **result})


MAX_OCCUPANCY_WAIT = 60


@bp.route('/api/rms/occupancy', methods=['GET'])
def occupancy():
    """Whole-hotel PMS occupancy (ReportForecastOccupancy roomsSold/roomCount)
    per stay date - the console's one occupancy source. wait=<seconds> (max 60)
    blocks until the shared PMS window has loaded, for callers that must not
    answer without it."""
    try:
        start = _date_arg("start", booking_events._today())
        end = _date_arg("end", start + timedelta(days=29))
        wait = min(max(float(request.args.get("wait", 0)), 0), MAX_OCCUPANCY_WAIT)
    except ValueError:
        return _error("start/end must be YYYY-MM-DD and wait a number", 400)
    if end < start or (end - start).days >= MAX_PACE_DAYS:
        return _error(f"end must be on or after start and the range at most {MAX_PACE_DAYS} days", 400)
    occ = rms_forecast.hotel_occupancy(start, end, wait_seconds=wait)
    rows = []
    for i in range((end - start).days + 1):
        d = (start + timedelta(days=i)).isoformat()
        r = occ["rows"].get(d)
        rows.append({"date": d, "roomsSold": r["roomsSold"] if r else None,
                     "roomCount": r["roomCount"] if r else None,
                     "occupancy": r["occupancy"] if r else None, "source": "pms" if r else None})
    return jsonify({"status": "success", "rows": rows, "state": occ["state"], "pending": occ["pending"]})


@bp.route('/api/rms/pace', methods=['GET'])
def pace():
    try:
        start = _date_arg("start", booking_events._today())
        end = _date_arg("end", start + timedelta(days=29))
        pickup_days = int(request.args.get("pickupDays", 7))
        # Pickup normally compares "today" against pickupDays earlier, but a
        # caller can pin the comparison's later end to any past date instead
        # (e.g. "last week"/"last month", not anchored to today).
        as_of = _date_arg("asOf", booking_events._today())
    except ValueError:
        return _error("start/end/asOf must be YYYY-MM-DD and pickupDays a number", 400)
    if end < start or (end - start).days >= MAX_PACE_DAYS:
        return _error(f"Pick an end date on or after the start, at most {MAX_PACE_DAYS} days", 400)
    try:
        options = _pace_options()
        rows = booking_events.pace_table(start.isoformat(), end.isoformat(), today=as_of,
                                         pickup_days=max(1, min(pickup_days, 90)), **options)
    except (ValueError, TypeError) as exc:
        return _error(str(exc), 400)
    return jsonify({"status": "success", "rows": rows, "sync": booking_events.status(),
                    "settings": rms_workspace.get_settings(),
                    "notes": rms_workspace.notes(start.isoformat(), end.isoformat()),
                    "bar": rms_workspace.bar_context(start.isoformat(), end.isoformat())})


@bp.route('/api/rms/pace/pickup-groups', methods=['GET'])
def pace_pickup_groups():
    from ..revenue.rms_reports import pickup_by_dimension
    try:
        start = _date_arg("start", booking_events._today())
        end = _date_arg("end", start + timedelta(days=29))
        pickup_days = int(request.args.get("pickupDays", 7))
        as_of = _date_arg("asOf", booking_events._today())
        limit = request.args.get("limit")
        limit = int(limit) if limit else None
    except ValueError:
        return _error("start/end/asOf must be YYYY-MM-DD, pickupDays/limit numbers", 400)
    dimension = request.args.get("dimension", "market")
    if dimension not in ("market", "company", "nationality", "group"):
        return _error("dimension must be market, company, nationality or group", 400)
    if end < start or (end - start).days >= MAX_PACE_DAYS:
        return _error(f"Pick an end date on or after the start, at most {MAX_PACE_DAYS} days", 400)
    try:
        options = _pace_options()
        rows = pickup_by_dimension(start.isoformat(), end.isoformat(), dimension, today=as_of,
                                   pickup_days=max(1, min(pickup_days, 90)), room_type=options["room_type"],
                                   market_id=options["market_id"], channels=options["channels"],
                                   company_ids=options["company_ids"], nationality_ids=options["nationality_ids"],
                                   group=options["group"])
    except (ValueError, TypeError) as exc:
        return _error(str(exc), 400)
    if limit:
        rows = rows[:limit]
    return jsonify({"status": "success", "rows": rows})


@bp.route('/api/rms/pace/curve', methods=['GET'])
def pace_curve():
    try:
        stay_date = _date_arg("date", None)
        max_lead = int(request.args.get("maxLead", 120))
    except ValueError:
        return _error("date must be YYYY-MM-DD and maxLead a number", 400)
    if stay_date is None:
        return _error("date is required", 400)
    try:
        options = _pace_options()
        range_start = _date_arg("start", stay_date).isoformat()
        curve = booking_events.pace_curve(stay_date.isoformat(), max_lead=max(7, min(max_lead, 365)),
                                           range_start=range_start, **options)
    except (ValueError, TypeError) as exc:
        return _error(str(exc), 400)
    return jsonify({"status": "success", **curve})


@bp.route('/api/rms/sync', methods=['GET'])
def sync_status():
    return jsonify({"status": "success", **booking_events.status()})


@bp.route('/api/rms/sync/history', methods=['GET'])
def sync_history():
    limit = request.args.get('limit', 20, type=int)
    offset = request.args.get('offset', 0, type=int)
    if limit < 1 or offset < 0:
        return _error("limit must be >= 1 and offset must be >= 0", 400)
    return jsonify({"status": "success", **booking_events.sync_history(limit=limit, offset=offset)})


@bp.route('/api/rms/sync', methods=['POST'])
@require_permission('manage_rms_settings')
def start_sync():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return _error("Request body must be an object", 400)
    kind = data.get("kind")
    if kind not in ("backfill", "daily", "weekly"):
        return _error("kind must be backfill, daily or weekly", 400)
    try:
        days = int(data.get("backfillDays", booking_events.DEFAULT_BACKFILL_DAYS))
    except (TypeError, ValueError):
        return _error("backfillDays must be a number", 400)
    if not 30 <= days <= booking_events.MAX_BACKFILL_DAYS:
        return _error(f"backfillDays must be between 30 and {booking_events.MAX_BACKFILL_DAYS}", 400)
    if not booking_events.start_sync(kind, days):
        return _error("A booking sync is already running", 409)
    return jsonify({"status": "success", **booking_events.status()}), 202


def _channels_arg():
    raw = request.args.get("channels")
    if not raw:
        return None
    values = [v for v in raw.split(",") if v]
    return values or None


def _company_ids_arg():
    raw = request.args.get("companyIds")
    if not raw:
        return None
    values = [int(v) for v in raw.split(",") if v]
    return values or None


def _nationality_ids_arg():
    raw = request.args.get("nationalityIds")
    if not raw:
        return None
    values = [int(v) for v in raw.split(",") if v]
    return values or None


def _group_arg():
    raw = request.args.get("group")
    if not raw:
        return None
    if raw not in ("fit", "group"):
        raise ValueError("group must be fit or group")
    return raw


def _pace_options():
    market = request.args.get("marketId")
    if market:
        market = int(market)
    mode = request.args.get("comparison", "weekday")
    custom = request.args.get("comparisonStart") or None
    if mode not in ("weekday", "calendar", "custom"):
        raise ValueError("Unknown comparison mode")
    if mode == "custom":
        if not custom:
            raise ValueError("comparisonStart is required for custom comparisons")
        date.fromisoformat(custom)
    return {"room_type": request.args.get("roomType") or None, "market_id": market,
            "comparison": mode, "comparison_start": custom, "channels": _channels_arg(),
            "company_ids": _company_ids_arg(), "nationality_ids": _nationality_ids_arg(),
            "group": _group_arg()}


@bp.route('/api/rms/settings', methods=['GET', 'PUT'])
def settings():
    if request.method == 'PUT' and 'manage_rms_settings' not in g.current_user.get('permissions', ()):
        return _error("Forbidden", 403)
    try:
        value = rms_workspace.save_settings(request.get_json(silent=True)) if request.method == 'PUT' else rms_workspace.get_settings()
    except (ValueError, TypeError, KeyError) as exc:
        return _error(str(exc), 400)
    return jsonify({"status": "success", "settings": value})


@bp.route('/api/rms/notes/<day>', methods=['PUT'])
@require_permission('manage_rms_notes')
def note(day):
    try:
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            raise ValueError("Request body must be an object")
        value = rms_workspace.save_note(day, body.get("text"))
    except (ValueError, TypeError) as exc:
        return _error(str(exc), 400)
    return jsonify({"status": "success", "note": value})


@bp.route('/api/rms/reports', methods=['GET'])
def reports():
    from ..revenue.rms_reports import build_reports
    try:
        start = _date_arg('start', booking_events._today())
        end = _date_arg('end', start + timedelta(days=29))
        if end < start or (end - start).days >= MAX_PACE_DAYS:
            raise ValueError('Choose a valid range of at most 366 days')
        basis = request.args.get('dateBasis', 'stay')
        if basis not in ('stay', 'booking'):
            raise ValueError('dateBasis must be stay or booking')
        pickup = int(request.args.get('pickupDays', 7))
        if not 1 <= pickup <= 90:
            raise ValueError('pickupDays must be between 1 and 90')
        result = build_reports(start.isoformat(), end.isoformat(), pickup_days=pickup,
                               date_basis=basis, **_pace_options())
    except (ValueError, TypeError) as exc:
        return _error(str(exc), 400)
    return jsonify({'status': 'success', **result})


@bp.route('/api/rms/pace/breakdown', methods=['GET'])
def pace_breakdown():
    from ..revenue.rms_reports import room_rate_breakdown
    try:
        start = _date_arg('start', booking_events._today())
        end = _date_arg('end', start + timedelta(days=29))
        if end < start or (end - start).days >= MAX_PACE_DAYS:
            raise ValueError('Choose a valid range of at most 366 days')
        market = request.args.get('marketId')
        if market:
            market = int(market)
        result = room_rate_breakdown(start.isoformat(), end.isoformat(),
                                     room_type=request.args.get('roomType') or None, market_id=market,
                                     channels=_channels_arg(), company_ids=_company_ids_arg(),
                                     nationality_ids=_nationality_ids_arg(), group=_group_arg())
    except (ValueError, TypeError) as exc:
        return _error(str(exc), 400)
    return jsonify({'status': 'success', **result})


def _online_range():
    start = _date_arg('start', booking_events._today())
    end = _date_arg('end', start + timedelta(days=29))
    if end < start or (end - start).days >= MAX_PACE_DAYS:
        raise ValueError('Choose a valid range of at most 366 days')
    market = request.args.get('marketId')
    market = int(market) if market else rms_online.ONLINE_MARKET_ID
    return start, end, market


@bp.route('/api/rms/online/source', methods=['GET'])
def online_source():
    try:
        start, end, market = _online_range()
        result = rms_online.source_breakdown(start.isoformat(), end.isoformat(), market_id=market,
                                             room_type=request.args.get('roomType') or None,
                                             channels=_channels_arg(), nationality_ids=_nationality_ids_arg(),
                                             group=_group_arg())
    except (ValueError, TypeError) as exc:
        return _error(str(exc), 400)
    return jsonify({'status': 'success', **result})


@bp.route('/api/rms/online/direct-share', methods=['GET'])
def online_direct_share():
    try:
        start, end, market = _online_range()
        result = rms_online.direct_share(start.isoformat(), end.isoformat(), market_id=market,
                                         room_type=request.args.get('roomType') or None,
                                         channels=_channels_arg(), nationality_ids=_nationality_ids_arg(),
                                         group=_group_arg())
    except (ValueError, TypeError) as exc:
        return _error(str(exc), 400)
    return jsonify({'status': 'success', **result})


@bp.route('/api/rms/channel', methods=['GET'])
def channel_mix():
    result = rms_forecast.cached_channel(force=request.args.get("refresh") == "1")
    return jsonify({"status": "success", **result})


@bp.route('/api/rms/briefing', methods=['GET'])
def daily_briefing():
    from ..revenue.revenue_briefing import briefing
    return jsonify({'status': 'success', **briefing()})


@bp.route('/api/rms/what-changed', methods=['GET'])
def what_changed():
    """Why the numbers on the books moved between two snapshots: new,
    cancelled and modified room-nights/revenue per stay-month, the top
    drivers and the biggest single movements (revenue/what_changed.py).
    days (default 1 = since yesterday's sync) or since=YYYY-MM-DD; months ahead (default 6)."""
    from ..revenue import what_changed as wc
    try:
        since = _date_arg("since", None)
        days = int(request.args.get("days", wc.DEFAULT_DAYS))
        months = int(request.args.get("months", wc.DEFAULT_MONTHS))
        result = wc.compute(days=days, since=since, months=months)
    except ValueError as exc:
        return _error(str(exc) or "since must be YYYY-MM-DD and days/months numbers", 400)
    return jsonify({"status": "success", **result})


@bp.route('/api/rms/segments/monthly', methods=['GET'])
def segment_analysis():
    """Market segment x month: on the books vs STLY, LY final and segment
    budget, with each month's biggest drag/gain (rms_reports.segment_by_month)."""
    from ..revenue.rms_reports import segment_by_month
    try:
        today = booking_events._today()
        start = _date_arg('start', today.replace(day=1))
        end = _date_arg('end', start + timedelta(days=150))
        if end < start or (end - start).days >= MAX_PACE_DAYS:
            raise ValueError('Choose a valid range of at most 366 days')
        comparison = request.args.get('comparison', 'weekday')
        result = segment_by_month(start.isoformat(), end.isoformat(), comparison=comparison,
                                  comparison_start=request.args.get('comparisonStart') or None)
    except (ValueError, TypeError) as exc:
        return _error(str(exc), 400)
    return jsonify({'status': 'success', **result})


@bp.route('/api/rms/upsell', methods=['GET'])
def upsell_opportunities():
    """Paid-upgrade opportunities for the next `days` nights (revenue/upsell_spotter.py).
    Read-only; shaped for the MCP and, later, the pre-arrival concierge chat."""
    from ..stop_sale.rules import InventoryUnavailable
    try:
        result = upsell_spotter.opportunities(
            days=int(request.args.get("days", upsell_spotter.DEFAULT_DAYS)),
            price_share=float(request.args.get("share", upsell_spotter.DEFAULT_PRICE_SHARE)),
            full_at=float(request.args.get("fullAt", upsell_spotter.DEFAULT_FULL_AT)),
            target_max_fill=float(request.args.get("targetMaxFill", upsell_spotter.DEFAULT_TARGET_MAX_FILL)),
        )
    except upsell_spotter.UpsellError as exc:
        return _error(str(exc), 400)
    except ValueError:
        return _error("days, share, fullAt and targetMaxFill must be numbers", 400)
    except InventoryUnavailable as exc:
        return _error(str(exc), 503)
    return jsonify({"status": "success", **result})


@bp.route('/api/rms/upsell/arrivals', methods=['GET'])
def upsell_arrivals():
    """Front-office list: today's (or `date`'s) arrivals to pitch an upgrade to,
    with asking/floor prices and any recorded outcome. Read-only, so a reminder
    or the MCP can fetch it."""
    from ..stop_sale.rules import InventoryUnavailable
    try:
        result = upsell_desk.arrivals(
            request.args.get("date") or None,
            asking_share=float(request.args.get("asking", upsell_desk.DEFAULT_ASKING_SHARE)),
            floor_share=float(request.args.get("floor", upsell_desk.DEFAULT_FLOOR_SHARE)),
            full_at=float(request.args.get("fullAt", upsell_spotter.DEFAULT_FULL_AT)),
            target_max_fill=float(request.args.get("targetMaxFill", upsell_spotter.DEFAULT_TARGET_MAX_FILL)),
        )
    except upsell_spotter.UpsellError as exc:
        return _error(str(exc), 400)
    except ValueError:
        return _error("date must be YYYY-MM-DD and asking/floor/fullAt/targetMaxFill numbers", 400)
    except InventoryUnavailable as exc:
        return _error(str(exc), 503)
    return jsonify({"status": "success", **result})


@bp.route('/api/rms/upsell/outcomes', methods=['POST'])
@require_permission('record_upsell_outcomes')
def record_upsell_outcome():
    data = request.get_json(silent=True) or {}
    try:
        record = upsell_desk.record_outcome(data, recorded_by=(getattr(g, "current_user", None) or {}).get("username"))
    except upsell_desk.OutcomeError as exc:
        return _error(str(exc), 400)
    except OSError as exc:
        return _error(f"Could not save the outcome: {exc}", 500)
    return jsonify({"status": "success", "outcome": record})


@bp.route('/api/rms/stay-controls', methods=['GET'])
def stay_control_suggestions():
    """Suggested min stay / CTA / CTD per night (revenue/stay_controls.py).
    Suggestions only - nothing is pushed to the channel manager."""
    try:
        start = _date_arg("start", None)
        end = _date_arg("end", None)
        result = stay_controls.suggest(start, end)
    except ValueError as exc:
        return _error(str(exc) or "start/end must be YYYY-MM-DD", 400)
    return jsonify({"status": "success", **result})


@bp.route('/api/rms/cancellations', methods=['GET'])
def cancellation_history():
    """How often bookings cancel, by channel / lead time / segment / market,
    for reservations arriving in start..end (default: the last 365 days)."""
    try:
        start = _date_arg("start", None)
        end = _date_arg("end", None)
        result = cancellations.history(start, end)
    except ValueError as exc:
        return _error(str(exc) or "start/end must be YYYY-MM-DD", 400)
    return jsonify({"status": "success", **result})


@bp.route('/api/rms/cancellations/outlook', methods=['GET'])
def cancellation_outlook():
    """Expected cancellations among bookings on the books for the next `days` nights (default 30)."""
    try:
        days = int(request.args.get("days", cancellations.DEFAULT_OUTLOOK_DAYS))
    except ValueError:
        return _error("days must be a number", 400)
    return jsonify({"status": "success", **cancellations.outlook(days)})


@bp.route('/api/rms/group-simulation', methods=['GET'])
def group_simulation():
    """What-if for a group block: occupancy, ADR and room revenue with and
    without the group, net of displaced FIT business (revenue/group_simulator.py).
    Read-only, so the MCP can call it too. rooms is one number for every night,
    or comma-separated per night."""
    try:
        arrival = date.fromisoformat(request.args["arrival"])
        departure = date.fromisoformat(request.args["departure"])
        raw_rooms = request.args["rooms"]
        rooms = [int(r) for r in raw_rooms.split(",")] if "," in raw_rooms else int(raw_rooms)
        rate = float(request.args["rate"])
        ancillary = float(request.args.get("ancillary", 0) or 0)
    except KeyError as exc:
        return _error(f"Missing {exc.args[0]} (arrival, departure, rooms and rate are required)", 400)
    except ValueError:
        return _error("arrival/departure must be YYYY-MM-DD, rooms a number (or comma-separated "
                      "per night) and rate/ancillary numbers", 400)
    try:
        result = group_simulator.simulate(arrival, departure, rooms, rate, ancillary_per_room_night=ancillary)
    except group_simulator.SimulationError as exc:
        return _error(str(exc), 400)
    return jsonify({"status": "success", **result})
