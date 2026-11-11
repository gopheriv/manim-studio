"""Render the ambient bed and individual foley cues for the Reel."""

from pathlib import Path
import sys
import wave

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "somewhere-between"))
from soundtrack import RATE, felt, interface, key, pad, pencil, place, smooth_noise, time

ASSETS = Path(__file__).with_name("assets")
DURATION = 29


def write(name, signal):
    samples = np.round(np.clip(signal, -1, 1) * 32767).astype("<i2")
    with wave.open(str(ASSETS / name), "wb") as stream:
        stream.setparams((1 if signal.ndim == 1 else 2, 2, RATE, 0, "NONE", "not compressed"))
        stream.writeframes(samples.tobytes())


def build():
    music = np.zeros((RATE * DURATION, 2))
    chords = [
        (0.0, 9.5, (45, 52, 57, 59, 64)),
        (5.6, 9.4, (41, 53, 57, 60, 64)),
        (11.7, 9.7, (48, 55, 59, 62, 67)),
        (17.5, 9.1, (43, 55, 57, 59, 62)),
        (22.9, 7.4, (45, 52, 57, 59, 64)),
    ]
    for start, span, notes in chords:
        for i, note in enumerate(notes):
            place(music, pad(note, span, -1), start + i * 0.058, -0.69)
            place(music, pad(note, span, 1), start + 0.07 + i * 0.058, 0.69)

    notes = [
        (0.23, 64), (2.5, 71), (4.2, 67), (6.7, 64), (8.2, 69),
        (10.8, 72), (13.1, 67), (14.4, 60), (17.3, 71), (18.7, 74),
        (20.12, 62), (23.9, 69), (25.15, 64), (27.45, 71), (28.02, 69),
    ]
    for i, (start, note) in enumerate(notes):
        tone = felt(note) * (0.042 if i % 3 == 0 else 0.034)
        pan = (-0.21, 0.14, 0.07)[i % 3]
        place(music, tone, start, pan)
        place(music, 0.16 * tone, start + 0.19, -pan)
        place(music, 0.08 * tone, start + 0.36, pan)

    t = time(DURATION)
    fades = np.clip(t / 0.42, 0, 1) * np.clip((DURATION - t) / 0.74, 0, 1)
    write("notebook.wav", music * fades[:, None])

    t = time(0.58)
    rustle = 0.10 * np.sin(np.pi * t / 0.58) ** 2
    rustle *= 0.72 + 0.28 * np.cos(2 * np.pi * 9 * t)
    write("page.wav", rustle * (smooth_noise(0.58, 480) + 0.3 * smooth_noise(0.58, 2600)))
    write("pencil.wav", pencil() * 3.6)
    write("key.wav", key() * 4.8)
    write("retry.wav", interface(52) * 2.5)
    write("resolve.wav", interface(76) * 2.5)


if __name__ == "__main__":
    build()
