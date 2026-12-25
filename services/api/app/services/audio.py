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
import threading
import time
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from ..account_quotas import release_ai_call, reserve_ai_call
from ..audio_policy import AUDIO_PROCESSING_UNAVAILABLE, AUDIO_RENDER_UNAVAILABLE, audio_processing_blocked
from ..config import get_settings
from ..http_client import HTTPStatusError, HTTPTransportError, request_bytes
from ..render_identity import renderer_environment
from ..schemas import AudioClip

_WAVEFORM_SAMPLE_RATE = 8000
_MAX_WAVEFORM_SECONDS = 600
_MAX_WAVEFORM_PCM_BYTES = _MAX_WAVEFORM_SECONDS * _WAVEFORM_SAMPLE_RATE * 2  # 10 minutes @ 8 kHz mono s16le
_WAVEFORM_READ_CHUNK = 64 * 1024
# User-supplied audio may be a playlist or container that references other resources. Only local files and pipes
# may be opened, so FFmpeg never follows network, concat, or subfile references while decoding an upload.
_SAFE_INPUT_PROTOCOLS = ("-protocol_whitelist", "file,pipe")
# Narration longer than the rendered animation holds the final frame instead of being cut off.
_AUDIO_HOLD_TOLERANCE_SECONDS = 0.05
_OPENAI_TTS_MODEL = "gpt-4o-mini-tts"
# Conservative reservation inputs for one speech request: at most one text token per two UTF-8 bytes, and spoken
# output of about 12 characters per second at 1x speed producing at most 25 audio tokens per second. The /audio/speech
# endpoint reports no usage, so the full reservation is kept on success, as for other calls with unknown usage.
_TTS_INPUT_BYTES_PER_TOKEN = 2
_TTS_CHARACTERS_PER_SECOND = 12.0
_TTS_AUDIO_TOKENS_PER_SECOND = 25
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


def _probe_duration(media_path: Path, timeout: float = 30.0, *, label: str = "video") -> float:
    ffprobe = _tool("ffprobe")
    env = renderer_environment()
    try:
        result = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                *_SAFE_INPUT_PROTOCOLS,
                "-show_entries",
                "format=duration",
                "-of",
                "json",
                str(media_path),
            ],
            capture_output=True,
            timeout=timeout,
            check=True,
            env=env,
        )
        payload = json.loads(result.stdout or b"{}")
        duration = float(payload.get("format", {}).get("duration", 0.0))
    except subprocess.TimeoutExpired as error:
        raise AudioServiceError(f"Probing the {label} duration timed out.") from error
    except (subprocess.SubprocessError, ValueError, TypeError) as error:
        raise AudioServiceError(f"Could not determine the {label} duration for audio muxing.") from error
    if not math.isfinite(duration) or duration <= 0:
        raise AudioServiceError(f"Could not determine the {label} duration for audio muxing.")
    return duration


def _probe_video_duration(video_path: Path, timeout: float = 30.0) -> float:
    return _probe_duration(video_path, timeout, label="video")


# Enough for a waveform as wide as the timeline.
MAX_WAVEFORM_BARS = 600


def probe_audio_file(path: Path, *, bars: int = 48, timeout: float = 30.0) -> dict[str, Any]:
    """Probe an audio file with ffprobe and compute normalized waveform amplitude peaks."""
    if audio_processing_blocked():
        raise AudioServiceError(AUDIO_PROCESSING_UNAVAILABLE)
    ffprobe = _tool("ffprobe")
    env = renderer_environment()
    try:
        probe = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                *_SAFE_INPUT_PROTOCOLS,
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

    peaks = _compute_waveform_peaks(path, bars=max(8, min(MAX_WAVEFORM_BARS, bars)), timeout=timeout, duration=duration)
    return {
        "duration": round(duration, 3),
        "sampleRate": sample_rate,
        "channels": channels,
        "codec": codec,
        "peaks": peaks,
    }


