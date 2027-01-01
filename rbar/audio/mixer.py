"""混音、按块重采样与节拍器；只处理数组，不访问 Qt 对象。"""

from __future__ import annotations

from bisect import bisect_left
from functools import lru_cache

import numpy as np
from .waveform import peaks


def mix_clips(inputs, size, cache, buckets, *, is_cancelled):
    """Inputs are immutable source slices, never live project/Qt objects."""
    if not inputs:
        return None, None, {}
    _, offset, seg = inputs[0]
    reuse = len(inputs) == 1 and offset == 0 and len(seg) == size
    mix = seg if reuse else np.zeros((size, 2), dtype=np.float32)
    used = {}
    for key, pos, samples in inputs:
        if is_cancelled():
            raise RuntimeError("已取消")
        if not reuse:
            start, end = max(0, pos), min(size, pos + len(samples))
            if end > start:
                mix[start:end] += samples[start - pos:end - pos]
        if key not in used:
            used[key] = cache[key] if key in cache else peaks(samples, 3000)
    if not reuse:
        np.clip(mix, -1.0, 1.0, out=mix)
    return mix, peaks(mix, buckets), used


def resample_pcm(src, rate, is_cancelled=None, block=131072):
    """Bound interpolation temporaries to one block, preserving global sample positions."""
    normal = abs(rate - 1.0) < 1e-6
    size = len(src) if normal else int(len(src) / rate)
    pcm = np.empty((size, 2), dtype=np.int16)
    for start in range(0, size, block):
        if is_cancelled and is_cancelled():
            raise RuntimeError("已取消")
        end = min(size, start + block)
        if normal:
            out = src[start:end]
        else:
            idx = np.arange(start, end, dtype=np.float64) * rate
            i0 = idx.astype(np.int64)
            i1 = np.minimum(i0 + 1, len(src) - 1)
            frac = (idx - i0)[:, None]
            out = (src[i0] * (1 - frac) + src[i1] * frac).astype(np.float32)
        pcm[start:end] = np.clip(out * 32767.0, -32768, 32767)
    return pcm


@lru_cache(maxsize=8)
def _clicks(sr):
    # Synthesize at the output sample rate. Changing playback speed only moves the attacks.
    t = np.arange(round(sr * .038), dtype=np.float32) / sr
    envelope = np.exp(-t * 120.) * (1. - np.exp(-t * 4000.))
    return tuple((np.sin(2 * np.pi * hz * t) * envelope * gain * 32767).astype(np.int32)
                 for hz, gain in ((1760, .80), (1190, .63)))


def mix_metronome(pcm, sr, rate, beats, *, first_frame=0) -> None:
    """Mix only the intersection with this output buffer, including tails after a seek."""
    if not beats or not len(pcm):
        return
    hi, lo = _clicks(sr)
    frames_per_ms = sr / (1000 * max(.01, rate))
    first = bisect_left(beats, (first_frame - len(hi)) / frames_per_ms)
    for i in range(first, len(beats)):
        pos = round(beats[i] * frames_per_ms) - first_frame
        if pos >= len(pcm):
            break
        start, end = max(0, pos), min(len(pcm), pos + len(hi))
        if end <= start:
            continue
        click = hi if i % 4 == 0 else lo
        mixed = pcm[start:end].astype(np.int32) + click[start - pos:end - pos, None]
        pcm[start:end] = np.clip(mixed, -32768, 32767)
