"""The host monitor alerts on what breaks a beta: readiness, certificates, disk, renders and backups."""
import importlib.util
import json
import sys
import threading
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "monitor_hosted.py"
spec = importlib.util.spec_from_file_location("monitor_hosted", SCRIPT)
monitor = importlib.util.module_from_spec(spec)
sys.modules["monitor_hosted"] = monitor
spec.loader.exec_module(monitor)

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)
GB = 1024 ** 3


def settings(**overrides):
    base = {"origin": "https://203.0.113.10", "compose": ["docker", "compose"], "db_user": "manim", "db_name": "manim_studio",
            "disk_paths": ["/"]}
    return monitor.Settings(**{**base, **overrides})


def healthy(**overrides):
    readings = monitor.Readings(ready_status=200, cert_hours_left=100, disks={"/": (50 * GB, 100 * GB)}, api_errors=0,
                                renders={"oldestQueuedSeconds": 0, "stalledRunningSeconds": 0, "failedLastHour": 0, "finishedLastHour": 3},
                                backup={"lastSuccessAt": (NOW - timedelta(hours=2)).isoformat(), "lastError": None})
    for name, value in overrides.items():
        setattr(readings, name, value)
    return readings


def test_a_healthy_stack_raises_nothing():
    assert monitor.evaluate(healthy(), settings(), NOW) == {}


@pytest.mark.parametrize(("overrides", "key", "phrase"), [
    ({"ready_status": 503}, "ready", "cannot reach its database"),
    ({"ready_status": None, "ready_error": "connection refused"}, "ready", "unreachable"),
    ({"cert_hours_left": 20}, "certificate", "expires in 20 h"),
    ({"cert_hours_left": None, "cert_error": "the certificate does not verify: expired"}, "certificate", "not usable"),
    ({"disks": {"/": (4 * GB, 100 * GB)}}, "disk:/", "Disk space is low"),
    ({"disks": {"/": (9 * GB, 100 * GB)}}, "disk:/", "(9%)"),
    ({"renders": {"oldestQueuedSeconds": 900, "stalledRunningSeconds": 0, "failedLastHour": 0}}, "queue", "15 min in the queue"),
    ({"renders": {"oldestQueuedSeconds": 0, "stalledRunningSeconds": 1500, "failedLastHour": 0}}, "stalled", "no progress"),
    ({"renders": {"oldestQueuedSeconds": 0, "stalledRunningSeconds": 0, "failedLastHour": 5, "finishedLastHour": 6}}, "failures", "5 of 6"),
    ({"renders": None, "renders_error": "could not query the database: boom"}, "renders", "unknown"),
    ({"api_errors": 12}, "api-errors", "12 server errors"),
    ({"limiter_degraded": 420}, "limiter", "without Redis for 7 min"),
    ({"api_errors": None, "api_errors_error": "could not read the API log: no such service"}, "api-errors", "unknown"),
    ({"backup": {"lastSuccessAt": (NOW - timedelta(hours=27)).isoformat(), "lastError": None}}, "backup", "27 h old"),
    ({"backup": {"lastSuccessAt": NOW.isoformat(), "lastError": "restic: repository locked"}}, "backup", "restic: repository locked"),
    ({"backup": {"lastSuccessAt": None}}, "backup", "No successful backup"),
    ({"backup": None, "backup_error": "/var/lib/manim-studio/backup-status.json does not exist"}, "backup", "not confirmed"),
])
def test_each_problem_raises_one_actionable_alert(overrides, key, phrase):
    alerts = monitor.evaluate(healthy(**overrides), settings(), NOW)
    assert list(alerts) == [key]
    assert phrase in alerts[key]


def test_backup_times_with_z_suffix_are_understood():
    readings = healthy(backup={"lastSuccessAt": "2026-12-04T10:00:00Z", "lastError": ""})
    assert monitor.evaluate(readings, settings(), NOW) == {}


