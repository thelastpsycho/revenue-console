"""Shared test safety net.

pace_table() now attaches PMS forecast data (booking_events.py), so any test
that calls it unfiltered - most pace/pickup tests, not just the ones that
deliberately exercise rms_forecast's own caching logic - transitively reaches
rms_forecast.cached_forecast()/cached_channel(), which schedules a background
thread that logs into the production PMS with whatever credentials are in
backend/.env.

Blocking PMSApiClient.login() itself (rather than threading.Thread, which
unrelated features like booking_events.start_sync's real background job also
depend on) stops that network call everywhere, however it's reached, while
leaving real threading intact. It raises the same PMSApiError the real client
raises on a provider failure, so it's caught by the existing try/except in
_refresh()/_refresh_channel() exactly like any other live-PMS failure - no
crash, just an "error" recorded on the (per-test-isolated, where tests bother
to isolate it) cache entry. Tests that want this path to succeed already
substitute their own fake entirely (fetch_section, _refresh_channel, or
start_sync's client_factory), bypassing PMSApiClient and this fixture both.
"""
import pytest
from app.integrations.pms.api_client import PMSApiClient, PMSApiError


@pytest.fixture(autouse=True)
def _no_live_pms_login(monkeypatch):
    def blocked(self):
        raise PMSApiError("Live PMS login is blocked in tests")
    monkeypatch.setattr(PMSApiClient, "login", blocked)
