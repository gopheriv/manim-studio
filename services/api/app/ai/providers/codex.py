"""Codex CLI local generation adapter using the saved Codex CLI login."""
from __future__ import annotations

import base64
import binascii
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from ... import model_gateway
from ...config import get_settings
from ...proposal_runs import reserve_model_call
from ..schemas import ProviderUnavailable
from .openai import OpenAIResponsesProvider


def _npm_native_codex(wrapper: Path) -> str | None:
    """An npm install on Windows puts only codex.cmd on PATH; the native codex.exe ships inside the package.

    Shell wrappers are never executed (they would run through cmd.exe), so locate the vendored binary instead.
    """
    package = wrapper.parent / "node_modules" / "@openai" / "codex"
    patterns = (
        "node_modules/@openai/codex-win32-*/vendor/*/bin/codex.exe",
        "vendor/*/codex/codex.exe",
        "vendor/*/bin/codex.exe",
    )
    for pattern in patterns:
        for match in sorted(package.glob(pattern)):
            if match.is_file():
                return str(match.resolve())
    return None


def _codex_cli_executable() -> str | None:
    configured_path = get_settings().ai.codex_cli
    candidates = [configured_path] if configured_path else (["codex.exe", "codex"] if os.name == "nt" else ["codex"])
    for candidate in candidates:
        resolved = shutil.which(candidate) if not Path(candidate).is_file() else str(Path(candidate).resolve())
        if resolved and Path(resolved).suffix.casefold() not in {".bat", ".cmd", ".ps1"}:
            return resolved
        if resolved and not configured_path and (native := _npm_native_codex(Path(resolved))):
            return native
    return None


