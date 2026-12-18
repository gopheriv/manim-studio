"""Verified native still frames. Unknown inputs and required sandboxes retain the FFmpeg process boundary."""
from __future__ import annotations

import hashlib
import math
import os
import stat
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from enum import Enum
from fractions import Fraction
from io import BytesIO
from pathlib import Path

from ..render_identity import VideoVerification

# PyAV's native libraries can be unavailable on a platform where the FFmpeg executable still works.
try:
    import av
except (ImportError, OSError):
    av = None  # type: ignore[assignment]

_MAX_INPUT_BYTES = 8 << 20
_MAX_PIXELS = 1920 * 1080
_MAX_DECODES = 300
_MICROSECONDS = 1_000_000


def _ticks(micros: int, base: Fraction) -> int:
    # AV_ROUND_NEAR_INF for nonnegative -ss timestamps, the same units FFmpeg uses when trimming.
    numerator = micros * base.denominator
    denominator = _MICROSECONDS * base.numerator
    return (2 * numerator + denominator) // (2 * denominator)


@dataclass(frozen=True, slots=True)
class _Frame:
    png: bytes
    request_us: int
    time_base: Fraction | None = None
    previous: int | None = None
    pts: int = 0
    tail: bool = False

    def covers(self, request_us: int) -> bool:
        if request_us == self.request_us:
            return True
        if self.time_base is None:
            return False
        target = _ticks(request_us, self.time_base)
        # Only alias subframe requests when decoded neighbouring PTS prove the returned frame is identical.
        return (self.tail and target >= self.pts) or target == self.pts or (
            self.previous is not None and self.previous < target < self.pts
        )


def _preview_safe_side_data(entries: Iterable[object]) -> bool:
    # PyAV 17 iterates records, whereas PyAV 19 iterates their Type keys.
    # Do not use .values(): it raises KeyError on PyAV 17's container.
    for entry in entries:
        kind = entry if isinstance(entry, Enum) else getattr(entry, "type", None)
        if not isinstance(kind, Enum) or kind.name != "SEI_UNREGISTERED":
            return False
    return True


