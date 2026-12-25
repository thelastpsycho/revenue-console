"""Revenue Console MCP server - read-only access to the console's data for Claude.

This is a thin client of the Flask backend: every tool is one or two GET
requests against the existing /api endpoints, made with a dedicated
read-only service account. Nothing here opens the SQLite files directly, so
the backend's in-process locks, report caches and forecast leases keep
working exactly as they do for the web UI, and no tool can change PMS,
D-EDGE, allotments, BAR or emails.

Transports
  stdio            python server.py                (Claude Desktop / Claude Code on one machine)
  streamable HTTP  python server.py --http         (remote connector, e.g. behind the Cloudflare tunnel)

Each personal API key (minted from the console's MCP Access page - any logged-in
account, no permissions needed since every tool here only reads) carries exactly its
owner's existing permissions. Remote callers send their own key per request as
"Authorization: Bearer <key>" - this server has no identity of its own and never caches
one, so creating/rotating/revoking a key on that page takes effect on a caller's very
next call, with no server restart. Local stdio runs have no per-request header to carry
a key, so they fall back to REVENUE_CONSOLE_API_KEY from the environment instead.

A caller can also get that same kind of key through a real "Sign in" instead of
pasting one: when REVENUE_CONSOLE_PUBLIC_URL is set, this server advertises OAuth
discovery (RFC 9728) pointing at the Flask backend's own Authorization Server
(backend/app/routes/oauth_routes.py) and 401-challenges requests with no
Authorization header at all. The backend mints the resulting access_token as, under
the hood, exactly the kind of personal key described above - this server still never
validates a token itself, that's still the backend's job on every call.

Environment
  REVENUE_CONSOLE_URL        backend base URL (default http://backend:5666; through the
                             tunnel use the console's public URL - nginx proxies /api)
  REVENUE_CONSOLE_API_KEY    stdio-only fallback key, used when there's no per-request
                             Authorization header to forward (i.e. never for --http)
  REVENUE_CONSOLE_PUBLIC_URL optional, --http only: the backend's public URL, advertised
                             as the OAuth Authorization Server for "Sign in" connector
                             setup. Leave unset to keep the manual-header-only flow.
  MCP_ACCESS_TOKEN      required for --http; gates the URL /<token>/mcp - the
                        Authorization header is reserved for a caller's personal key,
                        so (unlike before) this token is no longer also accepted there
  MCP_ALLOWED_HOSTS     comma-separated public hostnames for --http (Host-header check);
                        the first entry also becomes this server's own OAuth "resource" URL
  MCP_PORT              --http port (default 8765)
"""
from __future__ import annotations

import argparse
import hmac
import json
import os
from datetime import date
from typing import Any, Literal

import httpx
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import Icon, ToolAnnotations

INSTRUCTIONS = """\
Read-only data from Revenue Console, the revenue/inventory system for The Anvaya
Beach Resort Bali (493 rooms, Kuta). Dates are YYYY-MM-DD in hotel time (Asia/Makassar).

OCCUPANCY RULE - always the PMS figure
- Occupancy % is ALWAYS the PMS's own ReportForecastOccupancy (roomsSold /
  roomCount): get_occupancy, or the "occupancy" / "pmsOccupancy" fields in
  get_pace and get_revenue_briefing. NEVER compute occupancy as rooms / capacity
  from pace or reports: "rooms" counts every confirmed reservation, including
  ones the PMS hasn't assigned a room to yet, and reads 3-6 points too high.
- If a row's occupancySource is "inventory" (last pipeline run, PMS fetch still
  pending) say so; if occupancy is null, say it's unavailable - don't fill it in.

Where the numbers come from
- Bookings / pace / pickup / reports come from booking_events.db, an append-only
  cache of PMS master folios. Revenue is GROSS room-rate revenue in IDR, with USD
  bookings converted at the configured mid rate; "netRevenue" applies the
  configured tax/service/breakfast rules. Rooms are room-nights.
- Every figure carries a quality flag: "observed" (real snapshot), "estimated"
  (reconstructed before the cache existed) or "unavailable" (null). Say so when a
  comparison is estimated, and never invent a value for a null.
- "stly" = same time last year (on-the-books at the equivalent lead time);
  "lyFinal" = how last year's comparison date actually finished.
- Budget figures are segment budgets; they disappear when filtering by room
  type, channel or company because the budget has no such dimension.
- Inventory, yield allocation and stop-sale come from the last pipeline run;
  call get_data_health first if freshness matters.

Start with get_revenue_briefing for "how are we doing", get_occupancy for
occupancy by date, get_pace for a date range, get_pickup_by_group for "who
booked", and list_filters to turn names (market, company, room type, channel)
into the ids other tools take.
"""

