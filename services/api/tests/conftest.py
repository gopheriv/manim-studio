"""Shared test isolation."""
import pytest

from app.config import reset_settings_cache
from app.container import startup_services
from app.hosted_controls import HostedControls


@pytest.fixture(autouse=True)
def fresh_rate_limits():
    """Start every test with empty in-process rate limits, fresh settings cache, and open executors.

    The studio app is one process-wide object, so without this a test that signs in a few times can be refused
    because earlier tests in the same run used up the login window. Rate limiting itself is tested on its own
    HostedControls instances (tests/test_hosted_controls.py).
    """
    from app.main import app

    reset_settings_cache()
    startup_services()
    layer = getattr(app, "middleware_stack", None)
    while layer is not None:
        if isinstance(layer, HostedControls):
            layer.limiter.events.clear()
            layer.uploads_in_flight = 0
            break
        layer = getattr(layer, "app", None)
    from app import account_quotas

    account_quotas._preview_times.clear()
    yield
    reset_settings_cache()
    startup_services()
