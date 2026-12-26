"""计算活动特效、震动位移与特效绘制。"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush, QColor, QGradient, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF, QRadialGradient,
)
from ..effect_types import EFFECT_TYPES, GLOBAL_EFFECTS, ease
from ..keyframes import sample
from ..model import EffectSpec
from . import effect_shapes
from .colors import paint_brush, parse_paint
from .primitives import WHITE, mix, qc


@dataclass(frozen=True)
class EffectFrame:
    spec: EffectSpec
    progress: float
    opacity: float
    duration: float
    animated: dict


class EffectLayer:
    # ----------------------------------------------------------------- 特效
    def _active_effects(self, t_ms: float):
        """Use elapsed time for fades and eased progress for the movement itself."""
        active = []
        for cue in self.p.visible_effects(t_ms):
            elapsed = t_ms - cue.t
            for spec in cue.specs:
                if not spec.enabled or spec.kind not in EFFECT_TYPES:
                    continue
                duration = self.p.effect_duration(cue, spec)
                if not 0 <= elapsed < duration:
                    continue
                opacity = min(1.0, elapsed / spec.fade_in if spec.fade_in else 1.0,
                              (duration - elapsed) / spec.fade_out if spec.fade_out else 1.0)
                progress = elapsed / duration
                animated = {name: sample(track, progress) for name, track in spec.tracks.items() if track}
                if animated:
                    controls = EFFECT_TYPES[spec.kind].controls
                    params = {key: value for key, value in animated.items() if key in controls}
                    spec = replace(spec, params={**spec.params, **params},
                                   intensity=animated.get('intensity', spec.intensity),
                                   color=animated.get('color', spec.color))
                    opacity *= animated.get('opacity', 100) / 100
                if opacity > 0 and spec.intensity > 0:
                    active.append(EffectFrame(spec, ease(spec.easing, progress), opacity, duration, animated))
        return active

    @staticmethod
    def _collapse_scale(effects):
        scale = 1.0
        for frame in effects:
            if frame.spec.kind != 'collapse':
                continue
            params = frame.spec.parameters()
            u = frame.progress
            contraction = params['depth'] * math.sin(min(1, u / .54) * math.pi) ** 2
            rebound = params['peak'] * math.sin(max(0, (u - .46) / .54) * math.pi) ** 2
            scale *= 1 + (rebound - contraction) * frame.spec.intensity * frame.opacity / 100
        return max(.025, min(4, scale))

    def _shake_offset(self, t_ms: float, effects=None) -> tuple[float, float]:
        dx = dy = 0.0
        for frame in (self._active_effects(t_ms) if effects is None else effects):
            spec, u, opacity = frame.spec, frame.progress, frame.opacity
            if spec.kind != 'shake':
                continue
            params = spec.parameters()
            amplitude = min(3.0, spec.intensity) * opacity * (1 - u) ** 2 / 100
            phase = u * math.tau * params['cycles']
            angle = math.radians(params['angle'])
            x = math.sin(phase) * params['horizontal'] * amplitude
            y = math.cos(phase * 1.7) * params['vertical'] * amplitude
            aspect = max(1, self.rs.width) / max(1, self.rs.height)
            dx += x * math.cos(angle) - y * math.sin(angle) / aspect
            dy += y * math.cos(angle) + x * math.sin(angle) * aspect
        return dx, dy

    def _draw_effects(self, p: QPainter, w: float, h: float, t_ms: float, effects=None,
                      *, behind_notes: bool = False) -> None:
        if effects is None:
            effects = self._active_effects(t_ms)
        if not effects:
            return
        jx = self.judge_x(w)
        bounds = QRectF(0, 0, w, h)
        for frame in effects:
            spec, u, opacity, duration = frame.spec, frame.progress, frame.opacity, frame.duration
            kind = spec.kind
            behind = EFFECT_TYPES[kind].behind if spec.layer == 'auto' else spec.layer == 'back'
            if kind in GLOBAL_EFFECTS or behind != behind_notes:
                continue
            strength = min(3.0, spec.intensity)
            value = spec.color or '#ffffff'
            params = spec.parameters()
            p.save()
            p.setClipRect(bounds, Qt.IntersectClip)
            p.setOpacity(p.opacity() * opacity)
            animated = frame.animated
            if animated:
                p.translate(jx + w * animated.get('x', 0) / 100, h * (.5 + animated.get('y', 0) / 100))
                p.rotate(animated.get('rotation', 0))
                scale = animated.get('scale', 100) / 100
                p.scale(scale, scale)
                p.translate(-jx, -h * .5)
            if kind == 'flash':
                attack = params['attack'] / 100 if 'attack' in spec.params else 1 / 14
                a = min(1.0, u / attack) * (1.0 - u) ** 1.4 * 0.85 * strength
                if a > 0.003:
                    p.fillRect(bounds, paint_brush(value, bounds, t_ms, min(1.0, a)))
                p.restore()
                continue
            paint = parse_paint(value)
            if paint.kind == 'solid':
                color = paint.sample(0, t_ms)
                p.setOpacity(p.opacity() * color.alphaF())
                self._paint_effect(p, spec, w, h, jx, u, strength, color, params, duration)
            else:
                # Color the effect mask alone, preserving transparency of all other layers.
                mask = QImage(math.ceil(w), math.ceil(h), QImage.Format_ARGB32_Premultiplied)
                mask.fill(Qt.transparent)
                with QPainter(mask) as layer:
                    layer.setRenderHint(QPainter.Antialiasing)
                    self._paint_effect(layer, spec, w, h, jx, u, strength, WHITE, params, duration)
                    layer.setCompositionMode(QPainter.CompositionMode_SourceIn)
                    layer.fillRect(bounds, paint_brush(value, bounds, t_ms))
                p.drawImage(QPointF(0, 0), mask)
            p.restore()

    def _paint_effect(self, p, spec, w, h, jx, u, strength, color, params, duration):
        kind = spec.kind
        y = h * .5
        if kind == 'burst':
            self._draw_burst(p, w, h, jx, u, strength, color, params)
        elif kind == 'glow':
            self._draw_glow(p, w, h, jx, u, strength, color, params)
        elif kind == 'stripe':
            self._draw_stripe(p, w, h, u, strength, color, params)
        elif kind == 'crystal':
            effect_shapes.crystal(p, jx, y, h, u, strength, color, params, spec.particle_shape, duration)
        elif kind == 'charge':
            effect_shapes.charge(p, jx, y, w, h, u, strength, color, params)
        elif kind in ('echo', 'shockwave'):
            effect_shapes.rings(p, jx, y, w, h, u, strength, color, params, kind == 'echo')
        elif kind == 'wave':
            effect_shapes.wave(p, jx, y, w, h, u, strength, color, params)
        elif kind == 'edge':
            effect_shapes.edge(p, w, h, u, strength, color, params, self.th.plate)
        elif kind == 'star':
            effect_shapes.star(p, jx, y, h, u, strength, color, params)
        elif kind == 'arc':
            effect_shapes.arc(p, jx, y, w, h, u, strength, color, params)
        elif kind == 'orbit':
            effect_shapes.orbit(p, jx, y, h, u, strength, color, params)
        elif kind == 'crossing':
            self._draw_stripe(p, w, h, u, strength, color, params)
            p.translate(w, 0)
            p.scale(-1, 1)
            self._draw_stripe(p, w, h, u, strength, color, params)
        elif kind in ('infuse', 'steps', 'pulse', 'grid', 'spectrum'):
            effect_shapes.track(self, p, kind, jx, y, w, h, u, strength, color, params)
        elif kind in ('meteor', 'prism', 'copies', 'dust'):
            effect_shapes.note_trails(self, p, w, h, self.frame_ms, u, strength, color, spec, params)

    def _draw_burst(self, p: QPainter, w: float, h: float, jx: float,
                    u: float, strength: float, color: QColor, params: dict) -> None:
        """从判定点亮起，外沿先行，内沿稍后追上，让中心重新透出。"""
        if strength <= 0 or w <= 0 or h <= 0:
            return
        note_height = self.content_h(h) * self.rs.note_size
        half = min(h * 0.42, max(h * 0.08, note_height * 0.80 * params["height"]), w * 0.12)
        half *= 0.62 + 0.38 * min(1.0, u / 0.12)
        span = max(jx, w - jx)
        front = half + span * (1.0 - (1.0 - min(1.0, u / 0.54)) ** 1.6)
        delay = params["delay"] / 100
        tail = (span + half) * (max(0.0, u - delay) / (1 - delay)) ** 1.25
        alpha = math.sqrt(strength) * min(1.0, (1.0 - u) / 0.24)
        highlight = mix(color, WHITE, 0.48)

        # 两个同心轮廓按奇偶规则镂空，透明导出时不擦除已有图层。
        band = QPainterPath()
        for extent in (front, tail):
            if extent <= 0:
                continue
            bevel = min(half, extent)
            shoulder = extent - bevel
            band.moveTo(-extent, 0)
            band.lineTo(-shoulder, -bevel)
            band.lineTo(shoulder, -bevel)
            band.lineTo(extent, 0)
            band.lineTo(shoulder, bevel)
            band.lineTo(-shoulder, bevel)
            band.closeSubpath()

        p.save()
        p.translate(jx, h * 0.5)
        if u < 0.22:
            radius = half * 1.85
            glow = QRadialGradient(QPointF(0, 0), radius)
            glow.setColorAt(0.0, qc(highlight, alpha * (1.0 - u / 0.22)))
            glow.setColorAt(1.0, qc(color, 0.0))
            p.fillRect(QRectF(-radius, -radius, 2 * radius, 2 * radius), glow)

        gradient = QLinearGradient(0, 0, front, 0)
        gradient.setSpread(QGradient.ReflectSpread)
        gradient.setColorAt(0.0, qc(color, 0.50 * alpha))
        gradient.setColorAt(0.72, qc(color, 0.86 * alpha))
        gradient.setColorAt(1.0, qc(highlight, 0.98 * alpha))
        p.fillPath(band, gradient)

        # 尖端的亮边先划过，内侧再留一道逐渐消失的折线余光。
        p.setBrush(Qt.NoBrush)
        for tip, size, opacity in ((front, half, alpha),
                                   (tail * 0.76, min(half, tail * 0.55), alpha * 0.58)):
            if size <= 0:
                continue
            p.setPen(QPen(qc(highlight, opacity), half * 0.065, Qt.SolidLine, Qt.FlatCap, Qt.MiterJoin))
            for side in (-1, 1):
                edge = side * (tip - size)
                p.drawPolyline(QPolygonF([QPointF(edge, -size), QPointF(side * tip, 0),
                                          QPointF(edge, size)]))
        p.restore()

    def _draw_glow(self, p: QPainter, w: float, h: float, jx: float,
                   u: float, strength: float, color: QColor, params: dict) -> None:
        """判定点周围的柔光脉冲。"""
        env = math.sin(math.pi * min(1.0, u)) ** 0.7
        alpha = 0.42 * env * min(1.0, strength)
        if alpha <= 0.004:
            return
        radius = h * (1.6 + 1.2 * u) * params["radius"]
        grad = QRadialGradient(QPointF(jx, h * 0.5), max(1.0, radius))
        grad.setColorAt(0.0, qc(color.name(), min(1.0, alpha)))
        grad.setColorAt(0.55, qc(color.name(), min(1.0, alpha * 0.35)))
        grad.setColorAt(1.0, qc(color.name(), 0.0))
        p.save()
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(grad))
        p.drawRect(QRectF(0, 0, w, h))
        p.restore()

    def _draw_stripe(self, p: QPainter, w: float, h: float,
                     u: float, strength: float, color: QColor, params: dict) -> None:
        """一条从左扫到右的斜向光带。"""
        env = math.sin(math.pi * min(1.0, u)) ** 0.8
        alpha = 0.55 * env * min(1.0, strength)
        if alpha <= 0.004:
            return
        band = max(1.0, h * 0.5 * params["width"])
        slope = math.tan(math.radians(params["angle"]))
        pad = band + abs(slope) * h / 2
        cx = -pad + (w + pad * 2) * u
        grad = QLinearGradient(cx - band, 0, cx + band, 0)
        grad.setColorAt(0.0, qc(color.name(), 0.0))
        grad.setColorAt(0.5, qc(color.name(), min(1.0, alpha)))
        grad.setColorAt(1.0, qc(color.name(), 0.0))
        p.save()
        p.translate(0, h / 2)
        p.shear(-slope, 0)
        p.fillRect(QRectF(cx - band, -h / 2, 2 * band, h), grad)
        p.restore()