def test_alerts_are_sent_once_repeated_while_they_last_and_resolved():
    first, state = monitor.plan_notifications({"queue": "Queue is stuck."}, {}, NOW, repeat_hours=6)
    assert first == ["Alert: Queue is stuck."]
    quiet, state = monitor.plan_notifications({"queue": "Queue is stuck."}, state, NOW + timedelta(minutes=5), repeat_hours=6)
    assert quiet == []
    reminder, state = monitor.plan_notifications({"queue": "Queue is stuck."}, state, NOW + timedelta(hours=6), repeat_hours=6)
    assert reminder == ["Still failing: Queue is stuck."] and state["queue"]["since"] == NOW.isoformat()
    resolved, state = monitor.plan_notifications({}, state, NOW + timedelta(hours=7), repeat_hours=6)
    assert resolved == ["Resolved: Queue is stuck."] and state == {}


def test_a_failed_delivery_keeps_the_previous_state_so_the_next_run_retries(monkeypatch, tmp_path):
    state_file = tmp_path / "state.json"
    monkeypatch.setattr(monitor, "collect", lambda _settings: healthy(ready_status=503))
    monkeypatch.setattr(monitor.Settings, "from_environment", classmethod(
        lambda cls: settings(state_file=str(state_file), webhook_url="https://hooks.invalid/x")))

    def unreachable(*_args, **_kwargs):
        raise OSError("network is down")

    monkeypatch.setattr(monitor, "_post_json", unreachable)
    assert monitor.main() == 1
    assert not state_file.exists()
    monkeypatch.setattr(monitor, "_post_json", lambda *_args, **_kwargs: None)
    assert monitor.main() == 1
    assert "ready" in json.loads(state_file.read_text())


def test_readiness_reports_the_status_the_api_returned(monkeypatch):
    class NotReady(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(503 if self.path == "/api/ready" else 404)
            self.end_headers()

        def log_message(self, *_args):
            pass

    server = HTTPServer(("127.0.0.1", 0), NotReady)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        # The real check always uses https; plain http here only exercises status handling.
        status, error = monitor.check_ready(settings(origin=f"http://127.0.0.1:{server.server_port}"))
    finally:
        server.shutdown()
    assert (status, error) == (503, None)


def test_settings_require_the_public_https_origin():
    with pytest.raises(ValueError, match="https://"):
        monitor.Settings.from_environment({"MONITOR_ORIGIN": "http://203.0.113.10"})
    configured = monitor.Settings.from_environment({"MANIM_STUDIO_PUBLIC_ORIGIN": "https://203.0.113.10/",
                                                     "MONITOR_COMPOSE": "docker compose -f a.yml", "MONITOR_DISK_PATHS": "/,/data"})
    assert configured.origin == "https://203.0.113.10" and configured.compose == ["docker", "compose", "-f", "a.yml"]
    assert configured.disk_paths == ["/", "/data"]


def test_server_errors_are_counted_from_the_api_request_log():
    log = "\n".join([
        'api-1  | INFO:     {"event":"http_request","route":"/api/renders","method":"POST","status":202,"duration_ms":13}',
        'api-1  | INFO:     {"event":"http_request","route":"/api/projects","method":"GET","status":500,"duration_ms":3}',
        'api-1  | INFO:     {"event":"http_request","route":"/api/ready","method":"GET","status":503,"duration_ms":1}',
        'api-1  | INFO:     {"event":"render_finished","status":500}',
        'api-1  | Traceback (most recent call last):',
    ])
    assert monitor.count_server_errors(log) == 2


def test_the_limiter_state_is_the_last_one_the_api_reported():
    lost = 'api-1  | INFO: {"event":"rate_limiter","backend":"local","degraded_seconds":%d}'
    found = 'api-1  | INFO: {"event":"rate_limiter","backend":"redis","degraded_seconds":0,"recovered_after_seconds":330}'
    assert monitor.limiter_degraded_seconds("") == 0
    assert monitor.limiter_degraded_seconds("\n".join([lost % 0, lost % 315, '{"event":"rate_limiter","backend'])) == 315
    assert monitor.limiter_degraded_seconds("\n".join([lost % 330, found])) == 0