DEFAULT_URL = "http://backend:5666"
READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
MAX_RANGE_DAYS = 366
# How long get_pace/get_occupancy let the backend wait for a PMS occupancy fetch.
OCCUPANCY_WAIT_SECONDS = 45
# A client (e.g. claude.ai) fetches this itself, so it must be the console's
# public URL, never the internal docker-network REVENUE_CONSOLE_URL.
ICON_URL = "https://revcon.krisnatha.com/favicon.svg"

Comparison = Literal["weekday", "calendar", "custom"]


class ConsoleError(ToolError):
    """A backend error worth showing to the model as-is."""


class ConsoleClient:
    """Forwards whatever Authorization a caller sends on every request - no
    identity of its own, no session cookie, login step, or CSRF handling
    needed. `default_api_key` only covers stdio, where there's no per-request
    header to forward."""

    def __init__(self, base_url: str, default_api_key: str = "",
                 transport: httpx.AsyncBaseTransport | None = None):
        self.base_url = base_url.rstrip("/")
        self.default_api_key = default_api_key
        self._transport = transport
        self._client: httpx.AsyncClient | None = None

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                base_url=self.base_url, timeout=httpx.Timeout(120, connect=10),
                transport=self._transport, follow_redirects=False)
        return self._client

    async def get(self, path: str, params: dict[str, Any] | None = None,
                  auth: str | None = None) -> dict[str, Any]:
        """auth is the caller's own `Authorization` header value, forwarded
        as-is (never inspected or trusted here - the backend is the one
        authority that verifies it). Falls back to a stdio-only default key
        when there's no such header (auth is None on that transport)."""
        auth = auth or (f"Bearer {self.default_api_key}" if self.default_api_key else None)
        if not auth:
            raise ConsoleError(
                "No Revenue Console credential available - remote callers must send "
                "Authorization: Bearer <personal key> (from the MCP Access page); a "
                "local stdio run must set REVENUE_CONSOLE_API_KEY")
        params = {k: v for k, v in (params or {}).items() if v is not None and v != ""}
        try:
            resp = await self._http().get(path, params=params, headers={"Authorization": auth})
        except httpx.HTTPError as exc:
            raise ConsoleError(f"Revenue Console is unreachable at {self.base_url}: {exc}") from exc
        if resp.status_code == 401:
            raise ConsoleError("Revenue Console rejected the API key (missing, wrong, expired, or revoked)")
        if resp.status_code != 200:
            raise ConsoleError(f"{path} returned {resp.status_code}: {_message(resp)}")
        body = resp.json()
        body.pop("status", None)
        return body

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()


def _forwarded_auth(ctx: Context) -> str | None:
    """The caller's own Authorization header, when the transport has one
    (streamable HTTP). None on stdio, where ctx.headers is always None."""
    headers = ctx.headers
    if not headers:
        return None
    for key, value in headers.items():
        if key.lower() == "authorization":
            return value
    return None


def _message(resp: httpx.Response) -> str:
    try:
        return resp.json().get("message") or resp.text[:200]
    except ValueError:
        return resp.text[:200]


def _csv(values: list[Any] | None) -> str | None:
    return ",".join(str(v) for v in values) if values else None


def _check_range(start: str | None, end: str | None) -> None:
    try:
        s = date.fromisoformat(start) if start else None
        e = date.fromisoformat(end) if end else None
    except ValueError as exc:
        raise ConsoleError("Dates must be YYYY-MM-DD") from exc
    if s and e and (e < s or (e - s).days >= MAX_RANGE_DAYS):
        raise ConsoleError(f"end must be on or after start and the range at most {MAX_RANGE_DAYS} days")


def _filters(room_type, market_id, channels, company_ids, comparison=None, comparison_start=None,
            nationality_ids=None, group=None):
    return {"roomType": room_type, "marketId": market_id, "channels": _csv(channels),
            "companyIds": _csv(company_ids), "comparison": comparison, "comparisonStart": comparison_start,
            "nationalityIds": _csv(nationality_ids), "group": group}


def _by_date(rows: list[dict[str, Any]], start: str | None, end: str | None, key: str = "Date") -> list[dict[str, Any]]:
    _check_range(start, end)
    out = []
    for row in rows:
        day = str(row.get(key) or "")[:10]
        if start and day < start:
            continue
        if end and day > end:
            continue
        out.append({**row, key: day})
    return out