def _compute_waveform_peaks(path: Path, *, bars: int, timeout: float, duration: float | None = None) -> list[float]:
    """Stream decoded mono PCM in bounded chunks and keep one running peak per bar (constant memory)."""
    env = renderer_environment()
    ffmpeg = shutil.which("ffmpeg", path=env.get("PATH"))
    if not ffmpeg:
        return [0.25] * bars
    decoded_seconds = _MAX_WAVEFORM_SECONDS if duration is None or not math.isfinite(duration) else duration
    expected_samples = max(bars, math.ceil(min(decoded_seconds, _MAX_WAVEFORM_SECONDS) * _WAVEFORM_SAMPLE_RATE))
    bucket_size = max(1, math.ceil(expected_samples / bars))
    command = [
        ffmpeg,
        "-v",
        "error",
        *_SAFE_INPUT_PROTOCOLS,
        "-i",
        str(path),
        "-t",
        str(_MAX_WAVEFORM_SECONDS),
        "-ac",
        "1",
        "-ar",
        str(_WAVEFORM_SAMPLE_RATE),
        "-f",
        "s16le",
        "pipe:1",
    ]
    try:
        process = subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env
        )
    except OSError:
        return [0.25] * bars

    peaks = [0] * bars
    seen = 0
    received = 0
    leftover = b""
    timed_out = threading.Event()

    def _kill_on_timeout() -> None:
        timed_out.set()
        process.kill()

    timer = threading.Timer(timeout, _kill_on_timeout)
    timer.daemon = True
    timer.start()
    try:
        stream = process.stdout
        while stream is not None and received < _MAX_WAVEFORM_PCM_BYTES:
            chunk = stream.read(min(_WAVEFORM_READ_CHUNK, _MAX_WAVEFORM_PCM_BYTES - received))
            if not chunk:
                break
            received += len(chunk)
            data = leftover + chunk
            usable = len(data) - (len(data) % 2)
            leftover = data[usable:]
            if not usable:
                continue
            samples = array.array("h")
            samples.frombytes(data[:usable])
            if sys.byteorder != "little":
                samples.byteswap()
            offset = 0
            total = len(samples)
            while offset < total:
                index = min(bars - 1, (seen + offset) // bucket_size)
                end = total if index == bars - 1 else min(total, (index + 1) * bucket_size - seen)
                window = samples[offset:end]
                peaks[index] = max(peaks[index], max(window), -min(window))
                offset = end
            seen += total
    except (OSError, ValueError):
        return [0.25] * bars
    finally:
        timer.cancel()
        if process.poll() is None:
            process.kill()
        if process.stdout is not None:
            process.stdout.close()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass

    if seen == 0:
        return [0.25] * bars if timed_out.is_set() or (process.returncode or 0) != 0 else [0.05] * bars
    peak_max = max(peaks) or 1
    return [round(max(0.04, value / peak_max), 3) for value in peaks]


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
    """Report only the audio processing features available in this workspace."""
    if audio_processing_blocked():
        return {
            "disabledReason": AUDIO_PROCESSING_UNAVAILABLE,
            "ffmpegAvailable": False,
            "defaultProvider": None,
            "providers": {
                "openai": {"available": False, "voices": [], "model": _OPENAI_TTS_MODEL},
                "local": {"available": False, "engine": None, "voices": []},
            },
        }
    ai_cfg = get_settings().ai
    openai_available = bool(ai_cfg.openai_api_key)
    local_voices = list(_windows_sapi_voices()) if sys.platform == "win32" else ([] if _linux_tts_binary() is None else ["default"])
    local_available = bool(local_voices)
    ffmpeg_available = shutil.which("ffmpeg", path=renderer_environment().get("PATH")) is not None
    # Local voices first: they cost nothing, send no text off the machine, and work without an AI budget.
    default_provider: str | None = (
        "local" if local_available else ("openai" if openai_available else None)
    )
    return {
        "ffmpegAvailable": ffmpeg_available,
        "defaultProvider": default_provider,
        "providers": {
            "openai": {
                "available": openai_available,
                "voices": list(_OPENAI_TTS_VOICES),
                "model": _OPENAI_TTS_MODEL,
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
    if audio_processing_blocked():
        raise AudioServiceError(AUDIO_PROCESSING_UNAVAILABLE)
    cleaned = text.strip()
    if not cleaned:
        raise AudioServiceError("Voiceover script text cannot be empty.")
    resolved = provider
    if provider == "auto":
        # Matches list_tts_capabilities()["defaultProvider"], so the editor's default choice and the server agree.
        resolved = list_tts_capabilities()["defaultProvider"]
        if resolved is None:
            raise AudioServiceError("No TTS voiceover engine is available. Upload an audio file or configure OPENAI_API_KEY.")

    if resolved == "openai":
        return _synthesize_openai(cleaned, voice=voice, speed=speed, dest_dir=dest_dir)
    if resolved == "local":
        return _synthesize_local(cleaned, voice=voice, speed=speed, dest_dir=dest_dir)
    raise AudioServiceError(f"Unsupported TTS provider '{provider}'.")


def speech_reservation_tokens(text: str, speed: float = 1.0) -> tuple[int, int]:
    """Upper-bound (input, output) token counts reserved against the account's AI budget for one speech call."""
    input_tokens = max(1, math.ceil(len(text.encode("utf-8")) / _TTS_INPUT_BYTES_PER_TOKEN))
    spoken_seconds = max(1.0, len(text) / _TTS_CHARACTERS_PER_SECOND) / max(0.5, min(2.0, speed))
    output_tokens = max(1, math.ceil(spoken_seconds * _TTS_AUDIO_TOKENS_PER_SECOND))
    return input_tokens, output_tokens


def _synthesize_openai(text: str, *, voice: str | None, speed: float, dest_dir: Path) -> tuple[Path, str, str]:
    ai_cfg = get_settings().ai
    if not ai_cfg.openai_api_key:
        raise AudioServiceError("OPENAI_API_KEY is not configured for OpenAI TTS.")
    selected_voice = voice if voice in _OPENAI_TTS_VOICES else "alloy"
    bounded_speed = round(max(0.5, min(2.0, speed)), 2)
    url = f"{ai_cfg.openai_base_url.rstrip('/')}/audio/speech"
    payload = json.dumps(
        {
            "model": _OPENAI_TTS_MODEL,
            "input": text,
            "voice": selected_voice,
            "speed": bounded_speed,
            "response_format": "mp3",
        }
    ).encode("utf-8")
    # Hosted accounts reserve the call and its maximum cost first: the daily call count, per-account and shared USD
    # caps, and the billing-model check all apply (QuotaExceededError 429 / ServiceUnavailableError 503 propagate).
    # Local single-user workspaces have no account, so the reservation is None and nothing is charged.
    reservation = reserve_ai_call(_OPENAI_TTS_MODEL, *speech_reservation_tokens(text, bounded_speed))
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
        if not response.body:
            raise AudioServiceError("OpenAI TTS returned an empty audio response.")
    except (HTTPStatusError, HTTPTransportError) as error:
        release_ai_call(reservation, _OPENAI_TTS_MODEL)
        raise AudioServiceError(f"OpenAI TTS request failed: {error}") from error
    except BaseException:
        release_ai_call(reservation, _OPENAI_TTS_MODEL)
        raise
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


def _remaining_audio(clip: AudioClip, source_seconds: float) -> float:
    return max(0.0, source_seconds - clip.trim_start)


def build_subtitles(
    clips: list[AudioClip], fmt: Literal["srt", "vtt"], *, source_seconds: dict[str, float] | None = None,
) -> str:
    """Build synchronized SRT or WebVTT subtitles from non-muted audio clips with captionText."""
    cues = [
        clip
        for clip in clips
        if not clip.muted and clip.caption_text and clip.caption_text.strip()
    ]
    cues.sort(key=lambda item: (item.start, item.id))
    vtt = fmt == "vtt"
    lines: list[str] = ["WEBVTT", ""] if vtt else []
    index = 0
    for clip in cues:
        start = max(0.0, clip.start)
        if clip.duration is None and source_seconds is not None and clip.asset_id in source_seconds:
            duration = _remaining_audio(clip, source_seconds[clip.asset_id])
            if duration == 0:
                continue  # trim starts at or beyond EOF: there is nothing to caption
        else:
            duration = max(0.2, clip.duration if clip.duration is not None else 3.0)
        end = start + duration
        index += 1
        cleaned = re.sub(r"\s+", " ", (clip.caption_text or "").strip())
        wrapped = "\n".join(textwrap.wrap(cleaned, width=64) or [cleaned])
        if not vtt:
            lines.append(str(index))
        lines.append(f"{_format_timestamp(start, vtt=vtt)} --> {_format_timestamp(end, vtt=vtt)}")
        lines.append(wrapped)
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


@dataclass(frozen=True)
class MuxResult:
    """Outcome of muxing timed audio onto a rendered video."""

    duration: float
    video_duration: float
    audio_end: float
    held_seconds: float
    source_seconds: dict[str, float] = field(default_factory=dict)
    encoder: str | None = None  # What encoded the video again, or None when its stream was copied.

    @property
    def extended(self) -> bool:
        return self.held_seconds > 0


_ENCODERS = {  # Equal in quality to the eye; NVENC gives a larger file in a fraction of the time.
    "libx264": ["-preset", "veryfast", "-crf", "18"],
    "h264_nvenc": ["-preset", "p5", "-rc", "vbr", "-cq", "19", "-b:v", "0"],
}


def mux_audio_tracks(
    video_path: Path,
    clips: list[tuple[AudioClip, Path]],
    output_path: Path,
    *,
    timeout: float = 120.0,
    encoder: str = "libx264",
) -> MuxResult:
    """Mux timed audio clips onto ``video_path`` with FFmpeg (AAC 192k stereo).

    Duration policy: narration is never cut off. When the last active clip ends more than 50 ms after the rendered
    animation, the final video frame is held (``tpad=stop_mode=clone``) until the audio ends; only then is the video
    re-encoded (``encoder``, yuv420p; libx264 takes over when the graphics card refuses the video). Otherwise the video stream is copied unchanged and the audio is padded or trimmed
    to the video's duration.
    """
    active = [(clip, path) for clip, path in clips if not clip.muted]
    if not active:
        shutil.copy2(video_path, output_path)
        return MuxResult(duration=0.0, video_duration=0.0, audio_end=0.0, held_seconds=0.0)
    if audio_processing_blocked():
        raise AudioServiceError(AUDIO_RENDER_UNAVAILABLE)
    ffmpeg = _tool("ffmpeg")
    env = renderer_environment()
    probe_timeout = min(30.0, timeout)
    video_duration = _probe_video_duration(video_path, timeout=probe_timeout)
    # Materialized clips with the same project asset ID refer to the same source.
    # Share that probe across trims and both subtitle formats for this mux only.
    source_seconds: dict[str, float] = {}
    lengths = []
    for clip, path in active:
        if clip.duration is not None:
            lengths.append(clip.duration)
        else:
            if clip.asset_id not in source_seconds:
                source_seconds[clip.asset_id] = _probe_duration(path, probe_timeout, label="audio")
            lengths.append(_remaining_audio(clip, source_seconds[clip.asset_id]))
    audio_end = max(max(0.0, clip.start) + length for (clip, _), length in zip(active, lengths, strict=True))
    held_seconds = round(audio_end - video_duration, 3) if audio_end > video_duration + _AUDIO_HOLD_TOLERANCE_SECONDS else 0.0
    target_duration = video_duration + held_seconds

    command: list[str] = [ffmpeg, "-y", "-v", "error", "-i", str(video_path)]
    filter_parts: list[str] = []
    mix_labels: list[str] = []

    for index, ((clip, audio_path), length) in enumerate(zip(active, lengths, strict=True)):
        input_idx = index + 1
        command.extend([*_SAFE_INPUT_PROTOCOLS, "-i", str(audio_path)])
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
        if clip.fade_out > 0 and length > clip.fade_out:
            fade_out_start = max(0.0, length - clip.fade_out)
            chain.append(f"afade=t=out:st={fade_out_start:.3f}:d={clip.fade_out:.3f}")
        delay_ms = round(max(0.0, clip.start) * 1000)
        if delay_ms > 0:
            chain.append(f"adelay={delay_ms}:all=1")
        label = f"a{index}"
        filter_parts.append(f"[{input_idx}:a]{','.join(chain)}[{label}]")
        mix_labels.append(f"[{label}]")

    tail = f"alimiter=limit=0.95,apad,atrim=0:{target_duration:.3f},asetpts=PTS-STARTPTS[aout]"
    if len(mix_labels) == 1:
        filter_parts.append(f"{mix_labels[0]}{tail}")
    else:
        joined = "".join(mix_labels)
        filter_parts.append(
            f"{joined}amix=inputs={len(mix_labels)}:duration=longest:dropout_transition=0:normalize=0,{tail}"
        )

    if held_seconds > 0:
        filter_parts.append(f"[0:v]tpad=stop_mode=clone:stop_duration={held_seconds:.3f}[vout]")
        used = encoder
    else:
        used = None

    command.extend(["-filter_complex", ";".join(filter_parts)])
    deadline = time.monotonic() + timeout
    while True:
        video_args = (["-map", "0:v:0", "-c:v", "copy"] if used is None else
                      ["-map", "[vout]", "-c:v", used, "-pix_fmt", "yuv420p", *_ENCODERS[used]])
        try:
            result = subprocess.run(
                [*command, *video_args, "-map", "[aout]", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
                 str(output_path)],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=max(1.0, deadline - time.monotonic()), env=env, check=False)
        except subprocess.TimeoutExpired as error:
            output_path.unlink(missing_ok=True)
            raise AudioServiceError("FFmpeg audio muxing timed out.") from error
        if result.returncode == 0 and output_path.is_file() and output_path.stat().st_size >= 1024:
            break
        output_path.unlink(missing_ok=True)
        if used in {None, "libx264"}:
            detail = (result.stderr or "").strip()[-600:]
            raise AudioServiceError(f"FFmpeg audio muxing failed (exit {result.returncode}). {detail}".strip())
        used = "libx264"
    return MuxResult(
        duration=round(target_duration, 3),
        video_duration=round(video_duration, 3),
        audio_end=round(audio_end, 3),
        held_seconds=held_seconds,
        source_seconds=source_seconds,
        encoder=used,
    )
