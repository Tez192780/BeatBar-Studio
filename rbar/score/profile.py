"""Read-only difficulty overview. The scorer and the saved metrics remain unchanged."""
from dataclasses import dataclass
import math

import numpy as np

from . import model
from .data import load_rbarproj

BIN_SAMPLES = 12
BIN = BIN_SAMPLES * model.DT


@dataclass(frozen=True)
class Profile:
    name: str
    duration: float
    density: np.ndarray
    effective: np.ndarray
    peaks: dict
    runs: list
    rests: list


def _spans(mask, minimum, duration):
    edges = np.flatnonzero(np.diff(np.r_[False, mask, False])) * model.DT
    return [(float(a), min(float(b), duration)) for a, b in edges.reshape(-1, 2) if b - a >= minimum]


def _average(values):
    # Display quarter-second bins; use all original 20 ms samples for window searches.
    starts = np.arange(0, len(values), BIN_SAMPLES)
    return np.add.reduceat(values, starts) / np.diff(np.r_[starts, len(values)])



def profile(source):
    if isinstance(source, str):
        source = load_rbarproj(source)
    duration = float(source['T'])
    times = np.asarray(source['times'], dtype=float)
    if (not 0 < duration <= 86400 or not len(times) or not np.isfinite(times).all()
            or times.min() < 0 or times.max() > duration):
        raise ValueError('Invalid chart range')
    # np.convolve(..., mode="same") can be longer than the signal on very short charts.
    _, raw = model.rate_from_notes(times, max(2., duration))
    raw = raw[:math.ceil(duration / model.DT)]
    capped = model.cap_rate(raw)
    sums = np.r_[0., np.cumsum(capped)]
    peaks = {}
    for seconds in (10, 30, 60):
        size = min(len(raw), round(seconds / model.DT))
        totals = sums[size:] - sums[:-size]
        i = int(totals.argmax())
        peaks[seconds] = (i * model.DT, min(duration, (i + size) * model.DT), float(totals[i] / size))
    runs = _spans(capped >= model.CH_HZ, .8, duration)
    rests = _spans(capped < .5, model.REST_MIN, duration)
    return Profile(source['name'], duration, _average(raw), _average(capped), peaks, runs, rests)
