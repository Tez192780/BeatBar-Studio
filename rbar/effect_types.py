"""Effect catalogue and parameter bounds shared by project IO, the editor and renderer."""
from __future__ import annotations

from dataclasses import dataclass
import math


@dataclass(frozen=True)
class Parameter:
    label: str
    default: float
    low: float
    high: float
    step: float = 1
    suffix: str = ''

    def normalized(self, value):
        if type(value) not in (int, float) or not self.low <= value <= self.high:
            return self.default
        return round(value) if self.step == 1 else value


@dataclass(frozen=True)
class EffectType:
    label: str
    duration: int
    behind: bool
    controls: dict[str, Parameter]


EFFECT_TYPES = {
    'flash': EffectType('全屏闪白', 200, False, {
        'attack': Parameter('亮起时间占比', 7, 1, 90, 1, '%'),
    }),
    'burst': EffectType('判定点扩散', 420, True, {
        'height': Parameter('光带高度', 1.0, .15, 1.5, .05, '×'),
        'delay': Parameter('中心展开延迟', 22, 0, 75, 1, '%'),
    }),
    'shake': EffectType('画面震动', 320, False, {
        'cycles': Parameter('震动次数', 7, 1, 32),
        'horizontal': Parameter('水平幅度', 1.2, 0, 8, .1, '%'),
        'vertical': Parameter('垂直幅度', 2.0, 0, 20, .1, '%'),
    }),
    'glow': EffectType('发光脉冲', 380, False, {
        'radius': Parameter('光晕范围', 1.0, .1, 4, .1, '×'),
    }),
    'stripe': EffectType('横向扫光', 340, False, {
        'width': Parameter('光带宽度', 1.0, .1, 6, .1, '×'),
        'angle': Parameter('倾斜角度', 0, -75, 75, 1, '°'),
    }),
    'crystal': EffectType('碎晶迸发', 550, True, {
        'count': Parameter('粒子数量', 36, 4, 128),
        'size': Parameter('粒子大小', 1.0, .2, 3, .1, '×'),
        'speed': Parameter('发射速度', 1.0, .1, 4, .1, '×'),
        'spread': Parameter('发射角度', 42, 0, 180, 1, '°'),
        'gravity': Parameter('重力', .12, -1, 2, .02),
        'spin': Parameter('旋转速度', 360, -1440, 1440, 1, '°/s'),
        'scatter': Parameter('随机程度', .8, 0, 1, .05),
        'seed': Parameter('随机种子', 42, 0, 999999),
    }),
    'charge': EffectType('双向蓄力', 650, True, {
        'count': Parameter('光箭数量', 6, 1, 16),
        'spread': Parameter('汇聚范围', 94, 10, 100, 1, '%'),
        'impact': Parameter('爆发时刻', 82, 30, 98, 1, '%'),
    }),
    'echo': EffectType('菱形回响', 540, True, {
        'count': Parameter('回响层数', 4, 1, 12),
        'reach': Parameter('扩张范围', 1.0, .25, 3, .05, '×'),
        'spin': Parameter('旋转角度', 0, -180, 180, 1, '°'),
    }),
    'shockwave': EffectType('多重冲击波', 700, True, {
        'count': Parameter('波环数量', 3, 1, 10),
        'reach': Parameter('扩张范围', 1.0, .2, 2, .05, '×'),
        'width': Parameter('波环粗细', 1.0, .2, 3, .1, '×'),
    }),
    'wave': EffectType('弦波传导', 700, True, {
        'amplitude': Parameter('波幅', 30, 2, 48, 1, '%'),
        'wavelength': Parameter('波长', .46, .1, 2, .02, '×'),
        'count': Parameter('弦线数量', 3, 1, 6),
    }),
    'meteor': EffectType('流星拖尾', 2000, True, {
        'length': Parameter('拖尾长度', 2.0, .15, 8, .05, '×'),
        'width': Parameter('拖尾宽度', .7, .05, 2, .05, '×'),
    }),
    'prism': EffectType('棱镜分身', 2000, True, {
        'count': Parameter('分身数量', 4, 1, 10),
        'distance': Parameter('分离距离', 1.0, .1, 2.5, .05, '×'),
        'cycles': Parameter('开合次数', 4, 1, 20),
    }),
    'edge': EffectType('边缘流光', 1200, True, {
        'length': Parameter('光尾长度', 30, 5, 100, 1, '%'),
        'width': Parameter('光线粗细', 1.0, .1, 4, .1, '×'),
        'cycles': Parameter('扫过次数', 1, 1, 12),
    }),
}
EFFECT_KINDS = {key: item.label for key, item in EFFECT_TYPES.items()}
EFFECT_DEFAULT_DUR = {key: float(item.duration) for key, item in EFFECT_TYPES.items()}
LAYERS = {'auto': '自动', 'back': '音符下方', 'front': '音符上方'}
EASINGS = {'linear': '线性', 'in': '缓入', 'out': '缓出', 'smooth': '缓入缓出', 'bounce': '回弹'}


def ease(mode: str, u: float) -> float:
    if mode == 'in':
        return u * u
    if mode == 'out':
        return 1 - (1 - u) ** 2
    if mode == 'smooth':
        return u * u * (3 - 2 * u)
    if mode == 'bounce':
        return 1 - abs(math.cos(u * math.pi * 2.5)) * (1 - u) ** 2
    return u
