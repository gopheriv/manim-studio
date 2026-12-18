"""Conservative render dependencies and durable artifact provenance."""
from __future__ import annotations

import ast
import configparser
import hashlib
import importlib.metadata
import importlib.util
import json
import math
import os
import platform
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from fractions import Fraction
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import Field

from .resource_fingerprints import _resource_hash, _resource_stamp, content_hash, resource_group
from .resource_fingerprints import resource_hashes as _hash_files  # noqa: F401  (re-exported for tests)
from .schemas import StrictModel, preset_pixel_dimensions
from .visual.contract import VisualReport


def canonical_hash(value: Any) -> str:
    payload = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def source_digest(path: Path) -> str:
    """SHA-256 of a source file with CRLF read as LF, so a Windows checkout (the editor) and a Linux one (the
    renderer) of the same commit agree. For LF files it equals the plain content hash."""
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def _scan_compiler_sources() -> str:
    root = Path(__file__).parent
    # Include subpackages (catalog compilers live in app/catalog) so any compiler change invalidates cached output.
    sources = {path.relative_to(root).as_posix(): source_digest(path)
               for path in sorted(root.rglob("*.py")) if "__pycache__" not in path.parts}
    return "m2m.compiler.v1+" + canonical_hash(sources)


@lru_cache(maxsize=1)
def _process_compiler_version(_pid: int) -> str:
    return _scan_compiler_sources()


def compiler_version() -> str:
    """A worker runs one deployed source tree. Reloading developers must see each edit."""
    if "--reload" in sys.argv or any(
        os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}
        for name in ("MANIM_STUDIO_DEV_RELOAD", "UVICORN_RELOAD")
    ):
        return _scan_compiler_sources()
    return _process_compiler_version(os.getpid())