def build_server(client: ConsoleClient) -> MCPServer:
    mcp = MCPServer(name="revenue-console", title="Revenue Console (The Anvaya)",
                    instructions=INSTRUCTIONS, version="1.0.0",
                    icons=[Icon(src=ICON_URL, mime_type="image/svg+xml")])

    # ---- RMS: briefing, pace, pickup -------------------------------------------------

    @mcp.tool(annotations=READ_ONLY)
    async def get_revenue_briefing(ctx: Context) -> dict[str, Any]:
        """Whole-hotel briefing for the next 7 and 30 days: rooms on the books, occupancy,
        gross revenue, net ADR (net of breakfast/tax-service rules), 7-day pickup, budget
        gap vs same time last year, plus the dates that need attention (high occupancy,
        behind last year with weak pickup, negative pickup) and any data-freshness
        warnings. Best first call for "how are we doing"."""
        return await client.get("/api/rms/briefing", auth=_forwarded_auth(ctx))

    @mcp.tool(annotations=READ_ONLY)
    async def get_pace(ctx: Context, start: str | None = None, end: str | None = None, pickup_days: int = 7,
                       as_of: str | None = None, comparison: Comparison = "weekday",
                       comparison_start: str | None = None, room_type: str | None = None,
                       market_id: int | None = None, channels: list[str] | None = None,
                       company_ids: list[int] | None = None, nationality_ids: list[int] | None = None,
                       group: Literal["fit", "group"] | None = None) -> dict[str, Any]:
        """Day-by-day pace for stay dates start..end (default: today + 29 days, max 366).

        Per date: rooms, revenue, netRevenue, idrRooms (rooms with a usable IDR rate),
        pickupRooms/pickupRevenue over the last `pickup_days` (new/cancelled breakdown),
        stlyRooms/stlyRevenue (same time last year), lyFinalRooms/lyFinalRevenue,
        budgetRooms/budgetRevenue, and quality flags. Also returns booking-sync status,
        the operator's day notes and BAR context for the range.

        Occupancy %: use each row's "occupancy" (PMS roomsSold/roomCount, with
        occupancySource "pms"; pmsRoomsSold/pmsRoomCount carry the raw figures). It is
        whole-hotel only - null under any filter below. NEVER compute occupancy as
        rooms/capacity: "rooms" counts every confirmed reservation, including ones the
        PMS hasn't assigned a room to yet, so that ratio reads 3-6 points too high.
        "rooms" is on-the-books demand for pickup/STLY comparisons, not occupancy.

        comparison: "weekday" = same weekday 364 days earlier, "calendar" = same date,
        "custom" = range starting at comparison_start. as_of pins the pickup window's
        later end to a past date (e.g. pickup during last week). Filters: room_type
        (type code), market_id, channels (channel bucket ids), company_ids, nationality_ids
        - get ids from list_filters. group: "fit" or "group" (group block bookings) -
        nationality is blank/"unassigned" until check-in on bookings still on the books."""
        _check_range(start, end)
        auth = _forwarded_auth(ctx)
        body = await client.get("/api/rms/pace", {
            "start": start, "end": end, "pickupDays": pickup_days, "asOf": as_of,
            **_filters(room_type, market_id, channels, company_ids, comparison, comparison_start,
                      nationality_ids, group)}, auth=auth)
        whole_hotel = not (room_type or market_id or channels or company_ids or nationality_ids or group)
        if whole_hotel:
            await _fill_pms_occupancy(body.get("rows") or [], auth)
        return body

    async def _fill_pms_occupancy(rows: list[dict[str, Any]], auth: str | None) -> None:
        """Pace can come back before the backend's PMS occupancy fetch finishes.
        Block on /api/rms/occupancy (which waits for the PMS) and fill those rows,
        so the model always gets the PMS figure rather than reaching for rooms/capacity."""
        gaps = [r for r in rows if r.get("occupancySource") != "pms" and r.get("date")]
        if not gaps:
            return
        days = sorted(r["date"] for r in gaps)
        occ = await client.get("/api/rms/occupancy", {"start": days[0], "end": days[-1],
                                                      "wait": OCCUPANCY_WAIT_SECONDS}, auth=auth)
        by_date = {r["date"]: r for r in occ.get("rows", []) if r.get("source") == "pms"}
        for r in gaps:
            pms = by_date.get(r["date"])
            if pms:
                r.update({"pmsRoomsSold": pms["roomsSold"], "pmsRoomCount": pms["roomCount"],
                          "pmsOccupancy": pms["occupancy"], "occupancy": pms["occupancy"],
                          "occupancySource": "pms"})

    @mcp.tool(annotations=READ_ONLY)
    async def get_occupancy(ctx: Context, start: str | None = None, end: str | None = None) -> dict[str, Any]:
        """Whole-hotel occupancy % per stay date, straight from the PMS
        (ReportForecastOccupancy roomsSold / roomCount) - THE occupancy figure for
        this hotel; use it for any occupancy question, threshold check (e.g. 75%/85%
        close-out rules) or report. Default range: today + 29 days, max 366. Waits for
        the PMS if its cache is still loading; a null occupancy means the PMS has no
        figure for that date - report it as unavailable, never estimate it."""
        _check_range(start, end)
        return await client.get("/api/rms/occupancy", {"start": start, "end": end,
                                                       "wait": OCCUPANCY_WAIT_SECONDS},
                                auth=_forwarded_auth(ctx))

    @mcp.tool(annotations=READ_ONLY)
    async def get_pickup_by_group(ctx: Context, start: str | None = None, end: str | None = None,
                                  dimension: Literal["market", "company", "nationality", "group"] = "market",
                                  pickup_days: int = 7, as_of: str | None = None, limit: int | None = 20,
                                  room_type: str | None = None, market_id: int | None = None,
                                  channels: list[str] | None = None,
                                  company_ids: list[int] | None = None,
                                  nationality_ids: list[int] | None = None,
                                  group: Literal["fit", "group"] | None = None) -> dict[str, Any]:
        """Who drove pickup: rooms/revenue picked up over the last `pickup_days` for stay
        dates start..end, grouped by market segment, company (travel agent / OTA /
        corporate account), nationality, or FIT vs group-block bookings, largest first.
        Use for "who booked last week for December"."""
        _check_range(start, end)
        return await client.get("/api/rms/pace/pickup-groups", {
            "start": start, "end": end, "dimension": dimension, "pickupDays": pickup_days,
            "asOf": as_of, "limit": limit,
            **_filters(room_type, market_id, channels, company_ids, nationality_ids=nationality_ids, group=group)},
            auth=_forwarded_auth(ctx))

    @mcp.tool(annotations=READ_ONLY)
    async def get_booking_curve(ctx: Context, stay_date: str, max_lead: int = 120, room_type: str | None = None,
                                market_id: int | None = None, channels: list[str] | None = None,
                                company_ids: list[int] | None = None, nationality_ids: list[int] | None = None,
                                group: Literal["fit", "group"] | None = None) -> dict[str, Any]:
        """Booking curve for one stay date: rooms and revenue on the books at each lead
        time (days before arrival, up to max_lead, 7-365) for this year and the comparison
        date last year. Use to judge whether a date is building ahead of or behind LY."""
        return await client.get("/api/rms/pace/curve", {
            "date": stay_date, "maxLead": max_lead,
            **_filters(room_type, market_id, channels, company_ids, nationality_ids=nationality_ids, group=group)},
            auth=_forwarded_auth(ctx))

    @mcp.tool(annotations=READ_ONLY)
    async def get_production_report(ctx: Context, start: str | None = None, end: str | None = None,
                                    date_basis: Literal["stay", "booking"] = "stay",
                                    pickup_days: int = 7, comparison: Comparison = "weekday",
                                    comparison_start: str | None = None, room_type: str | None = None,
                                    market_id: int | None = None, channels: list[str] | None = None,
                                    company_ids: list[int] | None = None,
                                    nationality_ids: list[int] | None = None,
                                    group: Literal["fit", "group"] | None = None) -> dict[str, Any]:
        """Production report for start..end: rooms, revenue and ADR by market, company,
        room type, rate plan, nationality and FIT/group, each with pickup, new/cancelled/
        amended rooms, last-year comparison and segment budget; market trend; booking
        behaviour (lead time and length-of-stay distributions, booking/arrival weekdays,
        cancellations and no-shows by market). date_basis "booking" analyses bookings MADE
        in the range instead of stays in the range."""
        _check_range(start, end)
        return await client.get("/api/rms/reports", {
            "start": start, "end": end, "dateBasis": date_basis, "pickupDays": pickup_days,
            **_filters(room_type, market_id, channels, company_ids, comparison, comparison_start,
                      nationality_ids, group)}, auth=_forwarded_auth(ctx))

    @mcp.tool(annotations=READ_ONLY)
    async def get_room_rate_breakdown(ctx: Context, start: str | None = None, end: str | None = None,
                                      room_type: str | None = None, market_id: int | None = None,
                                      channels: list[str] | None = None,
                                      company_ids: list[int] | None = None,
                                      nationality_ids: list[int] | None = None,
                                      group: Literal["fit", "group"] | None = None) -> dict[str, Any]:
        """Rooms, revenue and average rate on the books for start..end broken down by room
        type and rate plan."""
        _check_range(start, end)
        return await client.get("/api/rms/pace/breakdown", {
            "start": start, "end": end,
            **_filters(room_type, market_id, channels, company_ids, nationality_ids=nationality_ids, group=group)},
            auth=_forwarded_auth(ctx))

    @mcp.tool(annotations=READ_ONLY)
    async def get_online_mix(ctx: Context, start: str | None = None, end: str | None = None,
                             market_id: int | None = None, room_type: str | None = None,
                             channels: list[str] | None = None, nationality_ids: list[int] | None = None,
                             group: Literal["fit", "group"] | None = None) -> dict[str, Any]:
        """Online segment for start..end: production by source/OTA (Booking.com, Agoda,
        Expedia, Traveloka, direct web, ...) and direct-booking share. market_id defaults to
        the Online segment."""
        _check_range(start, end)
        auth = _forwarded_auth(ctx)
        params = {"start": start, "end": end, "marketId": market_id, "roomType": room_type,
                  "channels": _csv(channels), "nationalityIds": _csv(nationality_ids), "group": group}
        return {"sources": await client.get("/api/rms/online/source", params, auth=auth),
                "directShare": await client.get("/api/rms/online/direct-share", params, auth=auth)}

    # ---- PMS forecast ----------------------------------------------------------------

    @mcp.tool(annotations=READ_ONLY)
    async def get_pms_forecast(ctx: Context, start: str | None = None, days: int = 14,
                               sections: list[Literal["hotel", "segments", "roomTypes", "availability"]] | None = None
                               ) -> dict[str, Any]:
        """The PMS's own forecast reports for `days` days from start (1-366): hotel totals
        and room capacity, segment forecast, room-type forecast and availability. Served
        from a persistent cache that refreshes in the background - check each section's
        stale/error/updatedAt before relying on it."""
        return await client.get("/api/rms/forecast", {"start": start, "days": days,
                                                      "sections": _csv(sections)}, auth=_forwarded_auth(ctx))

    @mcp.tool(annotations=READ_ONLY)
    async def get_channel_mix(ctx: Context) -> dict[str, Any]:
        """Channel mix from the PMS reports (cached): production by OTA / source."""
        return await client.get("/api/rms/channel", auth=_forwarded_auth(ctx))

    # ---- Forecast beta (learning only) -----------------------------------------------

    @mcp.tool(annotations=READ_ONLY)
    async def get_rate_whatif_learning(ctx: Context, room_type: str | None = None, start: str | None = None,
                                       end: str | None = None, target_bar: str | None = None) -> dict[str, Any]:
        """LEARNING ONLY - NOT FOR PRICING DECISIONS. The forecast beta's rate what-if: how
        7-day pickup moved after past BAR changes vs comparable unchanged nights, per season
        tier and lead-time group, with counts and an enoughData flag (20 changes per cell).
        With start, end, room_type ("Deluxe Room"/"Premiere Room") and target_bar (e.g.
        "BAR8") it also returns the what-if, which only estimates nights whose cell has
        enough data. Always tell the user this is still learning (needs ~3-4 months) and
        must not be used to set rates. Needs the view_forecast_beta permission."""
        auth = _forwarded_auth(ctx)
        params = {"roomType": room_type} if room_type else None
        result = {"learningOnly": True,
                  "learned": await client.get("/api/forecast-beta/rate-elasticity", params, auth=auth)}
        if start and end and room_type and target_bar:
            result["whatIf"] = await client.get("/api/forecast-beta/rate-elasticity/what-if",
                                                {"start": start, "end": end, "roomType": room_type,
                                                 "targetBar": target_bar}, auth=auth)
        return result

    # ---- Inventory, yield, BAR, stop sale --------------------------------------------

    @mcp.tool(annotations=READ_ONLY)
    async def get_inventory(ctx: Context, start: str | None = None, end: str | None = None) -> dict[str, Any]:
        """Combined PMS + channel-manager inventory from the last pipeline run, one row per
        date: occupancy and rooms remaining per room type. Filter with start/end (inclusive);
        updated_at is when the pipeline last rebuilt it."""
        body = await client.get("/api/db/combined-inventory", auth=_forwarded_auth(ctx))
        return {"updated_at": body.get("updated_at"), "rows": _by_date(body.get("data", []), start, end)}

    @mcp.tool(annotations=READ_ONLY)
    async def get_yield_allocation(ctx: Context, start: str | None = None, end: str | None = None) -> dict[str, Any]:
        """Yield-engine output from the last pipeline run, one row per date: season, demand
        level, occupancy, remaining vs online inventory per room type, recommended BAR level
        and allocation status."""
        body = await client.get("/api/db/inventory-allocation", auth=_forwarded_auth(ctx))
        return {"updated_at": body.get("updated_at"), "rows": _by_date(body.get("data", []), start, end)}

    @mcp.tool(annotations=READ_ONLY)
    async def get_events(ctx: Context, start: str, end: str) -> dict[str, Any]:
        """What's happening on each date in start..end (YYYY-MM-DD, max ~3 years) from the
        operator's events calendar: Nyepi, Imlek, Ramadan, Lebaran, school holidays,
        conferences. Returns {"dates": {date: [event, ...]}}; each event has name, dates,
        category, markets affected, note, a series key and lastYear - the same-series event
        a year earlier (e.g. last year's Ramadan, even though it moves), or null if not
        entered. Use it to explain spikes/drops in pace or the forecast and to compare
        like-for-like against last year. Informational only: events never change BAR or
        season tiers. Dates with no entry simply have no events - don't infer holidays."""
        return await client.get("/api/events/by-date", {"start": start, "end": end},
                                auth=_forwarded_auth(ctx))

    @mcp.tool(annotations=READ_ONLY)
    async def get_what_changed(ctx: Context, days: int = 1, since: str | None = None,
                               months: int = 6) -> dict[str, Any]:
        """Why the numbers on the books moved: compares every reservation as of `since`
        (YYYY-MM-DD) or `days` ago (default 1 = since yesterday's sync, max 31) against today,
        for stay dates from the start of this month, `months` calendar months in all (default 6, max 12).
        Splits the net room-night and GROSS IDR room-revenue change into new bookings,
        cancellations and modifications, per stay-month and in total, with top drivers by
        channel, market, company and group/FIT, the biggest single movements (reservation ids,
        no guest data), ADR on the books before/after, and ready-made plain-English `summary`
        lines. Room-nights are confirmed bookings, NOT occupancy - use get_occupancy for that.
        Use this for "what changed overnight?" / "why did February move this week?"."""
        return await client.get("/api/rms/what-changed", {"days": days, "since": since, "months": months},
                                auth=_forwarded_auth(ctx))

    @mcp.tool(annotations=READ_ONLY)
    async def get_segment_analysis(ctx: Context, start: str | None = None, end: str | None = None,
                                   comparison: str = "weekday") -> dict[str, Any]:
        """Market segment x month (corporate, government, wholesale, online, MICE...): room-nights,
        ADR and GROSS room revenue (IDR) on the books, vs same time last year (stly), vs how last
        year finished (lyFinal) and vs the segment budget, with each month's biggest drag and gain
        vs last year and vs budget - use it to say which segment is pulling a month down.
        start/end YYYY-MM-DD (default: this month + ~5 months, max 366 days); comparison weekday
        (default, same weekday last year) or calendar. Respect each month's stlyQuality /
        lyFinalQuality flags (estimated or unavailable comparisons must be said so). Occupancy is
        NOT in this tool - use get_occupancy for that."""
        _check_range(start, end)
        return await client.get("/api/rms/segments/monthly", {"start": start, "end": end, "comparison": comparison},
                                auth=_forwarded_auth(ctx))

    @mcp.tool(annotations=READ_ONLY)
    async def get_upsell_opportunities(ctx: Context, days: int = 7, price_share_pct: float = 50,
                                       full_at_pct: float = 85, target_max_fill_pct: float = 85) -> dict[str, Any]:
        """Paid room-upgrade opportunities for the next `days` nights (1-30), from the console's
        per-room-type inventory: where a lower category is at least full_at_pct full and a higher
        category on its upgrade ladder has rooms to spare (kept at most target_max_fill_pct full),
        it lists per night and path the rooms that can be upsold, the BAR rate gap, a suggested
        upgrade price (price_share_pct of the gap) and potential extra revenue, plus the bookings
        arriving in the constrained category as upgrade targets (reservation id, dates, room type,
        channel - no guest data). The freed lower-category room's resale value isn't counted."""
        return await client.get("/api/rms/upsell", {"days": days, "share": price_share_pct, "fullAt": full_at_pct,
                                                    "targetMaxFill": target_max_fill_pct},
                                auth=_forwarded_auth(ctx))

    @mcp.tool(annotations=READ_ONLY)
    async def get_upgrade_arrivals(ctx: Context, date: str | None = None, asking_share_pct: float = 50,
                                   floor_share_pct: float = 30) -> dict[str, Any]:
        """The front-office upgrade list for arrivals on `date` (YYYY-MM-DD, default today): each
        arrival booked in a nearly-full room type with a higher category free for its whole stay,
        ranked by an upsell potential score (stay length, entry category, channel, lead time - the
        cache has no guest notes, so occasions can't be detected), with the room to offer, an
        asking price and a floor price per night and in total (shares of the BAR gap), and any
        recorded outcome (sold with price / declined), plus sold count and revenue. Group blocks
        are left out. No guest data."""
        return await client.get("/api/rms/upsell/arrivals", {"date": date, "asking": asking_share_pct,
                                                            "floor": floor_share_pct},
                                auth=_forwarded_auth(ctx))

    @mcp.tool(annotations=READ_ONLY)
    async def get_month_end_forecast(ctx: Context, months: int = 6) -> dict[str, Any]:
        """Month-end landing vs budget for the current month and the next ones (months, default 6,
        max 12): forecast whole-hotel occupancy (PMS rooms sold + expected pickup, over the PMS room
        count), room-nights, ADR and gross room revenue (IDR) against the segment budget, the gap, and
        a status (behind = forecast revenue under 90% of budget, watch, on_track, no_budget). Pickup comes
        from the Forecast beta's regression for Deluxe/Premiere (modelCoverage says how much) plus last
        year's pickup for the other room types - an estimate, so present it as where the month is
        heading, not a promise. Needs the Forecast beta enabled and the view_forecast_beta permission."""
        return await client.get("/api/forecast-beta/month-end", {"months": months}, auth=_forwarded_auth(ctx))

    @mcp.tool(annotations=READ_ONLY)
    async def get_stay_control_suggestions(ctx: Context, start: str | None = None,
                                           end: str | None = None) -> dict[str, Any]:
        """Suggested stay restrictions per night (default the next 90 days, max 180):
        "min_stay" (Min 2: a busy night next to a soft one), "cta" (closed to arrival:
        middle of a sell-out run) and "ctd" (closed to departure: a soft night right
        after a peak one), each with a plain reason and the PMS occupancy behind it.
        Suggestions only - the console doesn't apply them; the operator does in the
        channel manager. Say so when presenting them."""
        _check_range(start, end)
        return await client.get("/api/rms/stay-controls", {"start": start, "end": end},
                                auth=_forwarded_auth(ctx))

    @mcp.tool(annotations=READ_ONLY)
    async def get_cancellations(ctx: Context, start: str | None = None, end: str | None = None) -> dict[str, Any]:
        """Cancellation history for reservations ARRIVING start..end (YYYY-MM-DD; default the last
        365 days, so outcomes are final): cancellation rate by bookings and room-nights, by channel,
        lead time (booked how far ahead), FIT vs group and market, median days before arrival that
        bookings cancel, and no-shows (counted separately, not as cancellations)."""
        return await client.get("/api/rms/cancellations", {"start": start, "end": end},
                                auth=_forwarded_auth(ctx))

    @mcp.tool(annotations=READ_ONLY)
    async def get_cancellation_outlook(ctx: Context, days: int = 30) -> dict[str, Any]:
        """Expected cancellations among bookings currently on the books for the next `days` nights
        (max 180): room-nights expected to cancel in total, by channel and per night. Each booking
        gets the historical chance that a booking from the same channel, still active at the same
        lead time, went on to cancel - an estimate, so present it as expected, not certain."""
        return await client.get("/api/rms/cancellations/outlook", {"days": days}, auth=_forwarded_auth(ctx))

    @mcp.tool(annotations=READ_ONLY)
    async def simulate_group(ctx: Context, arrival: str, departure: str, rooms: int | list[int],
                             rate: float, ancillary_per_room_night: float = 0) -> dict[str, Any]:
        """What-if for a group block: should the hotel take it? Compares whole-hotel
        occupancy, ADR and GROSS room revenue (IDR) for each night with and without the
        group, netting out displacement - expected FIT pickup the group would turn away
        on nights it pushes the hotel to capacity (existing bookings are never displaced).
        arrival/departure: YYYY-MM-DD, departure = check-out day (max 60 nights).
        rooms: rooms per night, one number for every night or a list with one per night.
        rate: gross group rate per room-night in IDR. ancillary_per_room_night: optional
        extra spend per group room-night (meeting package, F&B), counted in the net gain.
        Returns a verdict (take / neutral / decline_or_renegotiate), the net gain, the
        displacement cost, the break-even group rate and a per-night table. The
        forecast is PMS rooms sold + last year's pickup from the same lead time - say so
        when presenting it, and flag any warnings (e.g. rooms that don't fit)."""
        per_night = ",".join(str(int(r)) for r in rooms) if isinstance(rooms, list) else str(int(rooms))
        return await client.get("/api/rms/group-simulation",
                                {"arrival": arrival, "departure": departure, "rooms": per_night,
                                 "rate": rate, "ancillary": ancillary_per_room_night or None},
                                auth=_forwarded_auth(ctx))

    @mcp.tool(annotations=READ_ONLY)
    async def get_bar_rate_table(ctx: Context) -> dict[str, Any]:
        """The BAR rate grid: rate per room type and BAR level, with discount %."""
        body = await client.get("/api/db/bar-rates", auth=_forwarded_auth(ctx))
        return {"updated_at": body.get("updated_at"), "rows": body.get("data", [])}

    @mcp.tool(annotations=READ_ONLY)
    async def get_stop_sale_preview(ctx: Context) -> dict[str, Any]:
        """Dates that currently meet the stop-sale rules (whole hotel above the occupancy
        threshold, or a room type at/below its remaining-rooms threshold), with the
        inventory coverage it was computed from. Preview only - nothing is sent."""
        return await client.get("/api/stop-sale/preview", auth=_forwarded_auth(ctx))

    # ---- Reference and health --------------------------------------------------------

    @mcp.tool(annotations=READ_ONLY)
    async def list_filters(ctx: Context) -> dict[str, Any]:
        """Ids and names for filters: room type codes and labels, market segments, channel
        buckets and companies seen in the booking cache."""
        return await client.get("/api/rms/room-types", auth=_forwarded_auth(ctx))

    @mcp.tool(annotations=READ_ONLY)
    async def get_data_health(ctx: Context) -> dict[str, Any]:
        """How fresh the data is: last update of each data file, booking-sync status and
        coverage, whether a pipeline is running, and the most recent automated runs."""
        auth = _forwarded_auth(ctx)
        overview = await client.get("/api/administration/overview", auth=auth)
        overview.pop("access", None)
        overview.pop("reportTimings", None)
        return {"files": overview.get("dataHealth"), "mappings": overview.get("mappings"),
                "bookingSync": await client.get("/api/rms/sync", auth=auth),
                "pipeline": await client.get("/api/fast-pipeline/status", auth=auth),
                "recentRuns": (await client.get("/api/fast-pipeline/history", {"limit": 5}, auth=auth)).get("runs")}

    return mcp


