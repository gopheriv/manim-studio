#!/usr/bin/env python3
"""Check a hosted Manim Studio stack and alert an operator when something needs attention.

Runs on the Docker host from a systemd timer (deploy/monitor/). Standard library only. Each run checks:

- readiness: GET <origin>/api/ready through the public HTTPS address must answer 200;
- the TLS certificate: it must verify and have more than MONITOR_CERT_MIN_HOURS left (IP certificates last ~6 days);
- free disk space on MONITOR_DISK_PATHS;
- persistent API errors: HTTP 5xx responses in the API's request log over the last 10 minutes;
- shared rate limits: the API must not have counted requests without Redis for MONITOR_LIMITER_DEGRADED_SECONDS;
- renders: the oldest queued job, a running job with no progress, and failures in the last hour (read from PostgreSQL
  inside the Compose `db` container);
- backups: /var/lib/manim-studio/backup-status.json must show a success within MONITOR_BACKUP_MAX_AGE_HOURS and no error.

An alert is sent when it starts, repeated every MONITOR_REPEAT_HOURS while it lasts, and a resolved notice when it
clears, through MONITOR_WEBHOOK_URL (Slack/Mattermost/Discord-style JSON) and/or Telegram. The exit status is 1 while
any alert is active, so `systemctl --failed` shows it too.
"""
from __future__ import annotations

import json
import os
import shlex
import shutil
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

RENDER_SQL = """
SELECT json_build_object(
  'oldestQueuedSeconds', COALESCE(EXTRACT(EPOCH FROM now() - min(created_at) FILTER (WHERE status = 'queued')), 0),
  'stalledRunningSeconds', COALESCE(EXTRACT(EPOCH FROM now() - min(updated_at) FILTER (WHERE status = 'running')), 0),
  'failedLastHour', count(*) FILTER (WHERE status = 'failed' AND updated_at > now() - interval '1 hour'),
  'finishedLastHour', count(*) FILTER (WHERE status IN ('succeeded', 'failed') AND updated_at > now() - interval '1 hour')
) FROM render_jobs
"""


@dataclass(frozen=True)
class Settings:
    origin: str
    compose: list[str]
    db_user: str
    db_name: str
    disk_paths: list[str]
    disk_min_free_percent: float = 15
    disk_min_free_gb: float = 5
    cert_min_hours: float = 36
    queue_max_age_seconds: float = 600
    stalled_render_seconds: float = 1200
    failed_renders_per_hour: int = 5
    api_errors_per_10_minutes: int = 10
    limiter_degraded_seconds: float = 300
    backup_status: str = "/var/lib/manim-studio/backup-status.json"
    backup_max_age_hours: float = 26
    state_file: str = "/var/lib/manim-studio-monitor/state.json"
    repeat_hours: float = 6
    webhook_url: str = ""
    telegram_token: str = ""
    telegram_chat_id: str = ""
    timeout: float = 10

    @classmethod
    def from_environment(cls, environ: dict[str, str] | None = None) -> Settings:
        env = os.environ if environ is None else environ
        origin = env.get("MONITOR_ORIGIN") or env.get("MANIM_STUDIO_PUBLIC_ORIGIN", "")
        if urlsplit(origin).scheme != "https":
            raise ValueError("Set MONITOR_ORIGIN (or MANIM_STUDIO_PUBLIC_ORIGIN) to the public https:// address.")
        number = lambda name, default: float(env.get(name) or default)  # noqa: E731
        return cls(
            origin=origin.rstrip("/"),
            compose=shlex.split(env.get("MONITOR_COMPOSE", "")),
            db_user=env.get("POSTGRES_USER", "manim"),
            db_name=env.get("POSTGRES_DB", "manim_studio"),
            disk_paths=[path for path in env.get("MONITOR_DISK_PATHS", "/,/var/lib/docker").split(",") if path],
            disk_min_free_percent=number("MONITOR_DISK_MIN_FREE_PERCENT", 15),
            disk_min_free_gb=number("MONITOR_DISK_MIN_FREE_GB", 5),
            cert_min_hours=number("MONITOR_CERT_MIN_HOURS", 36),
            queue_max_age_seconds=number("MONITOR_QUEUE_MAX_AGE_SECONDS", 600),
            stalled_render_seconds=number("MONITOR_STALLED_RENDER_SECONDS", 1200),
            failed_renders_per_hour=int(number("MONITOR_FAILED_RENDERS_PER_HOUR", 5)),
            api_errors_per_10_minutes=int(number("MONITOR_API_ERRORS_PER_10_MINUTES", 10)),
            limiter_degraded_seconds=number("MONITOR_LIMITER_DEGRADED_SECONDS", 300),
            backup_status=env.get("MONITOR_BACKUP_STATUS", "/var/lib/manim-studio/backup-status.json"),
            backup_max_age_hours=number("MONITOR_BACKUP_MAX_AGE_HOURS", 26),
            state_file=env.get("MONITOR_STATE_FILE", "/var/lib/manim-studio-monitor/state.json"),
            repeat_hours=number("MONITOR_REPEAT_HOURS", 6),
            webhook_url=env.get("MONITOR_WEBHOOK_URL", ""),
            telegram_token=env.get("MONITOR_TELEGRAM_BOT_TOKEN", ""),
            telegram_chat_id=env.get("MONITOR_TELEGRAM_CHAT_ID", ""),
        )