def _codex_cli_authenticated() -> bool:
    from ... import ai as ai_pkg

    executable = ai_pkg._codex_cli_executable()
    if not executable:
        return False
    environment = os.environ.copy()
    # The Codex provider uses the saved Codex login. Never let an inherited key silently
    # switch this provider to API-key billing.
    environment.pop("CODEX_API_KEY", None)
    environment.pop("OPENAI_API_KEY", None)
    try:
        result = ai_pkg.subprocess.run(
            [executable, "login", "status"],
            cwd=tempfile.gettempdir(),
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


class CodexCliProvider(OpenAIResponsesProvider):
    """Use the saved Codex CLI login for schema-constrained local generation."""

    def __init__(self, model: str | None = None) -> None:
        from ... import ai as ai_pkg

        configured = model if model is not None else get_settings().ai.model
        # Prefer the same model as the OpenAI adapter; fall back to the CLI's own default if the account cannot use it.
        self.model_explicit = bool(configured)
        self.model = configured or model_gateway.preferred_model()
        self.executable = ai_pkg._codex_cli_executable()
        try:
            self.timeout_seconds = int((os.environ.get("MANIM_STUDIO_CODEX_TIMEOUT_SECONDS") or "").strip() or "300")
        except ValueError as error:
            raise ProviderUnavailable("MANIM_STUDIO_CODEX_TIMEOUT_SECONDS must be a positive integer.") from error
        if self.timeout_seconds <= 0:
            raise ProviderUnavailable("MANIM_STUDIO_CODEX_TIMEOUT_SECONDS must be a positive integer.")
        if not self.executable:
            raise ProviderUnavailable("Install the Codex CLI or set MANIM_STUDIO_CODEX_CLI to its executable path.")
        if not ai_pkg._codex_cli_authenticated():
            raise ProviderUnavailable("Codex CLI is not authenticated. Run 'codex login' with the same account as the API server.")

    def _request_json(self, request_body: dict[str, Any]) -> dict[str, Any]:
        from ... import ai as ai_pkg

        text_format = request_body.get("text", {}).get("format", {})
        schema = text_format.get("schema")
        input_messages = request_body.get("input")
        if not isinstance(schema, dict) or not isinstance(input_messages, list):
            raise ProviderUnavailable("The Codex request did not include a structured-output schema.")

        prompt_parts = [
            "Generate the requested Manim Studio structured response. Do not inspect files, run commands, or use tools.",
        ]
        images: list[bytes] = []
        for item in input_messages:
            if not isinstance(item, dict):
                raise ProviderUnavailable("The Codex request contained an unsupported message.")
            role = item.get("role")
            if role not in {"developer", "user"}:
                raise ProviderUnavailable("The Codex request contained an unsupported message role.")
            content = item.get("content")
            if isinstance(content, list):
                # Vision requests: text parts become the prompt; PNG data URLs are attached with --image in order.
                texts = []
                for part in content:
                    if isinstance(part, dict) and part.get("type") == "input_text" and isinstance(part.get("text"), str):
                        texts.append(part["text"])
                    elif (
                        isinstance(part, dict)
                        and part.get("type") == "input_image"
                        and isinstance(part.get("image_url"), str)
                        and part["image_url"].startswith("data:image/png;base64,")
                    ):
                        try:
                            images.append(base64.b64decode(part["image_url"].split(",", 1)[1], validate=True))
                        except (ValueError, binascii.Error) as error:
                            raise ProviderUnavailable("The Codex request contained an invalid image.") from error
                    else:
                        raise ProviderUnavailable("The Codex request contained an unsupported message part.")
                content = "\n".join(texts)
                if images:
                    content += f"\n\n{len(images)} images are attached in frame order (frame-1 first)."
            if not isinstance(content, str):
                raise ProviderUnavailable("The Codex request contained an unsupported message.")
            prompt_parts.append(f"{role.upper()} INSTRUCTIONS:\n{content}")
        prompt_parts.append("Return only a JSON object that conforms to the supplied output schema.")
        prompt = "\n\n".join(prompt_parts)

        environment = os.environ.copy()
        environment.pop("CODEX_API_KEY", None)
        environment.pop("OPENAI_API_KEY", None)
        with tempfile.TemporaryDirectory(prefix="manim-studio-codex-") as temporary_directory:
            temporary_path = Path(temporary_directory)
            schema_path = temporary_path / "response.schema.json"
            output_path = temporary_path / "response.json"
            schema_path.write_text(json.dumps(schema), encoding="utf-8")
            image_paths = []
            for index, image in enumerate(images, 1):
                image_path = temporary_path / f"frame-{index}.png"
                image_path.write_bytes(image)
                image_paths.append(str(image_path))

            command = [
                self.executable,
                "exec",
                "--ephemeral",
                "--ignore-user-config",
                "--sandbox",
                "read-only",
                "--skip-git-repo-check",
                "--cd",
                temporary_directory,
                "--output-schema",
                str(schema_path),
                "--output-last-message",
                str(output_path),
            ]
            if effort := model_gateway.reasoning_effort():
                command.extend(["-c", f"model_reasoning_effort={effort}"])
            for image_path in image_paths:
                command.extend(["--image", image_path])

            def run(model: str | None) -> subprocess.CompletedProcess[str]:
                try:
                    return ai_pkg.subprocess.run(
                        [*command, *(["--model", model] if model else []), "-"],
                        input=prompt,
                        cwd=temporary_directory,
                        env=environment,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        text=True,
                        encoding="utf-8",
                        timeout=self.timeout_seconds,
                        check=False,
                    )
                except subprocess.TimeoutExpired as error:
                    raise ProviderUnavailable(f"Codex CLI did not finish within {self.timeout_seconds} seconds.") from error
                except OSError as error:
                    raise ProviderUnavailable(
                        "Could not start the Codex CLI. Check MANIM_STUDIO_CODEX_CLI and the API server account."
                    ) from error

            reserve_model_call(None, repair=text_format.get("name") == "manim_repair_edits")
            completed = run(self.model)
            if completed.returncode != 0 and self.model and not self.model_explicit:
                # The preferred model may not be enabled for this account; use the CLI's default model instead.
                self.model = ""
                completed = run(None)
            if completed.returncode != 0:
                raise ProviderUnavailable(f"Codex CLI failed with exit code {completed.returncode}. Check 'codex login status' and retry.")
            try:
                result = json.loads(output_path.read_text(encoding="utf-8"))
            except FileNotFoundError as error:
                raise ProviderUnavailable("Codex CLI returned no structured response.") from error
            except (json.JSONDecodeError, UnicodeDecodeError) as error:
                raise ProviderUnavailable("Codex CLI returned invalid structured JSON.") from error
        if not isinstance(result, dict):
            raise ProviderUnavailable("Codex CLI did not return a JSON object.")
        return result