WELL_KNOWN_PATH = "/.well-known/oauth-protected-resource"


class BearerAuth:
    """ASGI wrapper: gates the tunnel itself via a /<token>/... URL prefix only.

    The Authorization header is deliberately left alone here and passed through
    untouched - it's reserved for each caller's own personal Revenue Console API
    key (see ConsoleClient/_forwarded_auth), checked by the backend, not this
    layer. Treat the URL (which embeds the token) like a password.

    When authorization_server_url is set (REVENUE_CONSOLE_PUBLIC_URL configured
    on this service), this also serves OAuth discovery (RFC 9728) at a fixed,
    token-free path, and 401s with a WWW-Authenticate challenge when a request
    to the real endpoint has no Authorization header at all - that's what makes
    claude.ai notice this server wants OAuth and start the sign-in flow,
    instead of only failing deep inside a tool call. A present-but-wrong token
    is still never inspected here; that 401 still comes from the backend at
    tool-call time, as always. When unset, behavior is unchanged from before
    OAuth support existed - no challenge, no metadata."""

    def __init__(self, app, token: str, *, resource_url: str = "", authorization_server_url: str = ""):
        self.app, self.token = app, token.encode()
        self.resource_url = resource_url
        self.metadata_body = json.dumps({
            "resource": resource_url,
            "authorization_servers": [authorization_server_url],
        }).encode() if authorization_server_url else None

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        if scope["path"] == "/health":
            return await _plain(send, 200, b"ok")
        # Reachable without the /<token>/ prefix by definition (a client has to
        # discover this before it has anything else) - the body only ever
        # carries the public base URL, never the tunnel's secret token segment.
        if self.metadata_body is not None and scope["path"].startswith(WELL_KNOWN_PATH):
            return await _json(send, 200, self.metadata_body)
        parts = scope["path"].split("/", 2)
        if len(parts) == 3 and hmac.compare_digest(parts[1].encode(), self.token):
            if self.metadata_body is not None and not _has_authorization(scope):
                challenge = f'Bearer resource_metadata="{self.resource_url}{WELL_KNOWN_PATH}"'
                return await _plain(send, 401, b"unauthorized",
                                    extra_headers=[(b"www-authenticate", challenge.encode())])
            path = "/" + parts[2]
            scope = {**scope, "path": path, "raw_path": path.encode()}
            return await self.app(scope, receive, send)
        return await _plain(send, 401, b"unauthorized")


