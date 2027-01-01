"""起音检测、节拍速度与偏移分析。"""

from __future__ import annotations

import numpy as np
from .decoder import DEFAULT_SR
from .waveform import mono_view


# --------------------------------------------------------------- 起音 / BPM
def onset_envelope(samples: np.ndarray, sr: int = DEFAULT_SR, hop: int = 512, n_fft: int = 1024,
                   *, positive_only: bool = False) -> np.ndarray:
    """谱通量起音包络（每 hop 一个值）。"""
    mono = mono_view(samples).astype(np.float32, copy=False)
    if mono.size < n_fft:
        return np.zeros(1, dtype=np.float32)
    win = np.hanning(n_fft).astype(np.float32)
    n_frames = 1 + (mono.size - n_fft) // hop
    idx = np.arange(n_frames) * hop
    flux = np.zeros(n_frames, dtype=np.float32)
    prev = None
    chunk = 4096
    offset = np.arange(n_fft)[None, :]
    for s in range(0, n_frames, chunk):
        e = min(n_frames, s + chunk)
        frames = mono[idx[s:e, None] + offset] * win
        spec = np.abs(np.fft.rfft(frames, axis=1)).astype(np.float32)
        if prev is None:
            # 第一帧没有前一帧可比，通量记 0
            d = np.diff(spec, axis=0)
            if d.size:
                if positive_only:
                    np.maximum(d, 0, out=d)
                flux[s + 1: e] = d.sum(axis=1)
        else:
            spec = np.vstack([prev[None, :], spec])
            d = np.diff(spec, axis=0)
            np.maximum(d, 0, out=d)
            flux[s:e] = d.sum(axis=1)
        prev = spec[-1]
    if flux.size:
        flux -= flux.min()
        m = flux.max()
        if m > 0:
            flux /= m
    return flux


def envelope_times(flux: np.ndarray, sr: int, hop: int) -> np.ndarray:
    return np.arange(flux.size, dtype=np.float64) * hop * 1000.0 / sr


def estimate_bpm(samples: np.ndarray, sr: int = DEFAULT_SR, hop: int = 512) -> tuple[float, float]:
    """返回 (bpm, 置信度 0..1)。自相关 + 梳状加权。"""
    flux = onset_envelope(samples, sr, hop)
    if flux.size < 16:
        return 0.0, 0.0
    x = flux - flux.mean()
    ac = np.correlate(x, x, mode="full")[x.size - 1:]
    if ac[0] <= 0:
        return 0.0, 0.0
    ac = ac / ac[0]
    fps = sr / hop
    best_bpm, best_score = 0.0, -1.0
    for bpm in np.arange(60.0, 200.01, 0.1):
        lag = 60.0 / bpm * fps
        if lag >= ac.size - 1:
            continue
        i = int(round(lag))
        frac = lag - i
        v = ac[i] * (1 - frac) + ac[min(i + 1, ac.size - 1)] * frac
        # 梳状：把 2、3、4 倍周期的自相关也加权进来，抑制倍速歧义
        comb = v
        for mult in (2, 3, 4):
            j = int(round(lag * mult))
            if j < ac.size:
                comb += ac[j] / mult
        if comb > best_score:
            best_score, best_bpm = comb, bpm
    conf = max(0.0, min(1.0, best_score / 1.6))
    return float(best_bpm), float(conf)


def estimate_offset(samples: np.ndarray, bpm: float, sr: int = DEFAULT_SR, hop: int = 512) -> float:
    """给定期望 BPM，找一个让网格最贴合起音的相位偏移（毫秒）。"""
    flux = onset_envelope(samples, sr, hop)
    if flux.size < 16 or bpm <= 0:
        return 0.0
    t = envelope_times(flux, sr, hop)
    period = 60000.0 / bpm
    best_off, best = 0.0, -1.0
    for off in np.arange(0.0, period, max(1.0, period / 200.0)):
        phase = np.mod(t - off, period)
        w = np.exp(-np.square(phase / (period * 0.10)))
        score = float((flux * w).sum())
        if score > best:
            best, best_off = score, off
    return float(best_off)


def detect_onsets(
    samples: np.ndarray,
    sr: int = DEFAULT_SR,
    hop: int = 256,
    sensitivity: float = 1.0,
    min_gap_ms: float = 60.0,
) -> list[float]:
    """音头落点（毫秒）。使用正谱通量，按相邻分析窗的位置补偿检测提前量。"""
    flux = onset_envelope(samples, sr, hop, positive_only=True)
    if flux.size < 8:
        return []
    times = envelope_times(flux, sr, hop)
    # 自适应阈值：局部均值 + k*标准差
    win = min(flux.size, max(4, int(0.15 * sr / hop)))
    kernel = np.ones(win, dtype=np.float32) / win
    local_mean = np.convolve(flux, kernel, mode="same")
    local_sq = np.convolve(flux * flux, kernel, mode="same")
    local_std = np.sqrt(np.maximum(local_sq - local_mean * local_mean, 0.0))
    k = max(0.6, 2.2 - 1.4 * float(sensitivity))
    thresh = local_mean + k * local_std + 0.02

    peak = np.flatnonzero((flux[1:-1] > thresh[1:-1]) & (flux[1:-1] > flux[:-2])
                          & (flux[1:-1] >= flux[2:])) + 1
    accepted = []
    for i in peak:
        if accepted and times[i] - times[accepted[-1]] < min_gap_ms:
            if flux[i] > flux[accepted[-1]]:
                accepted[-1] = i
        else:
            accepted.append(i)
    correction = (512 + hop / 2) * 1000 / sr
    return [float(times[i] + correction) for i in accepted]


def clip_onsets(samples, sr, *, is_cancelled):
    """Bound memory and cancellation latency even for long sources. Keep padding out of results."""
    # Align overlapping windows to the same FFT hop so seam attacks are not lost.
    step, pad = round(10 * sr / 256) * 256, round(sr / 1024) * 256
    found = []
    for start in range(0, len(samples), step):
        if is_cancelled():
            return []
        lo = max(0, start - pad)
        block = samples[lo:start + step + pad]
        # The first transient needs a preceding silent frame. Only pad actual
        # clip boundaries, not overlapping analysis blocks inside the clip.
        left = 1024 if lo == 0 else 0
        right = 1024 if lo + len(block) == len(samples) else 0
        if left or right:
            block = np.pad(block, [(left, right)] + [(0, 0)] * (block.ndim - 1))
        for local in detect_onsets(block, sr):
            frame = round(local * sr / 1000) + lo - left
            if not start <= frame < min(start + step, len(samples)):
                continue
            t = frame * 1000 / sr
            if not found or t - found[-1] >= 60:
                found.append(t)
    return found
