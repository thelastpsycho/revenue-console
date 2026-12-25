"""Grouped RMS analysis from observed, PII-free booking versions."""
from .report_cache import cached_report

from collections import defaultdict
from datetime import date, timedelta

from . import booking_events as be
from .rms_workspace import get_settings, net_rate

WEEKDAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']
LEAD_BUCKETS = [(0, 0, 'Same day'), (1, 7, '1–7 days'), (8, 14, '8–14 days'),
                (15, 30, '15–30 days'), (31, 60, '31–60 days'), (61, 90, '61–90 days'),
                (91, 180, '91–180 days'), (181, 100000, '181+ days')]
LOS_BUCKETS = [(1, 1, '1 night'), (2, 3, '2–3 nights'), (4, 7, '4–7 nights'),
               (8, 14, '8–14 nights'), (15, 100000, '15+ nights')]


def _key(r, dimension):
    if dimension == 'market':
        return str(r['market_id']) if r.get('market_id') is not None else 'unassigned'
    if dimension == 'roomType':
        return r.get('type_id') or 'unassigned'
    if dimension == 'company':
        return str(r['company_id']) if r.get('company_id') is not None else (r.get('company') or 'unassigned')
    if dimension == 'nationality':
        # 0 is the PMS's own "not specified" sentinel (same convention as
        # GroupId 0), confirmed to always pair with an empty
        # NationalityDescription - not a real nationality id.
        return str(r['nationality_id']) if r.get('nationality_id') else 'unassigned'
    if dimension == 'group':
        return 'group' if be.is_group(r) else 'fit'
    return r.get('rate_id') or r.get('rate_type') or 'unassigned'


def _nights(r, start, end):
    first = max(start, r['arrival_date'])
    last = min(end, (date.fromisoformat(r['departure_date']) - timedelta(days=1)).isoformat())
    return be._stay_dates(first, (date.fromisoformat(last) + timedelta(days=1)).isoformat()) if first <= last else []


def _blank():
    return {'rooms': 0, 'idrRooms': 0, 'revenue': 0, 'netRevenue': 0}


def _group_days(states, start, end, as_of, dimension, room_type, market_id, rules, channels=None, company_ids=None, fx_rate=None, nationality_ids=None, group=None):
    """Per-day {key: metrics} for [start,end] - computed in one pass instead
    of once per day, so callers needing several days (a comparison range, or
    the market trend) don't rescan every reservation once per day."""
    result = {}
    for r in states.values():
        if not be._active(r, as_of) or not be._matches(r, room_type, market_id, channels, company_ids, nationality_ids, group):
            continue
        nights = _nights(r, start, end)
        if not nights:
            continue
        key = _key(r, dimension)
        rate = be._idr_rate(r, fx_rate)
        for day in nights:
            b = result.setdefault(day, defaultdict(_blank))[key]
            b['rooms'] += 1
            if rate is not None:
                b['idrRooms'] += 1
                b['revenue'] += rate
                b['netRevenue'] += net_rate(rate, r.get('rate_type'), day, rules, r.get('rate_id'))
    return {day: dict(keys) for day, keys in result.items()}


def _group(states, start, end, as_of, dimension, room_type, market_id, rules, channels=None, company_ids=None, fx_rate=None, nationality_ids=None, group=None):
    totals = defaultdict(_blank)
    for day_buckets in _group_days(states, start, end, as_of, dimension, room_type, market_id, rules, channels, company_ids, fx_rate, nationality_ids, group).values():
        for key, metrics in day_buckets.items():
            for k, v in metrics.items():
                totals[key][k] += v
    return dict(totals)


