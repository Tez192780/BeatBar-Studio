"""Local percussion cues and conservative tempo hints; analysis never edits a chart."""
from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass

import numpy as np

from .analysis import clip_onsets
from .waveform import mono_view


@dataclass(frozen=True)
class Attack:
    t: float
    clip_id: str
    energy: float
    bass: bool
    strong: bool


@dataclass(frozen=True)
class Drift:
    start: float
    end: float
    clip_id: str
    current: float
    suggested: float


def _percussion(samples, sr, times, is_cancelled):
    # Compare a short attack with its preceding floor. Low-frequency energy is
    # a kick-like hint, not instrument separation or a claim about musical meter.
    size = round(.05 * sr)
    window = np.hanning(size)
    cutoff = max(2, round(180 * size / sr))
    energies, bass = [], []
    for ms in times:
        if is_cancelled():
            return [], []
        pos = max(0, round(ms * sr / 1000) - round(.006 * sr))
        before = samples[max(0, pos - size):pos]
        floor = float(np.mean(before ** 2)) if len(before) else 0.
        wave = mono_view(samples[pos:pos + size])
        power = np.abs(np.fft.rfft(wave * window[:len(wave)], n=size)) ** 2
        bass.append(bool(power[1:cutoff].sum() > .38 * power[1:].sum()))
        peak = float(np.mean(wave ** 2))
        energies.append(np.sqrt(peak) * (1 + max(0., peak - floor) / (peak + floor + 1e-12)))
    return energies, bass


def _drift(times, start, end, bpm, clip_id):
    """Check regular IOIs against the local grid, accepting subdivisions and skipped beats."""
    if len(times) < 6:
        return None
    distances = np.diff(times)
    units = distances * bpm / 60000
    multiples = np.asarray([.25, .5, 1., 2., 4.])
    closest = multiples[np.abs(np.log2(units[:, None] / multiples)).argmin(axis=1)]
    estimates = 60000 * closest / distances
    median = np.median(estimates)
    good = np.abs(estimates - median) < median * .04
    if good.mean() < .72 or not .018 <= abs(median / bpm - 1.) <= .30:
        return None
    estimate = round(float(60000 * closest[good].sum() / distances[good].sum()), 2)
    if 1 <= estimate <= 1200 and abs(estimate / bpm - 1) >= .015:
        return Drift(start, end, clip_id, bpm, estimate)
    return None


def analyze(inputs, *, is_cancelled):
    attacks, drifts, sections = [], [], []
    for clip_id, samples, sr, origin, start, end, clock in inputs:
        times = clip_onsets(samples, sr, is_cancelled=is_cancelled)
        times = [t for t in times if start <= t + origin < end]
        energies, bass = _percussion(samples, sr, times, is_cancelled)
        if is_cancelled():
            return [], [], []
        times = [origin + t for t in times]
        for i, t in enumerate(times):
            local = energies[max(0, i - 8):i + 9]
            strong = bool(energies[i] >= .78 * max(local))
            attacks.append(Attack(t, clip_id, float(energies[i]), bass[i], strong))
            if i and t - times[i - 1] >= 2000:
                sections.append(t)
        # Never estimate across an existing tempo boundary or an extended rest.
        # Before the first segment the tempo map extrapolates backwards; do not
        # propose a change that would replace the user's beat-zero origin.
        first = max(start, clock.segments[0].time_ms)
        bounds = [first, *(s.time_ms for s in clock.segments if first < s.time_ms < end), end]
        for a, b in zip(bounds, bounds[1:]):
            while a < b:
                stop = min(b, a + 8000)
                block = times[bisect_left(times, a):bisect_left(times, stop)]
                if len(block) >= 6 and max(np.diff(block)) < 2000:
                    item = _drift(block, a, stop, clock.bpm_at(a), clip_id)
                    if item:
                        drifts.append(item)
                a = stop
    return sorted(attacks, key=lambda a: a.t), drifts, sections


def thin(attacks, mode, spacing_ms):
    """Strongest attack wins within a minimum spacing, without moving its actual time."""
    result = []
    for hit in attacks:
        if (mode == 'bass' and not hit.bass) or (mode == 'strong' and not hit.strong):
            continue
        if result and hit.t - result[-1].t < spacing_ms:
            if hit.energy > result[-1].energy:
                result[-1] = hit
        else:
            result.append(hit)
    return result
