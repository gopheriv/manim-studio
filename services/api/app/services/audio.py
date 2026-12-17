"""Audio probing, waveform peaks, TTS voiceover synthesis, subtitle generation, and FFmpeg muxing."""
from __future__ import annotations

import array
import json
import math
import os
import re
import shutil
import subprocess
import sys
import textwrap
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from ..account_quotas import preflight_ai_call, release_ai_call
from ..config import get_settings
from ..http_client import HTTPStatusError, HTTPTransportError, request_bytes
from ..render_identity import renderer_environment
from ..schemas import AudioClip

_MAX_WAVEFORM_PCM_BYTES = 9_600_000  # 10 minutes @ 8 kHz mono s16le
_OPENAI_TTS_VOICES = ("alloy", "ash", "coral", "echo", "fable", "nova", "onyx", "sage", "shimmer")
_WINDOWS_SAPI_LIST_SCRIPT = (
    "Add-Type -AssemblyName System.Speech; "
    "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
    "try { $s.GetInstalledVoices() | ForEach-Object { $_.VoiceInfo.Name } } finally { $s.Dispose() }"
)
_WINDOWS_SAPI_SYNTH_SCRIPT = (
    "Add-Type -AssemblyName System.Speech; "
    "$text = [System.IO.File]::ReadAllText($env:MANIM_TTS_TEXT_FILE, [System.Text.Encoding]::UTF8); "
    "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
    "try { "
    "  if ($env:MANIM_TTS_VOICE) { $s.SelectVoice($env:MANIM_TTS_VOICE) }; "
    "  if ($env:MANIM_TTS_RATE) { $s.Rate = [int]$env:MANIM_TTS_RATE }; "
    "  $s.SetOutputToWaveFile($env:MANIM_TTS_OUT_FILE); "
    "  $s.Speak($text); "
    "} finally { $s.Dispose() }"
)


class AudioServiceError(RuntimeError):
    """Raised when audio probing, TTS synthesis, or FFmpeg muxing cannot complete."""


def _tool(name: str) -> str:
    env = renderer_environment()
    executable = shutil.which(name, path=env.get("PATH"))
    if not executable:
        raise AudioServiceError(f"{name} is required for audio processing and was not found on PATH.")
    return executable


def _probe_video_duration(video_path: Path, timeout: float = 30.0) -> float:
    ffprobe = _tool("ffprobe")
    env = renderer_environment()
    result = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "json",
            str(video_path),
        ],
        capture_output=True,
        timeout=timeout,
        check=True,
        env=env,
    )
    payload = json.loads(result.stdout or b"{}")
    duration = float(payload.get("format", {}).get("duration", 0.0))
    if not math.isfinite(duration) or duration <= 0:
        raise AudioServiceError("Could not determine video duration for audio muxing.")
    return duration


def probe_audio_file(path: Path, *, bars: int = 48, timeout: float = 30.0) -> dict[str, Any]:
    """Probe an audio file with ffprobe and compute normalized waveform amplitude peaks."""
    ffprobe = _tool("ffprobe")
    env = renderer_environment()
    try:
        probe = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                "-select_streams",
                "a:0",
                "-show_entries",
                "stream=codec_name,sample_rate,channels:format=duration",
                "-of",
                "json",
                str(path),
            ],
            capture_output=True,
            timeout=timeout,
            check=True,
            env=env,
        )
        data = json.loads(probe.stdout or b"{}")
        streams = data.get("streams") or []
        if not streams:
            raise AudioServiceError("The file does not contain a readable audio stream.")
        stream = streams[0]
        duration_raw = stream.get("duration") or (data.get("format") or {}).get("duration")
        duration = float(duration_raw)
        if not math.isfinite(duration) or duration <= 0:
            raise AudioServiceError("Audio stream has an invalid duration.")
        sample_rate = int(stream["sample_rate"]) if stream.get("sample_rate") else None
        channels = int(stream["channels"]) if stream.get("channels") else None
        codec = str(stream.get("codec_name")) if stream.get("codec_name") else None
    except subprocess.TimeoutExpired as error:
        raise AudioServiceError("Probing the audio file timed out.") from error
    except (subprocess.SubprocessError, ValueError, KeyError, TypeError) as error:
        if isinstance(error, AudioServiceError):
            raise
        raise AudioServiceError("Could not read audio metadata from this file.") from error

    peaks = _compute_waveform_peaks(path, bars=max(8, min(128, bars)), timeout=timeout)
    return {
        "duration": round(duration, 3),
        "sampleRate": sample_rate,
        "channels": channels,
        "codec": codec,
        "peaks": peaks,
    }