@cached_report
def room_rate_breakdown(start, end, room_type=None, market_id=None, channels=None, company_ids=None, nationality_ids=None, group=None):
    """Current on-the-books nights/revenue by room type, nested by rate plan -
    the Booking.com-style 'breakdown by room and rate' table."""
    today = be._today().isoformat()
    states = be.state_as_of(be.version_history([(start, end)]), today)
    settings = get_settings()
    rules, fx_rate = settings['revenueRules'], settings['usdIdrRate']
    totals = defaultdict(_blank)
    for r in states.values():
        if not be._active(r, today) or not be._matches(r, room_type, market_id, channels, company_ids, nationality_ids, group):
            continue
        nights = _nights(r, start, end)
        if not nights:
            continue
        key = (r.get('type_id') or 'unassigned', r.get('rate_id') or r.get('rate_type') or 'unassigned')
        b = totals[key]
        b['rooms'] += len(nights)
        rate = be._idr_rate(r, fx_rate)
        if rate is not None:
            b['idrRooms'] += len(nights)
            b['revenue'] += rate * len(nights)
            b['netRevenue'] += sum(net_rate(rate, r.get('rate_type'), day, rules, r.get('rate_id')) for day in nights)
    room_types = {}
    for (type_id, rate_id), metrics in totals.items():
        rt = room_types.setdefault(type_id, {'id': type_id, 'ratePlans': [], **_blank()})
        for k in metrics:
            rt[k] += metrics[k]
        rt['ratePlans'].append({'id': rate_id, **metrics})
    grand = _blank()
    for rt in room_types.values():
        for k in grand:
            grand[k] += rt[k]
        rt['ratePlans'].sort(key=lambda r: -r['rooms'])
    return {'roomTypes': sorted(room_types.values(), key=lambda r: -r['rooms']), 'total': grand}


GROUP_LABELS = {'group': 'Group', 'fit': 'FIT'}


@cached_report
def pickup_by_dimension(start, end, dimension, pickup_days=7, today=None, room_type=None, market_id=None, channels=None, company_ids=None, nationality_ids=None, group=None):
    """Net pickup by market segment, company, nationality or FIT/Group over
    [start,end]: the same before/now OTB split pace_table() uses for its one
    flattened total, grouped by `dimension` instead - "which segments/
    companies/nationalities/group bookings brought the pickup" rather than
    just the whole-hotel number."""
    today = today or be._today()
    history = be.version_history([(start, end)])
    settings = get_settings()
    rules, fx_rate = settings['revenueRules'], settings['usdIdrRate']
    current_day, prior_day = today.isoformat(), (today - timedelta(days=pickup_days)).isoformat()
    current, previous = be.state_as_of(history, current_day), be.state_as_of(history, prior_day)
    now = _group(current, start, end, current_day, dimension, room_type, market_id, rules, channels, company_ids, fx_rate, nationality_ids, group)
    before = _group(previous, start, end, prior_day, dimension, room_type, market_id, rules, channels, company_ids, fx_rate, nationality_ids, group)
    names = dict(GROUP_LABELS) if dimension == 'group' else {}
    for r in list(current.values()) + list(previous.values()):
        key = _key(r, dimension)
        if key in names:
            continue
        label = {'company': r.get('company'), 'nationality': r.get('nationality')}.get(dimension, r.get('market'))
        names[key] = label or ('Unassigned' if key == 'unassigned' else key)
    rows = []
    for key in set(now) | set(before):
        n, b = now.get(key, _blank()), before.get(key, _blank())
        rows.append({
            'id': key, 'name': names.get(key, 'Unassigned' if key == 'unassigned' else key),
            'rooms': n['rooms'], 'idrRooms': n['idrRooms'], 'revenue': n['revenue'], 'netRevenue': n['netRevenue'],
            'pickupRooms': n['rooms'] - b['rooms'], 'pickupRevenue': n['revenue'] - b['revenue'],
            'pickupNetRevenue': n['netRevenue'] - b['netRevenue'],
        })
    rows.sort(key=lambda row: (-row['pickupRooms'], -row['pickupRevenue']))
    return rows


