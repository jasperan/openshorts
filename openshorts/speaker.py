"""Who is talking: a small audio-visual network that watches a face and listens to the sound.

The network is LR-ASD (Liao et al., IJCV 2025), MIT licensed, exported to ONNX by tools/export_asd.py.
It reads 112x112 grey face crops at 25 frames per second and 13 cepstral coefficients at 100 per second.
"""

import functools

import numpy as np
import onnxruntime as ort

from .config import MODELS_DIR

FPS = 25
AUDIO_RATE = 16_000
FACE = 112


@functools.cache
def _session() -> ort.InferenceSession:
    options = ort.SessionOptions()
    options.log_severity_level = 3
    return ort.InferenceSession(str(MODELS_DIR / "lr_asd_talkset.onnx"), options, providers=["CPUExecutionProvider"])


@functools.cache
def _mel_filters(size: int = 512, count: int = 26) -> np.ndarray:
    def mel(hz: float) -> float:
        return 2595 * np.log10(1 + hz / 700)

    points = 700 * (10 ** (np.linspace(mel(0), mel(AUDIO_RATE / 2), count + 2) / 2595) - 1)
    bins = np.floor((size + 1) * points / AUDIO_RATE).astype(int)
    bank = np.zeros((count, size // 2 + 1))
    for i in range(count):
        left, centre, right = bins[i : i + 3]
        bank[i, left:centre] = (np.arange(left, centre) - left) / (centre - left)
        bank[i, centre:right] = (right - np.arange(centre, right)) / (right - centre)
    return bank


def mfcc(samples: np.ndarray) -> np.ndarray:
    """(n,) float samples in [-1, 1] at 16 kHz -> (frames, 13), as python_speech_features computes it."""
    signal = samples.astype(np.float64) * 32768
    signal = np.append(signal[:1], signal[1:] - 0.97 * signal[:-1])
    length, step = 400, 160
    count = 1 + max(0, -(-(len(signal) - length) // step))
    signal = np.pad(signal, (0, max(0, (count - 1) * step + length - len(signal))))
    windows = np.lib.stride_tricks.sliding_window_view(signal, length)[::step][:count]
    power = np.abs(np.fft.rfft(windows, 512)) ** 2 / 512
    energy = np.maximum(power.sum(axis=1), np.finfo(float).eps)
    bands = np.log(np.maximum(power @ _mel_filters().T, np.finfo(float).eps))
    n, k = np.arange(26), np.arange(13)[:, None]
    basis = np.cos(np.pi * k * (2 * n + 1) / 52) * np.sqrt(2 / 26)
    basis[0] /= np.sqrt(2)
    cepstra = (bands @ basis.T) * (1 + 11 * np.sin(np.pi * np.arange(13) / 22))
    cepstra[:, 0] = np.log(energy)
    return cepstra.astype(np.float32)


def speaking(samples: np.ndarray, faces: np.ndarray) -> np.ndarray:
    """Score every face frame: above zero means this person is talking.

    `samples` is mono 16 kHz audio and `faces` is (frames, 112, 112) at 25 fps covering the same span. The network is
    run on windows of several lengths, as its authors do, because short ones react fast and long ones are steadier.
    """
    count = len(faces)
    audio = mfcc(samples)
    audio = np.pad(audio, ((0, max(0, count * 4 - len(audio))), (0, 0)), mode="edge")[: count * 4]
    faces = faces.astype(np.float32)
    total, runs = np.zeros(count), np.zeros(count)
    for seconds in (2, 4, 6):
        size = seconds * FPS
        for first in range(0, count, size):
            last = min(count, first + size)
            first = max(0, min(first, last - FPS))  # a sliver at the end is too short to judge on its own
            total[first:last] += _session().run(
                None, {"audio": audio[None, first * 4 : last * 4], "faces": faces[None, first:last]}
            )[0][0]
            runs[first:last] += 1
    return total / runs
