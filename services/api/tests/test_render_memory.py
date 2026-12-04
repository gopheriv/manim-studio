"""A render's frames wait for the encoder in a bounded queue, and the sandbox's memory profile reaches the logs."""
import json
import logging
import threading
import time
from types import SimpleNamespace

from manim import tempconfig
from manim.scene import scene_file_writer

from app import native_label_capture
from app.rendering import _record_sandbox_memory


def encode_job(frame_queue_size: int, encoded: list, gate: threading.Event | None = None):
    def encode(frame=None):
        if frame is not None:
            if gate is not None:
                gate.wait(5)
            encoded.append(frame)
        return []

    container = SimpleNamespace(mux=lambda packet: None, close=lambda: None)
    return scene_file_writer._PartialMovieEncodeJob(path="unused.mp4", animation_index=0, container=container,
                                                    stream=SimpleNamespace(encode=encode),
                                                    frame_queue_size=frame_queue_size)


def test_the_serial_encoder_holds_at_most_64_mb_of_frames(monkeypatch):
    job_type = scene_file_writer._PartialMovieEncodeJob
    monkeypatch.setattr(job_type, "__init__", job_type.__init__)  # Restored after the test.
    native_label_capture.bound_frame_queue()
    encoded = []
    with tempconfig({"pixel_width": 1920, "pixel_height": 1080}):
        serial = encode_job(0, encoded)  # ManimCE passes 0, an unbounded queue, for serial encoding.
        parallel = encode_job(3, encoded)
    with tempconfig({"pixel_width": 3840, "pixel_height": 2160}):
        large = encode_job(0, encoded)
    for job in (serial, parallel, large):
        job.seal()
        job.join()
    assert (serial.queue.maxsize, parallel.queue.maxsize, large.queue.maxsize) == (8, 3, 2)


def test_a_renderer_faster_than_its_encoder_waits_instead_of_queueing_every_frame(monkeypatch):
    job_type = scene_file_writer._PartialMovieEncodeJob
    monkeypatch.setattr(job_type, "__init__", job_type.__init__)
    monkeypatch.setattr(scene_file_writer, "av", SimpleNamespace(
        VideoFrame=SimpleNamespace(from_ndarray=lambda frame, format: frame)))
    native_label_capture.bound_frame_queue()
    encoded, gate = [], threading.Event()
    with tempconfig({"pixel_width": 1920, "pixel_height": 1080}):
        job = encode_job(0, encoded, gate)
    producer = threading.Thread(target=lambda: [job.put(1, index) for index in range(240)])
    producer.start()
    time.sleep(.3)  # The encoder is stalled: the renderer may run ahead by the queue and one frame in hand.
    assert producer.is_alive() and job.queue.qsize() == 8
    gate.set()
    producer.join(5)
    job.seal()
    job.join()
    assert encoded == list(range(240))


def test_the_sandbox_memory_profile_is_logged_with_the_attempt(tmp_path, caplog):
    profile = {"limitBytes": 2147483648, "peakBytes": 900_000_000, "oomKills": 0, "sampleMs": 20,
               "phases": {"rendering": 880_000_000, "encoding": 610_000_000, "collecting": 160_000_000}}
    (tmp_path / "render-memory.json").write_text(json.dumps(profile))
    with caplog.at_level(logging.INFO, logger="uvicorn.error.manim_studio"):
        _record_sandbox_memory("job-1", 2, tmp_path)
        _record_sandbox_memory("job-2", 1, tmp_path / "missing")
        (tmp_path / "render-memory.json").write_text('{"phases": []}')
        _record_sandbox_memory("job-3", 1, tmp_path)
    events = [json.loads(record.getMessage()) for record in caplog.records]
    assert events == [{"event": "render_memory", "job_id": "job-1", "attempt": 2, "rendering_peak_bytes": 880_000_000,
                       "encoding_peak_bytes": 610_000_000, "collecting_peak_bytes": 160_000_000,
                       "limit_bytes": 2147483648, "peak_bytes": 900_000_000, "oom_kills": 0}]