@dataclass
class Readings:
    """What one run observed; a check that could not run records why instead of a value."""
    ready_status: int | None = None
    ready_error: str | None = None
    cert_hours_left: float | None = None
    cert_error: str | None = None
    disks: dict[str, tuple[int, int]] = field(default_factory=dict)  # path -> (free bytes, total bytes)
    disk_errors: dict[str, str] = field(default_factory=dict)
    api_errors: int | None = None
    api_errors_error: str | None = None
    limiter_degraded: float = 0
    renders: dict[str, float] | None = None
    renders_error: str | None = None
    backup: dict[str, object] | None = None
    backup_error: str | None = None


def check_ready(settings: Settings) -> tuple[int | None, str | None]:
    try:
        with urllib.request.urlopen(f"{settings.origin}/api/ready", timeout=settings.timeout) as response:
            return response.status, None
    except urllib.error.HTTPError as error:
        return error.code, None
    except (urllib.error.URLError, OSError) as error:
        return None, str(getattr(error, "reason", error))


def certificate_hours_left(settings: Settings, now: float | None = None) -> tuple[float | None, str | None]:
    parts = urlsplit(settings.origin)
    host, port = parts.hostname or "", parts.port or 443
    try:
        context = ssl.create_default_context()
        with socket.create_connection((host, port), timeout=settings.timeout) as raw, \
                context.wrap_socket(raw, server_hostname=host) as tls:
            not_after = tls.getpeercert()["notAfter"]
        return (ssl.cert_time_to_seconds(not_after) - (time.time() if now is None else now)) / 3600, None
    except (ssl.SSLError, ssl.CertificateError) as error:
        return None, f"the certificate does not verify: {error}"
    except OSError as error:
        return None, f"could not connect to {host}:{port}: {error}"


def disk_usage(paths: list[str]) -> tuple[dict[str, tuple[int, int]], dict[str, str]]:
    disks, errors = {}, {}
    for path in paths:
        try:
            usage = shutil.disk_usage(path)
            disks[path] = (usage.free, usage.total)
        except OSError as error:
            errors[path] = str(error)
    return disks, errors


def render_stats(settings: Settings) -> tuple[dict[str, float] | None, str | None]:
    if not settings.compose:
        return None, "MONITOR_COMPOSE is not set, so render health cannot be read"
    command = [*settings.compose, "exec", "-T", "db", "psql", "-U", settings.db_user, "-d", settings.db_name,
               "-At", "-v", "ON_ERROR_STOP=1", "-c", RENDER_SQL]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        return None, f"could not query the database: {error}"
    if result.returncode != 0:
        return None, f"could not query the database: {(result.stderr or result.stdout).strip()[-300:]}"
    try:
        return {key: float(value) for key, value in json.loads(result.stdout.strip().splitlines()[-1]).items()}, None
    except (ValueError, IndexError) as error:
        return None, f"unexpected database answer: {error}"


def _events(log_text: str, name: str) -> Iterator[dict[str, object]]:
    """The telemetry events of one kind in the API's container log, oldest first."""
    for line in log_text.splitlines():
        start = line.find(f'{{"event":"{name}"')
        if start < 0:
            continue
        try:
            yield json.loads(line[start:])
        except ValueError:
            continue


def count_server_errors(log_text: str) -> int:
    """Count http_request telemetry events with a 5xx status in the API's container log."""
    return sum(isinstance(status := event.get("status"), int) and status >= 500 for event in _events(log_text, "http_request"))


