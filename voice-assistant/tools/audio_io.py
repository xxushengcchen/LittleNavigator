"""音频读写小工具：只依赖标准库 + numpy，够测试用。"""
from __future__ import annotations

import wave
from functools import lru_cache
from pathlib import Path

import numpy as np


def microphone_mono(samples: np.ndarray) -> np.ndarray:
    """同相麦克风取平均。反相声道相加会消音，整段选用能量较高的一侧。"""
    x = np.asarray(samples, dtype=np.float32)
    if x.ndim == 1:
        return x
    if x.ndim != 2 or x.shape[1] not in (1, 2):
        raise ValueError("录音必须为单声道或双声道")
    if x.shape[1] == 1:
        return x[:, 0]
    left, right = x.T
    a, b = np.sum(left * left), np.sum(right * right)
    if min(a, b) < .01 * max(a, b) or np.sum(left * right) < -.5 * np.sqrt(a * b):
        return left if a >= b else right
    return (left + right) * .5


def read_wav(path: str | Path) -> tuple[np.ndarray, int]:
    """读 16-bit PCM wav → (float32[-1,1], sample_rate)。"""
    with wave.open(str(path), "rb") as w:
        sr = w.getframerate()
        ch = w.getnchannels()
        width = w.getsampwidth()
        raw = w.readframes(w.getnframes())
    if width != 2:
        raise ValueError(f"只支持 16-bit PCM，拿到 {width * 8}-bit：{path}")
    data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    return microphone_mono(data.reshape(-1, ch)), sr


def write_wav(path: str | Path, samples: np.ndarray, sr: int) -> None:
    """写 16-bit PCM wav。"""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    clip = np.clip(samples, -1.0, 1.0)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((clip * 32767.0).astype(np.int16).tobytes())


@lru_cache(maxsize=8)
def _lowpass(sr_in: int, sr_out: int) -> np.ndarray:
    # 48 → 16 kHz 时为 73 点对称 FIR。过渡带在目标奈奎斯特频率前开始。
    half = min(512, round(12 * sr_in / sr_out))
    taps = np.sinc(np.arange(-half, half + 1) * (.86 * sr_out / sr_in))
    taps *= np.hamming(len(taps))
    return (taps / np.sum(taps)).astype(np.float32)


def resample(samples: np.ndarray, sr_in: int, sr_out: int) -> np.ndarray:
    """麦克风常用 44.1/48 kHz。先低通再抽取，防止高频噪声折回语音频带。"""
    samples = np.asarray(samples, dtype=np.float32)
    if sr_in == sr_out or len(samples) == 0:
        return samples
    n_out = int(round(len(samples) * sr_out / sr_in))
    if sr_in > sr_out:
        taps = _lowpass(sr_in, sr_out)
        half = len(taps) // 2
        samples = np.convolve(samples, taps)[half:half + len(samples)]
        if sr_in % sr_out == 0:
            return samples[::sr_in // sr_out][:n_out].copy()
    return np.interp(np.arange(n_out) * (sr_in / sr_out),
                     np.arange(len(samples)), samples).astype(np.float32)