def _decode(video: Path, verified: VideoVerification, request_us: int, timeout: float) -> _Frame | None:
    """Local, server-rendered, verified H.264 only; None requests the established FFmpeg behavior."""
    if (av is None or verified.codec != "h264" or not (0 < verified.size_bytes <= _MAX_INPUT_BYTES)
            or not (0 < verified.width * verified.height <= _MAX_PIXELS)):
        return None
    deadline = time.monotonic() + timeout
    # Bind the exact bytes passed to the native library to the validated artifact, not a mutable filename.
    # Requests with a hot frame do not read this snapshot; their caller has already verified the disk artifact.
    changed = "Verified preview bytes changed during extraction; retry the preview."
    prior = video.lstat()
    if (not stat.S_ISREG(prior.st_mode) or getattr(prior, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or prior.st_size != verified.size_bytes):
        raise RuntimeError(changed)
    with video.open("rb") as handle:
        opened = os.fstat(handle.fileno())
        if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(prior, opened):
            raise RuntimeError(changed)
        data = handle.read(verified.size_bytes + 1)
    if len(data) != verified.size_bytes or hashlib.sha256(data).hexdigest() != verified.sha256:
        raise RuntimeError(changed)
    try:
        # Never interpret user paths as URLs or follow QuickTime external data references.
        with av.open(BytesIO(data), format="mov", timeout=timeout, options={
            "protocol_whitelist": "file", "enable_drefs": "0", "use_absolute_path": "0",
        }) as container:
            if len(container.streams.video) != 1 or container.start_time not in (0, None):
                return None  # Preserve FFmpeg stream selection and edit-list/start-time semantics.
            stream = container.streams.video[0]
            context = stream.codec_context
            base = stream.time_base
            if (not base or not stream.duration or stream.start_time != 0 or context.name != "h264"
                    or (context.width, context.height) != (verified.width, verified.height)
                    or stream.sample_aspect_ratio not in (None, 1) or "rotate" in stream.metadata):
                return None
            # Indexed native clips are constant-rate. Unknown timing, edit lists and variable rates use
            # the CLI, whose output cadence can differ from a simple first-PTS-at-or-after selection.
            rate = Fraction(verified.frame_rate)
            if (stream.average_rate != rate or stream.base_rate != rate or stream.frames <= 0
                    or stream.duration * base * rate != stream.frames):
                return None
            target = _ticks(request_us, base)
            context.thread_count = 1
            container.seek(min(target, stream.duration - 1), stream=stream, backward=True)
            selected = previous = None
            tail = False
            for index, frame in enumerate(container.decode(stream)):
                if time.monotonic() >= deadline:
                    raise TimeoutError("Preview frame extraction exceeded its time limit.")
                if (index >= _MAX_DECODES or frame.pts is None or frame.time_base != base
                        or (selected is not None and frame.pts <= selected.pts)):
                    return None
                previous = selected.pts if selected is not None else None
                selected = frame
                if frame.pts >= target:
                    break
            else:
                tail = True  # A seek beyond the last frame returns the final displayed frame, not a blank PNG.
            if selected is None:
                return None
            # Anamorphic, rotated, mirrored, non-SDR and non-native formats stay on the CLI's exact filter path.
            if ((selected.width, selected.height) != (verified.width, verified.height)
                    or selected.format.name != "yuv420p" or selected.colorspace != 2
                    or selected.color_range not in (0, 1) or selected.color_primaries != 2 or selected.color_trc != 2
                    or selected.interlaced_frame or selected.rotation
                    or not _preview_safe_side_data(selected.side_data)):
                return None
            image = BytesIO()
            selected.to_image().save(image, format="PNG", compress_level=3)
            return _Frame(image.getvalue(), request_us, base, previous, selected.pts, tail)
    except TimeoutError:
        raise
    except (av.FFmpegError, ValueError, OSError, OverflowError, ImportError):
        return None


class VerifiedPreviewFrames:
    """Per-manager LRU; called under the preview lock, *after* disk-manifest/content verification on every request."""

    def __init__(self, max_entries: int = 32, max_bytes: int = 16 * 1024 * 1024) -> None:
        self._entries: OrderedDict[tuple[Path, str, bool, int], _Frame] = OrderedDict()
        self._lock = threading.Lock()
        self._size = 0
        self._max_entries = max_entries
        self._max_bytes = max_bytes

    def extract(
        self, entry: Path, video: Path, verified: VideoVerification, seconds: float, *,
        isolated: bool, frame_rate: int, timeout: float, fallback: Callable[..., bytes],
    ) -> bytes:
        if not math.isfinite(seconds) or not verified.decoded:
            return fallback(video, seconds, frame_rate=frame_rate)
        try:
            rate = Fraction(verified.frame_rate)
        except (ValueError, ZeroDivisionError):
            return fallback(video, seconds, frame_rate=frame_rate)
        if rate <= 0:
            return fallback(video, seconds, frame_rate=frame_rate)
        request_us = int(Fraction(f"{max(0.0, seconds):.6f}") * _MICROSECONDS)
        ordinal = math.ceil(Fraction(request_us, _MICROSECONDS) * rate)
        # Entry includes the account directory and render identity. A republish with different bytes cannot hit.
        key = (entry, verified.sha256, isolated, ordinal)
        with self._lock:
            cached = self._entries.get(key)
            if cached is not None and cached.covers(request_us):
                self._entries.move_to_end(key)
                return cached.png
        # In hosted / required-sandbox mode, never feed even a verified file to a native codec in the API process.
        frame = None if isolated else _decode(video, verified, request_us, timeout)
        if frame is None:
            frame = _Frame(fallback(video, seconds, frame_rate=frame_rate), request_us)
        if len(frame.png) <= self._max_bytes and self._max_entries > 0:
            with self._lock:
                # A concurrent decode can replace or evict this key while the lock is released.
                prior = self._entries.pop(key, None)
                if prior is not None:
                    self._size -= len(prior.png)
                self._entries[key] = frame
                self._size += len(frame.png)
                while len(self._entries) > self._max_entries or self._size > self._max_bytes:
                    self._size -= len(self._entries.popitem(last=False)[1].png)
        return frame.png