def limiter_degraded_seconds(log_text: str) -> float:
    """How long the API had counted rate-limited requests without Redis when it last said so, 0 after it recovered."""
    seconds = 0.0
    for event in _events(log_text, "rate_limiter"):
        value = event.get("degraded_seconds")
        seconds = float(value) if isinstance(value, int | float) else 0.0
    return seconds


def api_log(settings: Settings) -> tuple[str | None, str | None]:
    if not settings.compose:
        return None, "MONITOR_COMPOSE is not set, so API errors cannot be read"
    try:
        result = subprocess.run([*settings.compose, "logs", "--no-color", "--since", "10m", "api"],
                                capture_output=True, text=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        return None, f"could not read the API log: {error}"
    if result.returncode != 0:
        return None, f"could not read the API log: {result.stderr.strip()[-300:]}"
    return result.stdout + result.stderr, None


def backup_status(settings: Settings) -> tuple[dict[str, object] | None, str | None]:
    try:
        return json.loads(Path(settings.backup_status).read_text(encoding="utf-8")), None
    except FileNotFoundError:
        return None, f"{settings.backup_status} does not exist, so no backup has reported in"
    except (OSError, ValueError) as error:
        return None, f"{settings.backup_status} could not be read: {error}"


def collect(settings: Settings) -> Readings:
    readings = Readings()
    readings.ready_status, readings.ready_error = check_ready(settings)
    readings.cert_hours_left, readings.cert_error = certificate_hours_left(settings)
    readings.disks, readings.disk_errors = disk_usage(settings.disk_paths)
    log_text, readings.api_errors_error = api_log(settings)
    if log_text is not None:
        readings.api_errors = count_server_errors(log_text)
        readings.limiter_degraded = limiter_degraded_seconds(log_text)
    readings.renders, readings.renders_error = render_stats(settings)
    readings.backup, readings.backup_error = backup_status(settings)
    return readings


def _parse_time(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def evaluate(readings: Readings, settings: Settings, now: datetime) -> dict[str, str]:
    """Return the active alerts as {stable key: message for the operator}."""
    alerts: dict[str, str] = {}
    if readings.ready_status != 200:
        alerts["ready"] = (f"Manim Studio is not ready: {settings.origin}/api/ready answered {readings.ready_status}"
                           f" (503 means the API cannot reach its database)." if readings.ready_status is not None
                           else f"Manim Studio is unreachable at {settings.origin}: {readings.ready_error}.")
    if readings.cert_error:
        alerts["certificate"] = f"The TLS certificate for {settings.origin} is not usable: {readings.cert_error}."
    elif readings.cert_hours_left is not None and readings.cert_hours_left < settings.cert_min_hours:
        alerts["certificate"] = (f"The TLS certificate for {settings.origin} expires in {readings.cert_hours_left:.0f} h. "
                                 "Check that automatic renewal and the proxy reload are working.")
    for path, (free, total) in readings.disks.items():
        percent = 100 * free / total if total else 0
        if percent < settings.disk_min_free_percent or free < settings.disk_min_free_gb * 1024 ** 3:
            alerts[f"disk:{path}"] = (f"Disk space is low on {path}: {free / 1024 ** 3:.1f} GB free ({percent:.0f}%). "
                                      "Renders and uploads fail when it runs out.")
    for path, error in readings.disk_errors.items():
        alerts[f"disk:{path}"] = f"Could not read disk usage for {path}: {error}."
    if readings.api_errors_error:
        alerts["api-errors"] = f"API errors are unknown: {readings.api_errors_error}."
    elif readings.api_errors is not None and readings.api_errors >= settings.api_errors_per_10_minutes:
        alerts["api-errors"] = (f"The API returned {readings.api_errors} server errors (HTTP 5xx) in the last 10 minutes. "
                                "Check `docker compose logs api`.")
    if readings.limiter_degraded >= settings.limiter_degraded_seconds:
        alerts["limiter"] = (f"The API has counted requests without Redis for {readings.limiter_degraded / 60:.0f} min, so rate "
                             "limits are looser than configured. Check `docker compose ps redis`.")
    if readings.renders_error:
        alerts["renders"] = f"Render health is unknown: {readings.renders_error}."
    elif readings.renders is not None:
        queued = readings.renders.get("oldestQueuedSeconds", 0)
        if queued > settings.queue_max_age_seconds:
            alerts["queue"] = (f"A render has waited {queued / 60:.0f} min in the queue. Check the render worker and "
                               "the sandbox broker (systemctl status manim-studio-broker).")
        stalled = readings.renders.get("stalledRunningSeconds", 0)
        if stalled > settings.stalled_render_seconds:
            alerts["stalled"] = f"A running render has made no progress for {stalled / 60:.0f} min."
        failed = int(readings.renders.get("failedLastHour", 0))
        if failed >= settings.failed_renders_per_hour:
            finished = int(readings.renders.get("finishedLastHour", 0))
            alerts["failures"] = f"{failed} of {finished} renders finished in the last hour failed. Check the render logs."
    if readings.backup_error:
        alerts["backup"] = f"Backups are not confirmed: {readings.backup_error}."
    elif readings.backup is not None:
        last_error = readings.backup.get("lastError")
        last_success = _parse_time(readings.backup.get("lastSuccessAt"))
        if last_error:
            alerts["backup"] = f"The last backup failed: {last_error}."
        elif last_success is None:
            alerts["backup"] = "No successful backup is recorded yet."
        elif (now - last_success).total_seconds() > settings.backup_max_age_hours * 3600:
            age = (now - last_success).total_seconds() / 3600
            alerts["backup"] = f"The last successful backup is {age:.0f} h old (limit {settings.backup_max_age_hours:.0f} h)."
    return alerts


def plan_notifications(alerts: dict[str, str], state: dict[str, dict[str, object]], now: datetime,
                       repeat_hours: float) -> tuple[list[str], dict[str, dict[str, object]]]:
    """Decide what to send: new alerts, reminders for lasting ones, and a notice for each that cleared."""
    messages, next_state = [], {}
    for key, message in alerts.items():
        previous = state.get(key)
        sent = _parse_time(previous.get("lastSentAt")) if previous else None
        due = previous is None or sent is None or (now - sent).total_seconds() >= repeat_hours * 3600
        if due:
            messages.append(f"{'Still failing' if previous else 'Alert'}: {message}")
        next_state[key] = {"since": previous.get("since") if previous else now.isoformat(),
                           "lastSentAt": now.isoformat() if due else previous["lastSentAt"], "message": message}
    for key, previous in state.items():
        if key not in alerts:
            messages.append(f"Resolved: {previous.get('message', key)}")
    return messages, next_state


def _post_json(url: str, payload: dict[str, object], timeout: float) -> None:
    request = urllib.request.Request(url, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout):
        pass


def send(settings: Settings, messages: list[str]) -> tuple[list[str], bool]:
    """Deliver messages. Returns (problems to log, whether a configured channel failed and should retry)."""
    if not messages:
        return [], False
    text = "\n".join([f"Manim Studio monitor · {settings.origin}", *messages])
    problems = []
    if settings.webhook_url:
        try:
            _post_json(settings.webhook_url, {"text": text, "content": text[:2000]}, settings.timeout)
        except (urllib.error.URLError, OSError) as error:
            problems.append(f"webhook delivery failed: {error}")
    if settings.telegram_token and settings.telegram_chat_id:
        try:
            _post_json(f"https://api.telegram.org/bot{settings.telegram_token}/sendMessage",
                       {"chat_id": settings.telegram_chat_id, "text": text[:4000]}, settings.timeout)
        except (urllib.error.URLError, OSError) as error:
            problems.append(f"Telegram delivery failed: {type(error).__name__}")  # Never echo the bot token.
    failed = bool(problems)
    if not settings.webhook_url and not (settings.telegram_token and settings.telegram_chat_id):
        problems.append("no alert channel is configured (MONITOR_WEBHOOK_URL or MONITOR_TELEGRAM_*)")
    return problems, failed


def main() -> int:
    settings = Settings.from_environment()
    now = datetime.now(UTC)
    alerts = evaluate(collect(settings), settings, now)
    state_path = Path(settings.state_file)
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    messages, next_state = plan_notifications(alerts, state, now, settings.repeat_hours)
    for message in messages:
        print(message, flush=True)
    problems, delivery_failed = send(settings, messages)
    for problem in problems:
        print(f"Monitor: {problem}", file=sys.stderr, flush=True)
    if not delivery_failed:  # Otherwise keep the old state so the next run sends these messages again.
        state_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = state_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(next_state, indent=2), encoding="utf-8")
        os.replace(temporary, state_path)
    if not alerts:
        print("All checks passed.", flush=True)
    return 1 if alerts else 0


if __name__ == "__main__":
    sys.exit(main())
