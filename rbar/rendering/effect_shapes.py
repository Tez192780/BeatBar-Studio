"""Time-addressable vector effects. All coordinates are local to the rhythm bar."""
from __future__ import annotations

from functools import lru_cache
import math
import random

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainterPath, QPen, QRadialGradient

from .primitives import WHITE, mix, qc, shape_path


def _halo(p, x, y, radius, color, alpha):
    gradient = QRadialGradient(QPointF(x, y), radius)
    gradient.setColorAt(0, qc(color, alpha))
    gradient.setColorAt(.35, qc(color, alpha * .42))
    gradient.setColorAt(1, qc(color, 0))
    p.fillRect(QRectF(x - radius, y - radius, 2 * radius, 2 * radius), gradient)


@lru_cache(maxsize=64)
def _shards(seed, count):
    rng = random.Random(seed)
    return tuple((rng.uniform(-1, 1), rng.random(), rng.random(), rng.random()) for _ in range(count))


def crystal(p, x, y, h, u, power, color, params, shape, duration):
    _halo(p, x, y, h * .94, color, power * .8 * math.exp(-u * 9))
    spin = params['spin'] * duration / 1000
    scatter = params['scatter']
    shards = _shards(params['seed'], params['count'])
    for i, (angle, speed, size, delay) in enumerate(shards):
        lag = .13 * delay * scatter
        age = (u - lag) / (1 - lag)
        if age <= 0:
            continue
        side = -1 if i % 2 else 1
        direction = math.radians(angle * params['spread'] / 2)
        distance = (1 - (1 - age) ** 3) * h * params['speed'] * (1.6 + (speed - .5) * 2.3 * scatter)
        px = x + side * (.08 * h + math.cos(direction) * distance)
        py = y + math.sin(direction) * distance + h * params['gravity'] * age ** 2
        radius = h * .053 * params['size'] * (1 + (size - .5) * scatter) * (1 - age) ** .7
        tint = mix(color, WHITE, .55 if i % 3 == 0 else .04)
        alpha = power * (1 - age) ** 1.45
        if i % 4 == 0 and params["count"] >= 8:
            p.setPen(QPen(qc(tint, alpha), max(.6, radius * .39), Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(px, py), QPointF(px - side * 4 * radius, py - 4 * radius * math.sin(direction)))
        else:
            p.save()
            p.translate(px, py)
            p.rotate(side * spin * age * (1 + angle * scatter))
            p.fillPath(shape_path(0, 0, radius, shape), qc(tint, alpha))
            p.restore()


def charge(p, x, y, w, h, u, power, color, params):
    impact = params['impact'] / 100
    if u >= impact:
        release = (u - impact) / (1 - impact)
        _halo(p, x, y, h * (1 + release), color, power * (1 - release) ** 2)
        p.setPen(QPen(qc(color, power * (1 - release)), h * .018))
        for side in (-1, 1):
            px = x + side * h * (.18 + release * .6)
            p.drawLine(QPointF(px, h * .15), QPointF(px, h * .85))
        return
    progress = u / impact
    count = params['count']
    for side, span in ((-1, x), (1, w - x)):
        for i in range(count):
            v = progress - .38 * i / count
            if v < 0:
                continue
            gap = h * .1 + span * params['spread'] / 100 * (1 - v) ** 1.6
            px = x + side * gap
            opacity = power * (1 - i / count) * min(1, v * 6, (1 - progress) * 12)
            arm = h * (.09 + .18 * v)
            _halo(p, px, y, h * .36, color, opacity * .2)
            for sign in (-1, 1):
                elbow = QPointF(px + side * arm * .75, y + sign * arm)
                p.setPen(QPen(qc(color, opacity), h * (.024 if i == 0 else .012)))
                p.drawLine(QPointF(px, y), elbow)
                p.setPen(QPen(qc(color, opacity * .5), h * .008))
                p.drawLine(elbow, QPointF(px + side * h * .45, elbow.y()))
    _halo(p, x, y, h * .6, color, power * progress ** 4)


def rings(p, x, y, w, h, u, power, color, params, diamond):
    p.setBrush(Qt.NoBrush)
    count = params['count']
    for i in range(count):
        delay = .52 * i / count
        v = (u - delay) / (1 - delay)
        if v < 0:
            continue
        expansion = 1 - (1 - v) ** 2
        alpha = power * (1 - v) ** 1.6
        if diamond:
            radius = h * (.13 + .47 * expansion * params['reach'])
            path = shape_path(0, 0, radius, 'diamond')
            p.save()
            p.translate(x, y)
            p.rotate(v * params['spin'])
            p.scale(1 + expansion * 1.1, 1)
            p.setPen(QPen(qc(color, alpha * .15), h * .065))
            p.drawPath(path)
            p.setPen(QPen(qc(color, alpha), h * (.008 + .018 * (1 - v))))
            p.drawPath(path)
            p.restore()
        else:
            rx = h * .1 + max(x, w - x) * expansion * params['reach']
            ry = h * (.08 + .4 * expansion)
            width = h * params['width'] * (.009 + .025 * (1 - v))
            for scale, opacity in ((4, .09), (2, .24), (1, 1)):
                p.setPen(QPen(qc(color, alpha * opacity), width * scale))
                p.drawEllipse(QPointF(x, y), rx, ry)


def wave(p, x, y, w, h, u, power, color, params):
    wavelength = params['wavelength'] * h
    amplitude = params['amplitude'] * h / 100
    center = u * (max(x, w - x) + h)
    p.setBrush(Qt.NoBrush)
    for side, span in ((-1, x), (1, w - x)):
        if center > span + h * 2:
            continue
        _halo(p, x + side * center, y, h * .6, color, power * .27 * (1 - u))
        for i in range(params['count']):
            offset = center - h * .09 * i
            start, end = max(0, offset - h * 1.35), min(span, offset + h * 1.35)
            steps = max(2, math.ceil((end - start) / max(.75, wavelength / 20)))
            path = QPainterPath()
            for j in range(steps + 1):
                distance = start + (end - start) * j / steps
                d = distance - offset
                height = math.exp(-(d / (h * .51)) ** 2) * math.sin(d * math.tau / wavelength + i * .65)
                point = QPointF(x + side * distance, y + height * amplitude * (1 - .65 * u) / (1 + .2 * i))
                if j == 0:
                    path.moveTo(point)
                else:
                    path.lineTo(point)
            p.setPen(QPen(qc(color, power * (1 - u ** 4) / (1 + i)), h * .018 / (1 + i * .32)))
            p.drawPath(path)


def edge(p, w, h, u, power, color, params, plate):
    margin = h * plate.margin if plate.mode == 'plate' else 0
    inset = margin + .04 * h
    length = params['length'] * w / 100
    progress = u * params['cycles'] % 1
    head = (w + length) * progress
    for direction in (-1, 1):
        p.save()
        if direction < 0:
            p.translate(w, h)
            p.rotate(180)
        gradient = QLinearGradient(head - length, inset, head, inset)
        gradient.setColorAt(0, qc(color, 0))
        gradient.setColorAt(.75, qc(color, power * .56))
        gradient.setColorAt(1, qc(mix(color, WHITE, .7), power))
        for scale, strength in ((4, .14), (2, .24), (1, 1)):
            thickness = params['width'] * h * .017 * scale
            p.save()
            p.setOpacity(p.opacity() * strength)
            p.fillRect(QRectF(head - length, inset - thickness / 2, length, thickness), gradient)
            p.restore()
        _halo(p, head, inset, h * .22, color, power * .84)
        p.restore()


def note_trails(renderer, p, w, h, t_ms, u, power, color, spec, params):
    """Use each approaching note's actual path, lane, size and travel direction."""
    envelope = min(1, u * 12, (1 - u) * 12) * power
    for note in renderer._visible(t_ms, w):
        if note.t <= t_ms or (spec.note_type and note.type != spec.note_type):
            continue
        style = renderer.th.styles.get(note.type)
        if not style:
            continue
        side = renderer.side_of(note)
        x = renderer.note_x(note.t, t_ms, w, side)
        if not 0 <= x <= w:
            continue
        y = renderer.path_y(note.lane, h, x, w, side)
        radius = renderer.note_radius(h, style)
        alpha = envelope * min(1, (note.t - t_ms) / 140)
        if spec.kind == 'copies':
            for i in range(params['count'], 0, -1):
                fraction = i / (params['count'] + 1)
                center = renderer.note_x(note.t + i * params['spacing'], t_ms, w, side)
                cy = renderer.path_y(note.lane, h, center, w, side)
                path = shape_path(center, cy, radius * (1 - .75 * fraction), style.shape)
                p.fillPath(path, qc(color, alpha * (1 - fraction) ** 1.5))
        elif spec.kind == 'dust':
            particles = _shards(params['seed'] + int(note.t), params['count'])
            for angle, speed, size, delay in particles:
                age = (delay + u * 3) % 1
                px = x + side * h * params['length'] * age * (.6 + speed * .4)
                py = y + angle * radius * (1 + age)
                p.setBrush(qc(color, alpha * (1 - age)))
                p.setPen(Qt.NoPen)
                p.drawEllipse(QPointF(px, py), radius * size * .18, radius * size * .18)
        elif spec.kind == 'meteor':
            tail = x + side * h * params['length']
            thickness = radius * params['width']
            gradient = QLinearGradient(x, y, tail, y)
            gradient.setColorAt(0, qc(mix(color, WHITE, .48), alpha))
            gradient.setColorAt(.24, qc(color, alpha * .58))
            gradient.setColorAt(1, qc(color, 0))
            path = QPainterPath(QPointF(x, y - thickness))
            path.quadTo(x + side * h * .35, y, tail, y)
            path.quadTo(x + side * h * .35, y, x, y + thickness)
            path.closeSubpath()
            p.fillPath(path, gradient)
            p.fillRect(QRectF(min(x, tail), y - h * .009, abs(x - tail), h * .018), gradient)
            _halo(p, x, y, radius * 1.8, color, alpha * .6)
        else:
            pulse = .55 - .45 * math.cos(u * math.tau * params['cycles'])
            gap = h * .38 * pulse * params['distance'] * min(1, (note.t - t_ms) / 320)
            count = params['count']
            for sign, accent in ((-1, '#49dbff'), (1, '#ff388a')):
                tint = mix(color, QColor(accent), .68)
                for i in range(count, 0, -1):
                    fraction = i / count
                    distance = gap * fraction
                    path = shape_path(x + side * distance, y + sign * distance * .77,
                                      radius * (1 - fraction * .52), style.shape)
                    opacity = alpha * (1 - fraction * .8)
                    p.fillPath(path, qc(tint, opacity * .45))
                    p.setPen(QPen(qc(tint, opacity), max(.6, radius * .06)))
                    p.setBrush(Qt.NoBrush)
                    p.drawPath(path)


def star(p, x, y, h, u, power, color, params):
    alpha = (1 - u) ** 1.6 * power
    _halo(p, x, y, h * .65, color, alpha)
    p.translate(x, y)
    p.rotate(params['spin'] * u)
    for angle, length in ((0, h * 1.8), (90, h * .48), (45, h * .35), (135, h * .35)):
        p.save()
        p.rotate(angle)
        radius = length * params['reach'] * (.6 + math.sin(math.pi * u) * .55)
        half = .06 * h * (1 - u)
        path = QPainterPath(QPointF(-radius, 0))
        path.lineTo(0, -half)
        path.lineTo(radius, 0)
        path.lineTo(0, half)
        path.closeSubpath()
        p.fillPath(path, qc(mix(color, WHITE, .45), alpha))
        p.restore()


def arc(p, x, y, w, h, u, power, color, params):
    rng = random.Random(params['seed'] + int(u * 12))
    p.setBrush(Qt.NoBrush)
    for side, span in ((-1, x), (1, w - x)):
        for i in range(params['count']):
            length = span * params['reach'] / 100 * rng.uniform(.6, 1) * (.4 + .6 * math.sin(math.pi * u))
            path = QPainterPath(QPointF(x, y))
            for j in range(1, 21):
                px = x + side * length * j / 20
                py = y + rng.uniform(-.21, .21) * h
                path.lineTo(px, py)
                if rng.random() < .2:
                    path.lineTo(px + side * h * .18, py + rng.uniform(-.2, .2) * h)
                    path.moveTo(px, py)
            alpha = (1 - u) * power / (1 + i * .45)
            p.setPen(QPen(qc(color, alpha * .2), h * .035))
            p.drawPath(path)
            p.setPen(QPen(qc(mix(color, WHITE, .35), alpha), h * .011))
            p.drawPath(path)


def orbit(p, x, y, h, u, power, color, params):
    envelope = math.sin(u * math.pi) ** .65
    radius = h * params['reach'] * (.25 + .35 * envelope)
    p.translate(x, y)
    p.setBrush(Qt.NoBrush)
    for i in range(params['count']):
        p.save()
        p.rotate(180 * (u * params['cycles'] + i / params['count']))
        p.setPen(QPen(qc(color, power * envelope * .8), .013 * h))
        p.drawEllipse(QPointF(), radius, radius * .33)
        _halo(p, radius, 0, h * .1, color, power * envelope)
        p.restore()


def track(renderer, p, kind, x, y, w, h, u, power, color, params):
    envelope = math.sin(math.pi * u) * power
    p.setPen(Qt.NoPen)
    if kind == 'infuse':
        half = h * params['height'] * .5
        for side, span in ((-1, x), (1, w - x)):
            end = x + side * span * (1 - (1 - u) ** 2)
            grad = QLinearGradient(x, y, end, y)
            grad.setColorAt(0, qc(color, envelope * .16))
            grad.setColorAt(.93, qc(color, envelope * .6))
            grad.setColorAt(1, qc(WHITE, envelope))
            p.fillRect(QRectF(min(x, end), y - half, abs(end - x), half * 2), grad)
    elif kind == 'steps':
        count = params['count']
        width = w / count
        height = h * params['height']
        for i in range(count):
            amount = min(1, max(0, u * count - i))
            p.setBrush(qc(color, amount * power * min(1, (1 - u) * 6) * .7))
            p.drawRoundedRect(QRectF((i + .04) * width, y - height / 2, width * .92, height), 3, 3)
    elif kind == 'pulse':
        tm, source = renderer.p.effect_clock(renderer.frame_ms)
        beat = math.exp(-5 * ((tm.beat(source) * params['cycles']) % 1))
        height = h * (.16 + .84 * beat * params['depth'] / 100)
        gradient = QLinearGradient(0, y - height / 2, 0, y + height / 2)
        gradient.setColorAt(0, qc(color, 0))
        gradient.setColorAt(.5, qc(color, (.1 + beat * .55) * power))
        gradient.setColorAt(1, qc(color, 0))
        p.fillRect(QRectF(0, y - height / 2, w, height), gradient)
    elif kind == 'grid':
        count = params['count']
        p.setPen(QPen(qc(color, envelope * .55), h * .009))
        for sign in (-1, 1):
            for i in range(-count, count + 1):
                p.drawLine(QPointF(x + w * i / count * .3, y), QPointF(x + w * i / count, y + sign * y))
            for i in range(7):
                offset = ((i + u * params['cycles']) % 7 / 7) ** 2 * y
                p.drawLine(QPointF(0, y + sign * offset), QPointF(w, y + sign * offset))
    elif kind == 'spectrum' and renderer.p.effect_audio is not None:
        from ..audio.spectrum import spectrum_levels
        samples, rate = renderer.p.effect_audio
        count = params['count']
        levels = spectrum_levels(samples, rate, renderer.frame_ms, count)
        width = w / count
        p.setBrush(qc(color, power * .78))
        for i, level in enumerate(levels):
            height = float(level) * h * params['height']
            p.drawRect(QRectF(width * (i + .11), y - height / 2, width * .78, height))
