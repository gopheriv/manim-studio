import re
from pathlib import Path

import yaml

from app.observability.metrics import registry

REPO_ROOT = Path(__file__).resolve().parents[3]
COMPOSE_PATH = REPO_ROOT / "docker-compose.yml"
NGINX_CONF_PATH = REPO_ROOT / "deploy" / "nginx.conf"
NGINX_HOSTED_CONF_PATH = REPO_ROOT / "deploy" / "nginx-hosted.conf"


def _strip_nginx_comments(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]


def _extract_nginx_block(text: str, header_pattern: str) -> str:
    match = re.search(header_pattern, text)
    assert match is not None, f"Could not find block matching {header_pattern!r}"
    open_brace_index = text.find("{", match.start())
    assert open_brace_index != -1, f"Missing opening brace for {header_pattern!r}"

    depth = 0
    for index in range(open_brace_index, len(text)):
        char = text[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[open_brace_index + 1 : index]
    raise AssertionError(f"Unclosed block for {header_pattern!r}")


def test_compose_passes_the_documented_render_limits_on() -> None:
    services = yaml.safe_load(COMPOSE_PATH.read_text(encoding="utf-8"))["services"]
    template = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    for name in ("RENDER_TIMEOUT_SECONDS", "RENDER_STALL_SECONDS", "RENDER_MAX_SECONDS"):
        setting = f"MANIM_STUDIO_{name}"
        documented = re.search(rf"^{setting}=(.*)$", template, re.MULTILINE)
        assert documented is not None, setting
        for service in ("api", "render-worker"):  # Both work out the ceiling, so both must see the same values.
            assert services[service]["environment"][setting] == f"${{{setting}:-{documented.group(1)}}}"
    # The containers have no graphics card. The template says that this one stays on the computer itself.
    assert all("MANIM_STUDIO_VIDEO_ENCODER" not in service.get("environment", {}) for service in services.values())
    assert "Only for a computer that renders by itself" in template


def test_the_colab_tunnel_is_described_in_one_way() -> None:
    command = 'ssh -N -L 127.0.0.1:18000:127.0.0.1:8000 -o "ProxyCommand=colab ssh --proxy-mode -s m2m-render" root@colab'
    for place in ("docs/COLAB_GUIDE.md", "notebooks/01_colab_remote_renderer.ipynb",
                  "apps/web/src/components/renderer/RendererSettingsDialog.tsx"):
        text = (REPO_ROOT / place).read_text(encoding="utf-8").replace('\\"', '"')
        assert command in text and text.count("colab ssh --proxy-mode -- ") == 0, place


def test_compose_pids_limits_and_security_invariants() -> None:
    compose = yaml.safe_load(COMPOSE_PATH.read_text(encoding="utf-8"))
    services = compose["services"]

    expected_pids = {
        "db": 256,
        "redis": 64,
        "qdrant": 256,
        "api": 256,
        "render-worker": 256,
        "web": 64,
    }
    for service_name, expected_limit in expected_pids.items():
        assert services[service_name]["pids_limit"] == expected_limit

    assert services["web"]["read_only"] is True
    assert services["web"]["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in services["web"]["security_opt"]
    assert services["web"]["ports"] == ["5173:8080"]
    assert services["web"]["networks"] == ["studio-internal", "studio-egress"]

    assert services["api"]["read_only"] is True
    assert services["api"]["user"] == "10001:10001"
    assert services["api"]["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in services["api"]["security_opt"]
    assert services["api"]["ports"] == ["127.0.0.1:8000:8000"]
    assert "healthcheck" in services["api"]

    assert services["render-worker"]["read_only"] is True
    assert services["render-worker"]["user"] == "10001:10001"
    assert services["render-worker"]["networks"] == ["studio-internal"]
    assert "healthcheck" not in services["render-worker"]

    assert "healthcheck" in services["db"]
    assert "healthcheck" in services["redis"]
    assert "healthcheck" not in services["qdrant"]
    assert services["db"]["networks"] == ["studio-internal"]
    assert services["redis"]["networks"] == ["studio-internal"]
    assert services["qdrant"]["networks"] == ["studio-internal"]


def test_nginx_api_location_sets_proxy_connect_timeout() -> None:
    nginx_text = NGINX_CONF_PATH.read_text(encoding="utf-8")
    api_block = _extract_nginx_block(nginx_text, r"location\s+/api/\s*\{")
    directives = _strip_nginx_comments(api_block)

    assert "proxy_connect_timeout 5s;" in directives
    assert "proxy_read_timeout 700s;" in directives
    assert "proxy_send_timeout 120s;" in directives
    assert "proxy_pass http://manim_studio_api;" in directives


def test_nginx_hosted_tls_hardening_without_localhost_hsts() -> None:
    hosted_text = NGINX_HOSTED_CONF_PATH.read_text(encoding="utf-8")
    directives = _strip_nginx_comments(hosted_text)

    assert "listen 8443 ssl;" in directives
    assert "ssl_protocols TLSv1.2 TLSv1.3;" in directives
    assert "ssl_session_cache shared:SSL:10m;" in directives
    assert "ssl_session_tickets off;" in directives

    nginx_text = NGINX_CONF_PATH.read_text(encoding="utf-8")
    assert "Strict-Transport-Security" not in hosted_text
    assert "Strict-Transport-Security" not in nginx_text


def test_every_alert_reads_a_metric_the_api_exports():
    rules = [rule for group in yaml.safe_load((REPO_ROOT / "deploy/observability/alerts.yml").read_text(encoding="utf-8"))["groups"]
             for rule in group["rules"]]
    known = {collector.name for collector in registry.all_collectors()}
    for rule in rules:
        for name in re.findall(r"manim_studio_\w+", rule["expr"]):
            assert name in known or re.sub(r"_(bucket|count|sum)$", "", name) in known, f"{rule['alert']} reads {name}"
    assert {"ManimStudioRateLimiterDegraded", "ManimStudioRenderQueueStalled"} <= {rule["alert"] for rule in rules}