def renderer_environment() -> dict[str, str]:
    allowed = {
        "PATH", "SYSTEMROOT", "WINDIR", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA",
        "PYTHONUSERBASE", "TEMP", "TMP", "TMPDIR", "XDG_CACHE_HOME", "XDG_CONFIG_HOME",
        "MPLCONFIGDIR", "LANG", "LC_ALL", "LC_CTYPE",
    }
    environment = {name: value for name, value in os.environ.items() if name in allowed}
    # UTF-8 mode: Manim writes straight into render.log, which the API reads as UTF-8. Without it, Windows
    # renderers emit the ANSI code page (e.g. cp1251), garbling non-ASCII paths and messages in the Logs panel.
    environment.update(PYTHONUNBUFFERED="1", PYTHONDONTWRITEBYTECODE="1", COLUMNS="200",
                       PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    return environment


class RenderEnvironment(StrictModel):
    fingerprint: str
    engine_version: str = Field(alias="engineVersion")
    dependencies: dict[str, str]
    resources: dict[str, str]
    cacheable: bool
    findings: list[str]


def _run_tool(name: str, arguments: list[str], environment: dict[str, str]) -> str:
    executable = shutil.which(name, path=environment.get("PATH"))
    if not executable:
        raise FileNotFoundError(f"{name} is unavailable.")
    result = subprocess.run([executable, *arguments], capture_output=True, text=True,
                            encoding="utf-8", errors="replace", timeout=15, check=True, env=environment)
    return result.stdout.strip()


@lru_cache(maxsize=64)
def _tool_version(executable: Path, stamp: tuple[int, ...], flag: str, environment: tuple[tuple[str, str], ...]) -> str:
    # Resolve once to the exact binary being hashed, not a second (possibly changed) PATH lookup.
    output = _run_tool(str(executable), [flag], dict(environment)).splitlines()
    if not output:
        raise OSError("The render executable did not report a version.")
    if _resource_stamp(executable) != stamp:
        raise OSError("A render executable changed while reporting its version.")
    return output[0]


def _tool_identity(name: str, flag: str, environment: dict[str, str]) -> tuple[str, str]:
    found = shutil.which(name, path=environment.get("PATH"))
    if not found:
        raise FileNotFoundError(f"{name} is unavailable.")
    # Preserve argv[0] for multi-call installations (e.g. latex -> pdftex). stat/hash follow
    # the target, but invoking its canonical name could report a different tool/version.
    executable = Path(found).absolute()
    settings = tuple(sorted(environment.items()))
    stamp = _resource_stamp(executable)
    version = _tool_version(executable, stamp, flag, settings)
    digest = _resource_hash(executable)
    if _resource_stamp(executable) != stamp:
        raise OSError("A render executable changed during dependency capture.")
    return version, digest


def capture_environment(code: str, *, renderer: str = "cairo") -> RenderEnvironment:
    environment = renderer_environment()
    findings: list[str] = []
    dependencies = {"python": sys.version, "platform": platform.platform(), "renderer": renderer}
    resources: dict[str, str] = {}
    for name in ("manim", "numpy", "scipy", "Pillow", "pycairo", "manimpango", "av", "sympy"):
        try:
            dependencies[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            dependencies[name] = "unavailable"
    for name in ("ffmpeg", "ffprobe"):
        try:
            dependencies[name], resources[name] = _tool_identity(name, "-version", environment)
        except (OSError, subprocess.SubprocessError) as error:
            findings.append(f"{name} could not be fingerprinted ({type(error).__name__}).")

    try:
        spec = importlib.util.find_spec("manim")
        if spec is None or spec.origin is None:
            raise FileNotFoundError("Manim is unavailable.")
        root = Path(spec.origin).parent
        # Include patched engine sources as well as the installed version.
        resources["manim"] = resource_group((root,), suffixes=frozenset({".py", ".cfg", ".json", ".j2"}))
        user_config = (Path(environment.get("APPDATA", str(Path.home()))) / "Manim" / "manim.cfg"
                       if os.name == "nt" else
                       Path(environment.get("XDG_CONFIG_HOME", str(Path.home() / ".config"))) / "manim" / "manim.cfg")
        resources["userConfig"] = resource_group(files=(user_config.resolve(),))
        parser = configparser.ConfigParser()
        parser.read([root / "_config/default.cfg", user_config])
        template = parser.get("CLI", "tex_template", fallback="").strip()
        if template:
            template_path = Path(template).expanduser()
            if not template_path.is_absolute():
                raise OSError("A relative user TeX template cannot be fingerprinted before rendering.")
            resources["texTemplate"] = resource_group(files=(template_path.resolve(),))
            findings.append("Custom TeX templates require fresh native rendering of their external dependencies.")
        resources["environment"] = canonical_hash(environment)
        resources["backend"] = compiler_version()
    except OSError as error:
        findings.append(f"Manim configuration could not be fingerprinted ({type(error).__name__}).")

    calls = [node for node in ast.walk(ast.parse(code)) if isinstance(node, ast.Call)
             and isinstance(node.func, ast.Name)]
    text_calls = [call for call in calls if call.func.id in {"Text", "MarkupText", "Paragraph", "Code"}]
    if text_calls:
        try:
            families = {"sans-serif", "serif", "monospace"}
            for call in text_calls:
                for option in call.keywords:
                    if option.arg == "font":
                        if not isinstance(option.value, ast.Constant) or not isinstance(option.value.value, str):
                            raise ValueError("A dynamic font cannot be resolved before rendering.")
                        families.add(option.value.value)
                if call.func.id == "MarkupText":
                    markup = call.args[0] if call.args else None
                    if not isinstance(markup, ast.Constant) or not isinstance(markup.value, str):
                        raise ValueError("Dynamic markup requires a fresh native render.")
                    if re.search(r"\b(?:font|font_desc|font_family|face)\s*=", markup.value):
                        raise ValueError("Markup font overrides require a fresh native render.")
            charset = " ".join(f"{ord(character):x}" for character in sorted(set(code)) if not character.isspace())
            font_paths: set[Path] = set()
            selections = []
            for family in sorted(families):
                for style in ("Regular", "Bold", "Italic", "Bold Italic"):
                    selection = _run_tool("fc-match", ["-s", "-f", "%{file}\n", f"{family}:style={style}:charset={charset}"], environment)
                    selections.append(selection)
                    font_paths.update(Path(line).resolve() for line in selection.splitlines() if line)
            if not font_paths:
                raise ValueError("The font inventory is empty.")
            resources["fonts"] = resource_group(files=tuple(sorted(font_paths)))
            resources["fontMatch"] = canonical_hash(selections)
            font_config = _run_tool("fc-conflist", [], environment)
            configured = {Path(match).resolve() for match in re.findall(r"^[+-] (.+?): ", font_config, re.MULTILINE)}
            if not configured:
                raise ValueError("Font configuration paths could not be resolved.")
            resources["fontConfig"] = resource_group(files=tuple(sorted(configured)))
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            findings.append(f"Font dependencies could not be fingerprinted ({type(error).__name__}).")

    # These constructors create TeX objects internally, including BarChart's
    # axis labels and the numeric labels on numbered NumberLines.
    tex_constructors = {"MathTex", "Tex", "Matrix", "BraceLabel", "DecimalNumber", "Integer",
                        "MathTable", "BulletedList", "Title", "BarChart"}
    has_tex = any(
        call.func.id in tex_constructors
        or (call.func.id == "NumberLine" and any(
            option.arg == "include_numbers" and not (isinstance(option.value, ast.Constant) and option.value.value is False)
            for option in call.keywords
        ))
        for call in calls
    )
    if has_tex:
        try:
            roots = _run_tool("kpsewhich", ["-expand-path=$TEXMF"], environment).split(os.pathsep)
            if not roots or any(not root.strip() or "$" in root or "{" in root for root in roots):
                raise ValueError("The TeX resource roots could not be expanded.")
            tex_roots = tuple(Path(value.removeprefix("!!").rstrip("/")).resolve() for value in roots)
            directories = tuple(root / directory for root in tex_roots
                                for directory in ("tex", "fonts", "bibtex", "metafont", "miktex/config", "web2c"))
            if not any(directory.is_dir() for directory in directories):
                raise ValueError("The TeX dependency inventory is empty.")
            resources["tex"] = resource_group(directories, tuple(root / "texmf.cnf" for root in tex_roots))
            resources["texFormats"] = resource_group(tuple(root / "miktex/data/le" for root in tex_roots),
                                                    suffixes=frozenset({".fmt", ".base"}))
            for name in ("latex", "dvisvgm"):
                dependencies[name], resources[name] = _tool_identity(name, "--version", environment)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            findings.append(f"TeX dependencies could not be fingerprinted ({type(error).__name__}).")

    fingerprint = canonical_hash({"dependencies": dependencies, "resources": resources, "findings": findings})
    return RenderEnvironment(fingerprint=fingerprint, engineVersion=dependencies["manim"],
                             dependencies=dependencies, resources=resources, cacheable=not findings, findings=findings)


class RenderIdentity(StrictModel):
    schema_version: Literal["m2m.render.v1"] = Field(default="m2m.render.v1", alias="schemaVersion")
    ir_digest: str | None = Field(default=None, alias="irDigest")
    source_hash: str = Field(alias="sourceHash")
    compiler_version: str = Field(alias="compilerVersion")
    render_profile: dict[str, Any] = Field(alias="renderProfile")
    asset_hashes: dict[str, str] = Field(default_factory=dict, alias="assetHashes")
    environment: RenderEnvironment

    def cache_key(self) -> str:
        return canonical_hash(self.model_dump(mode="json", by_alias=True))


def render_identity(
    code: str,
    *,
    ir_digest: str | None = None,
    profile: dict[str, Any] | None = None,
    compiler: str | None = None,
    renderer: str = "cairo",
    asset_hashes: dict[str, str] | None = None,
) -> RenderIdentity:
    return RenderIdentity(
        irDigest=ir_digest,
        sourceHash=hashlib.sha256(code.encode("utf-8")).hexdigest(),
        compilerVersion=compiler or compiler_version(),
        renderProfile=profile or {},
        assetHashes=asset_hashes or {},
        environment=capture_environment(code, renderer=renderer),
    )


class VideoVerification(StrictModel):
    sha256: str
    size_bytes: int = Field(alias="sizeBytes")
    codec: str
    width: int
    height: int
    frame_rate: str = Field(alias="frameRate")
    average_frame_rate: str | None = Field(default=None, alias="averageFrameRate")
    duration: float
    decoded: bool = True


class RendererProvenance(StrictModel):
    """Where a remotely rendered MP4 came from; the editor verified its size and SHA-256 against the manifest."""
    name: str
    host: str
    remote_job_id: str = Field(alias="remoteJobId")
    downloaded_at: datetime = Field(alias="downloadedAt")


class ArtifactManifest(StrictModel):
    schema_version: Literal["m2m.artifact.v1"] = Field(default="m2m.artifact.v1", alias="schemaVersion")
    job_id: str | None = Field(default=None, alias="jobId")
    project_id: str | None = Field(default=None, alias="projectId")
    scene_id: str | None = Field(default=None, alias="sceneId")
    revision: str | None = None
    identity: RenderIdentity
    started_at: datetime = Field(alias="startedAt")
    completed_at: datetime = Field(alias="completedAt")
    artifact: str
    verification: VideoVerification
    environment_stable: bool = Field(alias="environmentStable")
    diagnostics: list[str] = Field(default_factory=list)
    visual_report: VisualReport | None = Field(default=None, alias="visualReport")
    renderer: RendererProvenance | None = None


def verify_video(path: Path, timeout: float, *, deadline: float | None = None) -> VideoVerification:
    environment = renderer_environment()
    ffprobe = shutil.which("ffprobe", path=environment.get("PATH"))
    ffmpeg = shutil.which("ffmpeg", path=environment.get("PATH"))
    if not ffprobe or not ffmpeg:
        raise FileNotFoundError("FFmpeg and ffprobe are required to verify a render.")

    def remaining() -> float:
        if deadline is None:
            return timeout
        available = deadline - time.monotonic()
        if available <= 0:
            raise TimeoutError("Video verification exceeded its time limit.")
        return min(timeout, available)

    try:
        probe = subprocess.run([
            ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
            "stream=codec_name,width,height,r_frame_rate,avg_frame_rate:format=duration", "-of", "json", str(path),
        ], capture_output=True, timeout=remaining(), check=True, env=environment)
        result = json.loads(probe.stdout)
        stream = result["streams"][0]
        width, height, duration = int(stream["width"]), int(stream["height"]), float(result["format"]["duration"])
        rate, average_rate = stream["r_frame_rate"], stream["avg_frame_rate"]
        codec = stream["codec_name"]
        if width <= 0 or height <= 0 or not math.isfinite(duration) or duration <= 0 or Fraction(rate) <= 0 or Fraction(average_rate) <= 0:
            raise ValueError("The rendered video has invalid dimensions, frame rate, or duration.")
        subprocess.run([ffmpeg, "-v", "error", "-xerror", "-i", str(path), "-map", "0:v:0", "-f", "null", "-"],
                       capture_output=True, timeout=remaining(), check=True, env=environment)
    except subprocess.TimeoutExpired as error:
        raise TimeoutError("Video verification exceeded its time limit.") from error
    except subprocess.CalledProcessError as error:
        raise RuntimeError("The rendered MP4 could not be fully decoded.") from error
    except (KeyError, IndexError, TypeError, ZeroDivisionError) as error:
        raise ValueError("The rendered MP4 has incomplete video metadata.") from error
    return VideoVerification(sha256=content_hash(path), sizeBytes=path.stat().st_size, codec=codec,
                             width=width, height=height, frameRate=rate, averageFrameRate=average_rate, duration=duration)


def verify_profile(video: VideoVerification, profile: dict[str, Any]) -> None:
    if "frameRate" in profile and Fraction(video.frame_rate) != Fraction(str(profile["frameRate"])):
        raise ValueError("The rendered frame rate differs from the selected profile.")
    width, height = profile.get("pixelWidth"), profile.get("pixelHeight")
    if width is None and height is None and profile.get("quality") in {"preview", "production"}:
        width, height = preset_pixel_dimensions(profile["quality"])
    if width is not None and (video.width, video.height) != (width, height):
        raise ValueError("The rendered dimensions differ from the selected profile.")
