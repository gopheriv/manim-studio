"""Shared test isolation."""
import shutil
from pathlib import Path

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


_latex_failures: list[str] = []


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    """A test of LaTeX itself still fails without LaTeX, but says so in one line instead of a [WinError 2] trace."""
    report = (yield).get_result()
    if not report.failed or call.excinfo is None or not call.excinfo.errisinstance(FileNotFoundError):
        return
    missing = [tool for tool in ("latex", "dvisvgm") if shutil.which(tool) is None]
    if missing and any(Path(str(entry.path)).name == "tex_file_writing.py" for entry in call.excinfo.traceback):
        report.longrepr = f"needs LaTeX: {' and '.join(missing)} not found on this computer"
        _latex_failures.append(item.nodeid)


def pytest_terminal_summary(terminalreporter):
    if _latex_failures:
        terminalreporter.section("LaTeX is missing")
        terminalreporter.write_line(
            f"{len(_latex_failures)} of the failures come from tests that draw with LaTeX. Install MiKTeX or TeX Live with "
            "dvisvgm (Debian: .github/scripts/install-manim-system-deps.sh), or run the tests without it: "
            "npm run test:api:fast. A release needs the whole suite to pass.")