@cached_report
def build_reports(start, end, room_type=None, market_id=None, comparison='weekday',
                  comparison_start=None, pickup_days=7, date_basis='stay', channels=None, company_ids=None,
                  nationality_ids=None, group=None):
    from . import rms_budget
    today = be._today().isoformat()
    # Segment budget has no room-type dimension and is tied to stay dates,
    # not booking-creation dates, so neither filter leaves a matching figure.
    budget_by_market = {} if room_type or date_basis != 'stay' else rms_budget.segment_totals(start, end, basis='gross')
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    comparison_days = [(first + timedelta(days=i), be.comparison_date(first + timedelta(days=i), comparison, comparison_start, start))
                       for i in range((last - first).days + 1)]
    ranges = [(start, end), (min(d.isoformat() for _, d in comparison_days), max(d.isoformat() for _, d in comparison_days))]
    # Booking-date analysis needs bookings outside the selected stay-date range.
    history = be.version_history(None if date_basis == 'booking' else ranges)
    states = be.state_as_of(history, today)
    settings = get_settings()
    rules, fx_rate = settings['revenueRules'], settings['usdIdrRate']
    with be._db_lock, be._db() as conn:
        coverage = be._get_meta(conn, 'backfillFrom')
    quality = be._quality(today, coverage, history)
    prior = {n: be.state_as_of(history, (be._today() - timedelta(days=n)).isoformat())
             for n in sorted(set([1, 7, 30, pickup_days]))}
    names = {str(r['market_id']): r.get('market') or str(r['market_id']) for versions in history.values()
             for _, r in versions if r.get('market_id') is not None}
    company_names = {str(r['company_id']): r.get('company') or str(r['company_id']) for versions in history.values()
                     for _, r in versions if r.get('company_id') is not None}
    nationality_names = {str(r['nationality_id']): r.get('nationality') or str(r['nationality_id']) for versions in history.values()
                         for _, r in versions if r.get('nationality_id') is not None}
    names_by_dimension = {'company': company_names, 'nationality': nationality_names, 'group': GROUP_LABELS}
    # as_of/quality only depend on the (current_day, matched_day) shift, not on
    # dimension - comparison_date is a fixed shift for weekday/custom modes and
    # only drifts by a leap day for calendar mode, so this is usually one group
    # covering the whole range. Computed once and reused across dimensions.
    as_of_groups = {}
    for current_day, matched_day in comparison_days:
        as_of = (be._today() - (current_day - matched_day)).isoformat()
        as_of_groups.setdefault(as_of, []).append(matched_day.isoformat())
    quality_by_as_of = {as_of: (be._quality(as_of, coverage, history) if as_of <= today else 'unavailable')
                       for as_of in as_of_groups}

    # Market trend uses a single as-of (today) for every day, so it's batched
    # the same way, computed once instead of once per day.
    trend = []
    trend_days = _group_days(states, start, end, today, 'market', room_type, market_id, rules, channels, company_ids, fx_rate, nationality_ids, group)
    for current_day, _ in comparison_days:
        day = current_day.isoformat()
        for key, metrics in trend_days.get(day, {}).items():
            trend.append({'date': day, 'id': key, 'name': names.get(key, 'Unassigned' if key == 'unassigned' else key), **metrics})

    production = {}
    state_cache = {}
    for dimension in ['market', 'roomType', 'ratePlan', 'company', 'nationality', 'group']:
        cur = _group(states, start, end, today, dimension, room_type, market_id, rules, channels, company_ids, fx_rate, nationality_ids, group)
        before = {n: _group(s, start, end, (be._today() - timedelta(days=n)).isoformat(), dimension, room_type, market_id, rules, channels, company_ids, fx_rate, nationality_ids, group)
                  for n, s in prior.items()}
        comp = defaultdict(_blank)
        quality_values = set()
        for as_of, matched_list in as_of_groups.items():
            q = quality_by_as_of[as_of]
            quality_values.add(q)
            if q == 'unavailable':
                continue
            if as_of not in state_cache:
                state_cache[as_of] = be.state_as_of(history, as_of)
            grouped_days = _group_days(state_cache[as_of], min(matched_list), max(matched_list), as_of,
                                       dimension, room_type, market_id, rules, channels, company_ids, fx_rate, nationality_ids, group)
            for matched in matched_list:
                for key, metrics in grouped_days.get(matched, {}).items():
                    for metric, value in metrics.items(): comp[key][metric] += value
        comparison_quality = 'unavailable' if 'unavailable' in quality_values else 'estimated' if 'estimated' in quality_values else 'observed'
        keys = set(cur) | set(comp)
        for values in before.values(): keys.update(values)
        cutoff = (be._today() - timedelta(days=pickup_days)).isoformat()
        new_by_key = defaultdict(int)
        for r in states.values():
            if r['reservation_date'] > cutoff and be._active(r, today) and be._matches(r, room_type, market_id, channels, company_ids, nationality_ids, group):
                new_by_key[_key(r, dimension)] += len(_nights(r, start, end))
        cancelled_by_key = defaultdict(int)
        for rid, r in prior[pickup_days].items():
            if (be._active(r, cutoff) and be._matches(r, room_type, market_id, channels, company_ids, nationality_ids, group)
                    and rid in states and not be._active(states[rid], today)):
                cancelled_by_key[_key(r, dimension)] += len(_nights(r, start, end))
        group_rows = []
        for key in keys:
            metrics = cur.get(key, _blank())
            pickup = {}
            for n, values in before.items():
                q = be._quality((be._today() - timedelta(days=n)).isoformat(), coverage, history)
                pickup[str(n)] = {'rooms': metrics['rooms'] - values.get(key, _blank())['rooms'] if q != 'unavailable' else None, 'quality': q}
            new, cancelled = new_by_key.get(key, 0), cancelled_by_key.get(key, 0)
            net = pickup[str(pickup_days)]['rooms']
            group_rows.append({'id': key, 'name': names_by_dimension.get(dimension, names).get(key, 'Unassigned' if key == 'unassigned' else key)
                               if dimension in ('market', 'company', 'nationality', 'group') else key,
                               **{k: v if quality != 'unavailable' else None for k, v in metrics.items()},
                               'pickup': pickup, 'newRooms': new if net is not None else None,
                               'cancelledRooms': cancelled if net is not None else None,
                               'amendedRooms': net - new + cancelled if net is not None else None,
                               'comparison': dict(comp.get(key, _blank())) if comparison_quality != 'unavailable' else None,
                               'comparisonQuality': comparison_quality,
                               'budget': budget_by_market.get(key) if dimension == 'market' else None})
        production[dimension] = sorted(group_rows, key=lambda r: (-(r['rooms'] or 0), r['name']))
    eligible = [r for r in states.values() if be._matches(r, room_type, market_id, channels, company_ids, nationality_ids, group) and
                (start <= r['reservation_date'] <= end if date_basis == 'booking' else bool(_nights(r, start, end)))]
    # _active() already excludes cancelled/tentative/queue/no-show bookings.
    active = [r for r in eligible if be._active(r, today)]
    def distribution(buckets, measure):
        return [{'label': label, 'bookings': sum(low <= measure(r) <= high for r in active)} for low, high, label in buckets]
    lead = lambda r: (date.fromisoformat(r['arrival_date']) - date.fromisoformat(r['reservation_date'])).days
    los = lambda r: (date.fromisoformat(r['departure_date']) - date.fromisoformat(r['arrival_date'])).days
    weekdays = [{'label': day, 'booked': sum(date.fromisoformat(r['reservation_date']).weekday() == i for r in active),
                 'arrivals': sum(date.fromisoformat(r['arrival_date']).weekday() == i for r in active)} for i, day in enumerate(WEEKDAYS)]
    losses = []
    for key in sorted({_key(r, 'market') for r in eligible}):
        bookings = [r for r in eligible if _key(r, 'market') == key]
        losses.append({'id': key, 'name': names.get(key, 'Unassigned' if key == 'unassigned' else key), 'bookings': len(bookings),
                       'cancelled': sum(r['status'] == be.CANCELLED for r in bookings),
                       'noShows': sum(r['status'] == 'N' for r in bookings)})
    return {'start': start, 'end': end, 'quality': quality, 'production': production, 'marketTrend': trend,
            'behaviour': {'dateBasis': date_basis, 'bookings': len(active), 'allBookings': len(eligible),
                          'leadTime': distribution(LEAD_BUCKETS, lead), 'lengthOfStay': distribution(LOS_BUCKETS, los),
                          'invalidLeadTime': sum(lead(r) < 0 for r in active),
                          'averageLeadTime': sum(lead(r) for r in active if lead(r) >= 0) / sum(lead(r) >= 0 for r in active) if any(lead(r) >= 0 for r in active) else None,
                          'averageLengthOfStay': sum(los(r) for r in active) / len(active) if active else None,
                          'weekdays': weekdays, 'losses': losses},
            'unavailable': [
                {'report': 'Promotion effectiveness and net channel contribution', 'reason': 'Requires verified promotion mapping and commission/cost data; rate-plan production is available.'},
                {'report': 'Audited actuals and forecast accuracy', 'reason': 'Requires verified final actuals and a history of forecast snapshots.'}]}


