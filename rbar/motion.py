"""Spatial note paths. Progress zero always denotes the judgment point."""
from dataclasses import dataclass, field
import math

KINDS = {'line': '直线', 'arc': '弧线', 'wave': '波浪', 'fan': '汇聚', 'bezier': '贝塞尔'}


@dataclass
class Motion:
    kind: str = 'line'
    lanes: int = 1
    routing: dict[str, int] = field(default_factory=dict)
    amplitude: float = 23.
    cycles: float = 1.
    spin: float = 0.
    left: float = 1.
    right: float = 1.
    curve: tuple = (.3, .9, .7, -.9)
    start: float = 0.
    end: float = 0.

    @classmethod
    def read(cls, raw):
        result = cls()
        if not isinstance(raw, dict):
            return result
        if isinstance(raw.get('kind'), str) and raw['kind'] in KINDS:
            result.kind = raw['kind']
        for key, lo, hi in [('amplitude', -50, 50), ('cycles', .25, 8), ('spin', -1440, 1440),
                            ('left', .25, 4), ('right', .25, 4), ('start', 0, 86400000), ('end', 0, 86400000)]:
            v = raw.get(key)
            if type(v) in (float, int) and lo <= v <= hi:
                setattr(result, key, v)
        if type(raw.get('lanes')) is int and 1 <= raw['lanes'] <= 4:
            result.lanes = raw['lanes']
        if isinstance(raw.get('routing'), dict):
            result.routing = {key: lane for key, lane in raw['routing'].items()
                              if isinstance(key, str) and type(lane) is int and 0 <= lane < 4}
        curve = raw.get('curve')
        if (isinstance(curve, (tuple, list)) and len(curve) == 4 and
                all(type(v) in (int, float) and (-1 if i % 2 else 0) <= v <= 1 for i, v in enumerate(curve))):
            result.curve = tuple(curve)
        return result

    def lane(self, note):
        return self.routing.get(note.type, note.lane) % self.lanes

    def speed(self, side):
        return self.left if side < 0 else self.right

    def offset(self, u, lane=0):
        u = max(0., min(1., u))
        if not u or self.kind == 'line':
            return 0.
        if self.kind == 'arc':
            value = 4 * u * (1 - u)
        elif self.kind == 'wave':
            value = math.sin(u * self.cycles * math.tau)
        elif self.kind == 'fan':
            value = u * (1 if lane % 2 else -1)
        else:
            x1, y1, x2, y2 = self.curve
            lo, hi = 0., 1.
            for _ in range(13):
                t = (lo + hi) / 2
                x = 3 * (1-t) * t * ((1-t) * x1 + t * x2) + t ** 3
                if x < u:
                    lo = t
                else:
                    hi = t
            value = 3 * (1-t) * t * ((1-t) * y1 + t * y2)
        return self.amplitude * value / 100


def at(settings, ms):
    return next((m for m in reversed(settings.motion_ranges) if m.start <= ms < m.end), settings.motion)
