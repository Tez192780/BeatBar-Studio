"""Normalized keyframes are independent of the project's frame rate and tempo."""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
import re

from .effect_types import EFFECT_TYPES, EASINGS, GLOBAL_EFFECTS, Parameter, ease

BEZIER = (.33, 0., .67, 1.)
INTERPOLATIONS = {**EASINGS, 'hold': '保持', 'bezier': '贝塞尔'}
COMMON = {
    'intensity': Parameter('强度', 1, 0, 3, .01),
    'opacity': Parameter('不透明度', 100, 0, 100, .1, '%'),
    'x': Parameter('水平位置', 0, -100, 100, .1, '%'),
    'y': Parameter('垂直位置', 0, -100, 100, .1, '%'),
    'scale': Parameter('缩放比例', 100, 1, 400, .1, '%'),
    'rotation': Parameter('旋转角度', 0, -720, 720, .1, '°'),
    'color': Parameter('颜色', 0, 0, 1, .01),
}


def channels(kind):
    common = COMMON if kind not in GLOBAL_EFFECTS else {k: COMMON[k] for k in ('intensity', 'opacity')}
    return {**common, **{key: p for key, p in EFFECT_TYPES[kind].controls.items() if key != 'seed'}}


@dataclass(frozen=True)
class Keyframe:
    time: float
    value: float | str
    mode: str = 'linear'
    curve: tuple[float, ...] = BEZIER

    def to_dict(self):
        data = {'time': self.time, 'value': self.value, 'mode': self.mode}
        if self.mode == 'bezier':
            data['curve'] = list(self.curve)
        return data


def read_tracks(kind, data):
    if kind not in EFFECT_TYPES or not isinstance(data, dict):
        return {}
    return read_channels(channels(kind), data)


def read_channels(controls, data):
    if not isinstance(data, dict):
        return {}
    result = {}
    for name, param in controls.items():
        points = data.get(name)
        if not isinstance(points, (list, tuple)):
            continue
        track = {}
        for item in points:
            if not isinstance(item, dict):
                continue
            t, value = item.get('time'), item.get('value')
            if type(t) not in (float, int) or not 0 <= t <= 1:
                continue
            if name == 'color':
                if not isinstance(value, str) or not re.fullmatch(r'#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?', value):
                    continue
            elif type(value) not in (float, int) or not param.low <= value <= param.high:
                continue
            curve = item.get('curve')
            if not (isinstance(curve, (list, tuple)) and len(curve) == 4
                    and all(type(v) in (float, int) and 0 <= v <= 1 for v in curve)):
                curve = BEZIER
            mode = str(item.get('mode'))
            track[t] = Keyframe(t, value, mode if mode in INTERPOLATIONS else 'linear', tuple(curve))
        if track:
            result[name] = tuple(track[t] for t in sorted(track))
    return result


def _cubic(a, b, u):
    return 3 * (1 - u) ** 2 * u * a + 3 * (1 - u) * u ** 2 * b + u ** 3


def fraction(start, u):
    if start.mode == 'hold':
        return 0.0
    if start.mode != 'bezier':
        return ease(start.mode, u)
    if u <= 0 or u >= 1:
        return u
    # Handle X is time, so invert x(t) before evaluating y(t).
    x1, y1, x2, y2 = start.curve
    lo, hi = 0., 1.
    for _ in range(17):
        mid = (lo + hi) / 2
        if _cubic(x1, x2, mid) < u:
            lo = mid
        else:
            hi = mid
    return _cubic(y1, y2, (lo + hi) / 2)


def sample(track, time):
    index = bisect_right(track, time, key=lambda frame: frame.time)
    if index == 0 or index == len(track):
        return track[0 if index == 0 else -1].value
    start, end = track[index - 1:index + 1]
    amount = fraction(start, (time - start.time) / (end.time - start.time))
    if isinstance(start.value, str):
        a, b = start.value[1:].rjust(8, 'f'), end.value[1:].rjust(8, 'f')
        parts = []
        for offset in range(0, 8, 2):
            left, right = int(a[offset:offset + 2], 16), int(b[offset:offset + 2], 16)
            parts.append(f'{round(left + (right - left) * amount):02x}')
        return '#' + ''.join(parts)
    return start.value + (end.value - start.value) * amount