def _month_windows(start, end):
    """[(month 'YYYY-MM', window start, window end)] covering start..end,
    each clipped to the range (so a partial first/last month stays partial)."""
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    out, cur = [], first.replace(day=1)
    while cur <= last:
        nxt = (cur.replace(day=28) + timedelta(days=4)).replace(day=1)
        out.append((cur.strftime('%Y-%m'), max(cur, first).isoformat(), min(nxt - timedelta(days=1), last).isoformat()))
        cur = nxt
    return out


def _adr(m):
    return m['revenue'] / m['idrRooms'] if m and m.get('idrRooms') else None


def _change(cur, ref, key):
    if ref is None or cur is None:
        return None
    return cur.get(key, 0) - (ref.get(key) or 0)


@cached_report
def segment_by_month(start, end, comparison='weekday', comparison_start=None):
    """Market segment x month: room-nights, ADR and gross room revenue on the
    books today, vs same time last year (STLY), vs how last year finished
    (LY final) and vs the segment budget - plus each month's biggest drag and
    biggest gain, so a soft month shows which segment is pulling it down.

    Reuses the same grouping (_group_days, market dimension) and comparison
    rules (comparison_date, as-of shift, quality flags) as build_reports().
    LY final is the comparison period's books as of its own last night (or
    yesterday, if that's later than today) - i.e. what it finished on,
    ignoring post-stay corrections."""
    from . import rms_budget
    today_d = be._today()
    today = today_d.isoformat()
    settings = get_settings()
    rules, fx_rate = settings['revenueRules'], settings['usdIdrRate']
    windows = _month_windows(start, end)
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    cmp_first = be.comparison_date(first, comparison, comparison_start, start)
    cmp_last = be.comparison_date(last, comparison, comparison_start, start)
    history = be.version_history([(start, end), (cmp_first.isoformat(), cmp_last.isoformat())])
    states = be.state_as_of(history, today)
    with be._db_lock, be._db() as conn:
        coverage = be._get_meta(conn, 'backfillFrom')
    names = {str(r['market_id']): r.get('market') or str(r['market_id']) for versions in history.values()
             for _, r in versions if r.get('market_id') is not None}
    state_cache = {}

    def states_at(as_of):
        if as_of not in state_cache:
            state_cache[as_of] = be.state_as_of(history, as_of)
        return state_cache[as_of]

    months = []
    for month, ms, me in windows:
        ms_d, me_d = date.fromisoformat(ms), date.fromisoformat(me)
        cur = _group(states, ms, me, today, 'market', None, None, rules, fx_rate=fx_rate)
        c_start = be.comparison_date(ms_d, comparison, comparison_start, start)
        c_end = be.comparison_date(me_d, comparison, comparison_start, start)
        # STLY: the comparison period as it stood the same number of days before it.
        stly_as_of = (today_d - (ms_d - c_start)).isoformat()
        stly_quality = be._quality(stly_as_of, coverage, history) if stly_as_of <= today else 'unavailable'
        stly = (_group(states_at(stly_as_of), c_start.isoformat(), c_end.isoformat(), stly_as_of, 'market', None, None,
                       rules, fx_rate=fx_rate) if stly_quality != 'unavailable' else None)
        final_as_of = min(c_end, today_d - timedelta(days=1)).isoformat()
        final_quality = be._quality(final_as_of, coverage, history) if c_end < today_d else 'unavailable'
        final = (_group(states_at(final_as_of), c_start.isoformat(), c_end.isoformat(), final_as_of, 'market', None, None,
                        rules, fx_rate=fx_rate) if final_quality != 'unavailable' else None)
        budget = rms_budget.segment_totals(ms, me, basis='gross')
        keys = set(cur) | set(stly or {}) | set(final or {}) | set(budget)
        rows = []
        for key in keys:
            m = cur.get(key, _blank())
            s = (stly or {}).get(key, _blank()) if stly is not None else None
            f = (final or {}).get(key, _blank()) if final is not None else None
            b = budget.get(key)
            rows.append({
                'id': key,
                'name': names.get(key, 'Unassigned' if key == 'unassigned' else key),
                'rooms': m['rooms'], 'revenue': m['revenue'], 'adr': _adr(m),
                'stly': {'rooms': s['rooms'], 'revenue': s['revenue'], 'adr': _adr(s)} if s is not None else None,
                'lyFinal': {'rooms': f['rooms'], 'revenue': f['revenue'], 'adr': _adr(f)} if f is not None else None,
                'budget': {'rooms': b['rooms'], 'revenue': b['revenue'],
                           'adr': b['revenue'] / b['rooms'] if b.get('rooms') else None} if b else None,
                'vsStly': {'rooms': _change(m, s, 'rooms'), 'revenue': _change(m, s, 'revenue')} if s is not None else None,
                'vsBudget': {'rooms': _change(m, b, 'rooms'), 'revenue': _change(m, b, 'revenue')} if b else None,
            })
        rows.sort(key=lambda r: (-(r['revenue'] or 0), r['name']))

        def extreme(field, pick):
            cands = [r for r in rows if r[field] and r[field]['revenue'] is not None]
            if not cands:
                return None
            r = pick(cands, key=lambda x: x[field]['revenue'])
            if (pick is min and r[field]['revenue'] >= 0) or (pick is max and r[field]['revenue'] <= 0):
                return None
            return {'id': r['id'], 'name': r['name'], 'revenue': r[field]['revenue'], 'rooms': r[field]['rooms']}

        def total(part):
            return {k: sum((r[part] or {}).get(k) or 0 for r in rows) for k in ('rooms', 'revenue')}
        tot_cur = {'rooms': sum(r['rooms'] for r in rows), 'revenue': sum(r['revenue'] for r in rows)}
        months.append({
            'month': month, 'start': ms, 'end': me, 'partial': ms_d.day != 1 or (me_d + timedelta(days=1)).day != 1,
            'stlyQuality': stly_quality, 'lyFinalQuality': final_quality, 'hasBudget': bool(budget),
            'total': tot_cur,
            'totalStly': total('stly') if stly is not None else None,
            'totalLyFinal': total('lyFinal') if final is not None else None,
            'totalBudget': total('budget') if budget else None,
            'segments': rows,
            'biggestDragVsStly': extreme('vsStly', min), 'biggestGainVsStly': extreme('vsStly', max),
            'biggestDragVsBudget': extreme('vsBudget', min), 'biggestGainVsBudget': extreme('vsBudget', max),
        })
    return {'start': start, 'end': end, 'comparison': comparison, 'quality': be._quality(today, coverage, history),
            'months': months,
            'basis': 'Gross room revenue in IDR (USD converted at the configured rate); ADR over IDR-priced room-nights.'}