def _has_authorization(scope) -> bool:
    return any(key.lower() == b"authorization" for key, _ in scope.get("headers", []))


async def _plain(send, status, body, extra_headers=None):
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"text/plain")] + (extra_headers or [])})
    await send({"type": "http.response.body", "body": body})


async def _json(send, status, body):
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json")]})
    await send({"type": "http.response.body", "body": body})


def http_app(server: MCPServer, token: str, allowed_hosts: list[str], authorization_server_url: str = ""):
    if len(token) < 32:
        raise SystemExit("MCP_ACCESS_TOKEN must be at least 32 characters for --http "
                         "(python -c \"import secrets; print(secrets.token_urlsafe(32))\")")
    if not allowed_hosts:
        raise SystemExit("MCP_ALLOWED_HOSTS must be set for --http (comma-separated public "
                         "hostname(s) the tunnel routes to this service) - without it, DNS "
                         "rebinding protection is disabled")
    local = ["127.0.0.1:*", "localhost:*", "[::1]:*"]
    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=allowed_hosts + local,
        allowed_origins=[f"https://{h}" for h in allowed_hosts] + ["http://" + h for h in local])
    app = server.streamable_http_app(stateless_http=True, json_response=True,
                                     transport_security=security, host="0.0.0.0")
    resource_url = f"https://{allowed_hosts[0]}"
    return BearerAuth(app, token, resource_url=resource_url, authorization_server_url=authorization_server_url)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--http", action="store_true", help="serve streamable HTTP instead of stdio")
    args = parser.parse_args()

    client = ConsoleClient(os.environ.get("REVENUE_CONSOLE_URL", DEFAULT_URL),
                           os.environ.get("REVENUE_CONSOLE_API_KEY", ""))
    server = build_server(client)
    if not args.http:
        server.run("stdio")
        return

    import uvicorn
    hosts = [h.strip() for h in os.environ.get("MCP_ALLOWED_HOSTS", "").split(",") if h.strip()]
    app = http_app(server, os.environ.get("MCP_ACCESS_TOKEN", ""), hosts,
                  os.environ.get("REVENUE_CONSOLE_PUBLIC_URL", ""))
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("MCP_PORT", "8765")),
                proxy_headers=True, forwarded_allow_ips="*",
                # The access log would write the /<token>/mcp URL form to disk.
                access_log=False)


if __name__ == "__main__":
    main()