def _compute_waveform_peaks(path: Path, *, bars: int, timeout: float) -> list[float]:
    ffmpeg = shutil.which("ffmpeg", path=renderer_environment().get("PATH"))
    if not ffmpeg:
        return [0.25] * bars
    try:
        result = subprocess.run(
            [
                ffmpeg,
                "-v",
                "error",
                "-i",
                str(path),
                "-t",
                "600",
                "-ac",
                "1",
                "-ar",
                "8000",
                "-f",
                "s16le",
                "-",
            ],
            capture_output=True,
            timeout=timeout,
            check=True,
            env=renderer_environment(),
        )
        raw = result.stdout[:_MAX_WAVEFORM_PCM_BYTES]
    except (OSError, subprocess.SubprocessError):
        return [0.25] * bars

    even_len = len(raw) - (len(raw) % 2)
    if even_len < 2:
        return [0.05] * bars
    samples = array.array("h")
    samples.frombytes(raw[:even_len])
    if sys.byteorder != "little":
        samples.byteswap()
    total = len(samples)
    if total == 0:
        return [0.05] * bars
    bucket_size = max(1, total // bars)
    raw_peaks: list[int] = []
    for index in range(bars):
        start = min(total - 1, index * bucket_size)
        end = total if index == bars - 1 else min(total, start + bucket_size)
        chunk = samples[start:end]
        if not chunk:
            raw_peaks.append(0)
            continue
        hi = max(chunk)
        lo = min(chunk)
        raw_peaks.append(max(abs(hi), abs(lo)))
    peak_max = max(raw_peaks) or 1
    return [round(max(0.04, value / peak_max), 3) for value in raw_peaks]


@lru_cache(maxsize=1)
def _windows_sapi_voices() -> tuple[str, ...]:
    if sys.platform != "win32":
        return ()
    powershell = shutil.which("powershell.exe") or shutil.which("powershell")
    if not powershell:
        return ()
    try:
        result = subprocess.run(
            [powershell, "-NoProfile", "-NonInteractive", "-Command", _WINDOWS_SAPI_LIST_SCRIPT],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=8,
            check=False,
        )
        if result.returncode != 0:
            return ()
        return tuple(line.strip() for line in (result.stdout or "").splitlines() if line.strip())
    except (OSError, subprocess.SubprocessError):
        return ()


def _linux_tts_binary() -> str | None:
    if sys.platform == "win32":
        return None
    for candidate in ("espeak-ng", "espeak", "pico2wave"):
        found = shutil.which(candidate)
        if found:
            return found
    return None


def list_tts_capabilities() -> dict[str, Any]:
    """Report available voiceover synthesis providers, voices, and FFmpeg readiness."""
    ai_cfg = get_settings().ai
    openai_available = bool(ai_cfg.openai_api_key)
    local_voices = list(_windows_sapi_voices()) if sys.platform == "win32" else ([] if _linux_tts_binary() is None else ["default"])
    local_available = bool(local_voices)
    ffmpeg_available = shutil.which("ffmpeg", path=renderer_environment().get("PATH")) is not None
    default_provider: str | None = (
        "openai" if openai_available else ("local" if local_available else None)
    )
    return {
        "ffmpegAvailable": ffmpeg_available,
        "defaultProvider": default_provider,
        "providers": {
            "openai": {
                "available": openai_available,
                "voices": list(_OPENAI_TTS_VOICES),
                "model": "gpt-4o-mini-tts",
            },
            "local": {
                "available": local_available,
                "engine": "windows_sapi" if sys.platform == "win32" else (Path(_linux_tts_binary() or "").name or None),
                "voices": local_voices,
            },
        },
    }


def synthesize_speech(
    text: str,
    *,
    provider: Literal["auto", "openai", "local"] = "auto",
    voice: str | None = None,
    speed: float = 1.0,
    dest_dir: Path,
) -> tuple[Path, str, str]:
    """Synthesize speech audio into ``dest_dir``. Returns ``(audio_path, media_type, resolved_provider)``."""
    cleaned = text.strip()
    if not cleaned:
        raise AudioServiceError("Voiceover script text cannot be empty.")
    caps = list_tts_capabilities()
    resolved = provider
    if provider == "auto":
        if caps["providers"]["openai"]["available"]:
            resolved = "openai"
        elif caps["providers"]["local"]["available"]:
            resolved = "local"
        else:
            raise AudioServiceError("No TTS voiceover engine is available. Upload an audio file or configure OPENAI_API_KEY.")

    if resolved == "openai":
        return _synthesize_openai(cleaned, voice=voice, speed=speed, dest_dir=dest_dir)
    if resolved == "local":
        return _synthesize_local(cleaned, voice=voice, speed=speed, dest_dir=dest_dir)
    raise AudioServiceError(f"Unsupported TTS provider '{provider}'.")


def _synthesize_openai(text: str, *, voice: str | None, speed: float, dest_dir: Path) -> tuple[Path, str, str]:
    ai_cfg = get_settings().ai
    if not ai_cfg.openai_api_key:
        raise AudioServiceError("OPENAI_API_KEY is not configured for OpenAI TTS.")
    selected_voice = voice if voice in _OPENAI_TTS_VOICES else "alloy"
    url = f"{ai_cfg.openai_base_url.rstrip('/')}/audio/speech"
    payload = json.dumps(
        {
            "model": "gpt-4o-mini-tts",
            "input": text,
            "voice": selected_voice,
            "speed": round(max(0.5, min(2.0, speed)), 2),
            "response_format": "mp3",
        }
    ).encode("utf-8")
    token = preflight_ai_call()
    completed = False
    try:
        response = request_bytes(
            "POST",
            url,
            body=payload,
            headers={
                "Authorization": f"Bearer {ai_cfg.openai_api_key}",
                "Content-Type": "application/json",
            },
            timeout=min(120.0, ai_cfg.openai_timeout_seconds),
            max_bytes=16 * 1024 * 1024,
        )
        completed = True
    except (HTTPStatusError, HTTPTransportError) as error:
        raise AudioServiceError(f"OpenAI TTS request failed: {error}") from error
    finally:
        release_ai_call(token, succeeded=completed)
    output_path = dest_dir / "voiceover.mp3"
    output_path.write_bytes(response.body)
    return output_path, "audio/mpeg", "openai"


def _synthesize_local(text: str, *, voice: str | None, speed: float, dest_dir: Path) -> tuple[Path, str, str]:
    output_path = dest_dir / "voiceover.wav"
    if sys.platform == "win32":
        powershell = shutil.which("powershell.exe") or shutil.which("powershell")
        if not powershell:
            raise AudioServiceError("PowerShell is unavailable for Windows SAPI voiceover synthesis.")
        voices = _windows_sapi_voices()
        if not voices:
            raise AudioServiceError("No Windows SAPI speech voices are installed on this host.")
        selected_voice = voice if voice in voices else ""
        rate = max(-5, min(5, round((speed - 1.0) * 6)))
        script_file = dest_dir / "script.txt"
        script_file.write_text(text, encoding="utf-8")
        env = dict(os.environ)
        env["MANIM_TTS_TEXT_FILE"] = str(script_file)
        env["MANIM_TTS_OUT_FILE"] = str(output_path)
        env["MANIM_TTS_VOICE"] = selected_voice
        env["MANIM_TTS_RATE"] = str(rate)
        try:
            result = subprocess.run(
                [powershell, "-NoProfile", "-NonInteractive", "-Command", _WINDOWS_SAPI_SYNTH_SCRIPT],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
                env=env,
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            raise AudioServiceError("Local voiceover synthesis timed out.") from error
        finally:
            script_file.unlink(missing_ok=True)
        if result.returncode != 0 or not output_path.is_file() or output_path.stat().st_size < 44:
            detail = (result.stderr or result.stdout or "").strip()[:300]
            raise AudioServiceError(f"Local voiceover synthesis failed. {detail}".strip())
        return output_path, "audio/wav", "local"

    binary = _linux_tts_binary()
    if not binary:
        raise AudioServiceError("No local TTS binary (espeak-ng/espeak/pico2wave) is installed. Upload audio or configure OPENAI_API_KEY.")
    name = Path(binary).name
    try:
        if name == "pico2wave":
            cmd = [binary, "-w", str(output_path), text]
            subprocess.run(cmd, capture_output=True, timeout=30, check=True)
        else:
            wpm = max(90, min(320, round(165 * speed)))
            cmd = [binary, "-s", str(wpm), "-w", str(output_path), "--stdin"]
            subprocess.run(cmd, input=text.encode("utf-8"), capture_output=True, timeout=30, check=True)
    except (OSError, subprocess.SubprocessError) as error:
        raise AudioServiceError(f"Local TTS ({name}) synthesis failed: {error}") from error
    if not output_path.is_file() or output_path.stat().st_size < 44:
        raise AudioServiceError("Local TTS produced an empty audio file.")
    return output_path, "audio/wav", "local"


def _format_timestamp(seconds: float, *, vtt: bool) -> str:
    ms_total = max(0, round(seconds * 1000))
    hours, rem = divmod(ms_total, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, millis = divmod(rem, 1000)
    sep = "." if vtt else ","
    return f"{hours:02d}:{minutes:02d}:{secs:02d}{sep}{millis:03d}"


def build_subtitles(clips: list[AudioClip], fmt: Literal["srt", "vtt"]) -> str:
    """Build synchronized SRT or WebVTT subtitles from non-muted audio clips with captionText."""
    cues = [
        clip
        for clip in clips
        if not clip.muted and clip.caption_text and clip.caption_text.strip()
    ]
    cues.sort(key=lambda item: (item.start, item.id))
    vtt = fmt == "vtt"
    lines: list[str] = ["WEBVTT", ""] if vtt else []
    for index, clip in enumerate(cues, start=1):
        start = max(0.0, clip.start)
        duration = clip.duration if clip.duration is not None and clip.duration > 0 else 3.0
        end = max(start + 0.2, start + duration)
        cleaned = re.sub(r"\s+", " ", (clip.caption_text or "").strip())
        wrapped = "\n".join(textwrap.wrap(cleaned, width=64) or [cleaned])
        if not vtt:
            lines.append(str(index))
        lines.append(f"{_format_timestamp(start, vtt=vtt)} --> {_format_timestamp(end, vtt=vtt)}")
        lines.append(wrapped)
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def mux_audio_tracks(
    video_path: Path,
    clips: list[tuple[AudioClip, Path]],
    output_path: Path,
    *,
    timeout: float = 120.0,
) -> None:
    """Mux timed audio clips onto ``video_path`` using FFmpeg (-c:v copy, AAC 192k stereo)."""
    active = [(clip, path) for clip, path in clips if not clip.muted]
    if not active:
        shutil.copy2(video_path, output_path)
        return
    ffmpeg = _tool("ffmpeg")
    env = renderer_environment()
    video_duration = _probe_video_duration(video_path, timeout=min(30.0, timeout))

    command: list[str] = [ffmpeg, "-y", "-v", "error", "-i", str(video_path)]
    filter_parts: list[str] = []
    mix_labels: list[str] = []

    for index, (clip, audio_path) in enumerate(active):
        input_idx = index + 1
        command.extend(["-i", str(audio_path)])
        chain: list[str] = []
        if clip.trim_start > 0 or clip.duration is not None:
            trim_opts: list[str] = []
            if clip.trim_start > 0:
                trim_opts.append(f"start={clip.trim_start:.3f}")
            if clip.duration is not None:
                trim_opts.append(f"duration={clip.duration:.3f}")
            chain.append("atrim=" + ":".join(trim_opts))
        chain.append("asetpts=PTS-STARTPTS")
        chain.append("aresample=48000")
        chain.append("aformat=channel_layouts=stereo")
        chain.append(f"volume={clip.volume:.4f}")
        if clip.fade_in > 0:
            chain.append(f"afade=t=in:st=0:d={clip.fade_in:.3f}")
        if clip.fade_out > 0 and clip.duration is not None and clip.duration > clip.fade_out:
            fade_out_start = max(0.0, clip.duration - clip.fade_out)
            chain.append(f"afade=t=out:st={fade_out_start:.3f}:d={clip.fade_out:.3f}")
        delay_ms = round(max(0.0, clip.start) * 1000)
        if delay_ms > 0:
            chain.append(f"adelay={delay_ms}:all=1")
        label = f"a{index}"
        filter_parts.append(f"[{input_idx}:a]{','.join(chain)}[{label}]")
        mix_labels.append(f"[{label}]")

    if len(mix_labels) == 1:
        filter_parts.append(
            f"{mix_labels[0]}alimiter=limit=0.95,apad,atrim=0:{video_duration:.3f},asetpts=PTS-STARTPTS[aout]"
        )
    else:
        joined = "".join(mix_labels)
        filter_parts.append(
            f"{joined}amix=inputs={len(mix_labels)}:duration=longest:dropout_transition=0:normalize=0,"
            f"alimiter=limit=0.95,apad,atrim=0:{video_duration:.3f},asetpts=PTS-STARTPTS[aout]"
        )

    command.extend([
        "-filter_complex",
        ";".join(filter_parts),
        "-map",
        "0:v:0",
        "-map",
        "[aout]",
        "-c:v",
        "copy",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-movflags",
        "+faststart",
        str(output_path),
    ])

    try:
        result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, env=env, check=False)
    except subprocess.TimeoutExpired as error:
        raise AudioServiceError("FFmpeg audio muxing timed out.") from error
    if result.returncode != 0 or not output_path.is_file() or output_path.stat().st_size < 1024:
        detail = (result.stderr or "").strip()[-600:]
        raise AudioServiceError(f"FFmpeg audio muxing failed (exit {result.returncode}). {detail}".strip())
