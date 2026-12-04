"""The kill switch's env-var parsing: defaults on, and only an explicit
falsy value turns it off."""
import importlib

import pytest

from app import forecast_beta


@pytest.mark.parametrize("value,expected", [
    (None, True), ("false", False), ("False", False), ("0", False), ("", False),
    ("true", True), ("anything-else", True),
])
def test_enabled_parses_the_env_var(value, expected, monkeypatch):
    if value is None:
        monkeypatch.delenv("FORECAST_BETA_ENABLED", raising=False)
    else:
        monkeypatch.setenv("FORECAST_BETA_ENABLED", value)
    importlib.reload(forecast_beta)
    assert forecast_beta.ENABLED is expected
    importlib.reload(forecast_beta)  # restore the normal (enabled) state for later tests
