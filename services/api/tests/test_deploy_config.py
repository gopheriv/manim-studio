import re
from pathlib import Path

import yaml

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
