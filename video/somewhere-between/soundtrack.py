"""Build the original stereo score and its frame-synced foley."""

from pathlib import Path
import wave

import numpy as np

RATE = 48000
DURATION = 28
TAU = 2 * np.pi
RNG = np.random.default_rng(714)


def time(seconds):
    return np.arange(round(seconds * RATE)) / RATE


def place(mix, signal, at, pan=0):
    start = round(at * RATE)
    length = min(len(signal), len(mix) - start)
    balance = np.sqrt([(1 - pan) * 0.5, (1 + pan) * 0.5])
    mix[start:start + length] += signal[:length, None] * balance


def hz(note):
    return 440 * 2 ** ((note - 69) / 12)


def pad(note, seconds, detune):
    t = time(seconds)
    angle = TAU * hz(note) * t
    swell = np.sin(np.pi * t / seconds) ** 1.42
    drift = 1 + detune * 0.0018
    tone = (
        np.sin(angle * drift + 0.11 * np.sin(TAU * 0.24 * t))
        + 0.24 * np.sin(angle * 2.003)
        + 0.065 * np.sin(angle * 3.997)
    )
    return 0.058 * swell * tone


def felt(note):
    t = time(4.0)
    a = TAU * hz(note) * t
    strike = (1 - np.exp(-t * 48)) * np.exp(-t * 1.23)
    partials = (
        np.sin(a)
        + 0.21 * np.sin(a * 2.007) * np.exp(-t * 1.6)
        + 0.08 * np.sin(a * 3.018) * np.exp(-t * 2.7)
    )
    return strike * partials


def smooth_noise(seconds, rate):
    t = time(seconds)
    steps = np.arange(0, seconds + 2 / rate, 1 / rate)
    return np.interp(t, steps, RNG.normal(0, 1, len(steps)))


def key():
    t = time(0.092)
    hit = (1 - np.exp(-t * 1400)) * np.exp(-t * 82)
    return 0.033 * hit * (
        0.36 * smooth_noise(0.092, 6800)
        + 0.45 * np.sin(TAU * 181 * t)
        + 0.14 * np.sin(TAU * 509 * t)
    )


def pencil():
    t = time(1.27)
    taper = np.sin(np.pi * t / 1.27) ** 1.2
    pressure = 0.73 + 0.16 * np.sin(TAU * 11 * t) + 0.11 * np.sin(TAU * 27 * t)
    noise = 0.58 * smooth_noise(1.27, 750) + 0.28 * smooth_noise(1.27, 4200)
    return 0.022 * taper * pressure * noise


def interface(note):
    t = time(0.38)
    a = TAU * hz(note) * t
    env = (1 - np.exp(-t * 200)) * np.exp(-t * 16)
    return 0.026 * env * (np.sin(a) + 0.16 * np.sin(2 * a))


def build():
    mix = np.zeros((round(DURATION * RATE), 2), dtype=np.float64)
    chords = [
        (0.0, 9.3, (45, 52, 59, 60, 64)),
        (5.6, 9.3, (41, 53, 57, 60, 64)),
        (11.2, 9.3, (48, 55, 59, 62, 64)),
        (16.8, 9.3, (43, 50, 57, 60, 62)),
        (22.2, 8.0, (45, 52, 57, 59, 64)),
    ]
    for at, span, chord in chords:
        for i, note in enumerate(chord):
            place(mix, pad(note, span, -1), at + i * 0.052, -0.74)
            place(mix, pad(note, span, 1), at + 0.08 + i * 0.052, 0.74)

    notes = [
        (0.32, 64, 0.045), (2.12, 71, 0.052),
        (4.16, 67, 0.048), (6.12, 64, 0.054), (7.31, 69, 0.035),
        (9.68, 60, 0.043), (11.04, 67, 0.040),
        (13.18, 71, 0.050), (14.22, 74, 0.037), (15.68, 64, 0.040),
        (18.68, 62, 0.048), (20.54, 69, 0.037),
        (22.93, 64, 0.047), (25.38, 71, 0.043), (25.85, 69, 0.040),
    ]
    for i, (at, note, gain) in enumerate(notes):
        sound = felt(note) * gain
        pan = [-0.28, 0.2, 0.1, -0.16][i % 4]
        place(mix, sound, at, pan)
        place(mix, sound * 0.19, at + 0.18, -pan)
        place(mix, sound * 0.08, at + 0.37, pan * 1.4)

    place(mix, pencil(), 3.61, -0.20)
    for at in [8.57, 8.68, 8.88, 9.00, 9.19, 9.31, 9.50, 9.63, 9.74, 18.47, 19.90]:
        place(mix, key(), at, RNG.uniform(-0.23, 0.23))
    place(mix, interface(55), 18.84, 0.08)
    place(mix, interface(76) * 0.62, 20.27, -0.1)

    t = time(DURATION)
    fades = np.clip(t / 0.58, 0, 1) * np.clip((DURATION - t) / 1.3, 0, 1)
    mix *= fades[:, None]
    samples = np.round(np.clip(mix, -1, 1) * 32767).astype('<i2')
    out = Path(__file__).with_name('assets') / 'paper-and-air.wav'
    out.parent.mkdir(exist_ok=True)
    with wave.open(str(out), 'wb') as stream:
        stream.setparams((2, 2, RATE, 0, 'NONE', 'not compressed'))
        stream.writeframes(samples.tobytes())


if __name__ == '__main__':
    build()
