"""Post-process only the transparent bar, preserving the external video/background."""
from __future__ import annotations

import math
import random

import numpy as np
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QImage, QPainter


def _pixels(image):
    return np.frombuffer(image.bits(), np.uint8).reshape(image.height(), image.width(), 4)


def _shift(pixels, dx):
    shifted = np.zeros_like(pixels)
    if dx > 0:
        shifted[:, dx:] = pixels[:, :-dx]
    elif dx < 0:
        shifted[:, :dx] = pixels[:, -dx:]
    else:
        return pixels
    return shifted


def _split(image, distance):
    if distance == 0:
        return
    pixels = _pixels(image)
    # The premultiplied R and B channels travel with the corresponding coverage.
    for channel, delta in ((0, distance), (2, -distance)):
        pixels[:, :, channel] = _shift(pixels[:, :, channel], delta)
    pixels[:, :, 3] = np.maximum(pixels[:, :, 3], pixels[:, :, :3].max(axis=2))


def _glitch(image, u, duration, strength, params):
    pixels = _pixels(image)
    tick = int(u * duration * params['rate'] / 1000)
    rng = random.Random(params['seed'] + tick)
    for _ in range(params['bands']):
        y = rng.randrange(image.height())
        rows = pixels[y:y + max(1, round(image.height() * rng.uniform(.01, .14)))]
        dx = round(image.width() * params['shift'] * .01 * rng.uniform(-1, 1) * strength)
        rows[:] = _shift(rows, dx)


def _blinds(image, u, strength, params):
    pixels = _pixels(image)
    count = params['bands']
    delay = params['delay'] / 100
    for i in range(count):
        phase = (u - i * delay / (count - 1)) / (1 - delay)
        if 0 < phase < 1:
            start = round(image.width() * i / count)
            end = round(image.width() * (i + 1) / count)
            width = round((end - start) * min(1, strength * math.sin(phase * math.pi)))
            pixels[:, start:start + width] = 0


def _zoom(image, pivot, scale):
    output = QImage(image.size(), image.format())
    output.fill(Qt.transparent)
    with QPainter(output) as p:
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.translate(pivot, image.height() / 2)
        p.scale(scale, scale)
        p.drawImage(QPointF(-pivot, -image.height() / 2), image)
    return output


def compose(renderer, w, h, time, active, filters):
    """Sample earlier frames from the timeline so seeking and export are identical."""
    def source(ms, effects):
        frame = QImage(math.ceil(w), math.ceil(h), QImage.Format_RGBA8888_Premultiplied)
        frame.fill(Qt.transparent)
        with QPainter(frame) as painter:
            painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)
            renderer._render_bar(painter, w, h, ms, effects)
        return frame

    image = source(time, active)
    for frame in filters:
        spec, u = frame.spec, frame.progress
        power = spec.intensity * frame.opacity
        pulse = math.sin(u * math.pi) * power
        params = spec.parameters()
        if spec.kind == 'split':
            _split(image, round(h * params['shift'] / 100 * pulse))
        elif spec.kind == 'glitch':
            _glitch(image, u, frame.duration, pulse, params)
        elif spec.kind == 'impact':
            kick = math.cos(u * math.tau * params['rebound']) * (1 - u) ** 3
            image = _zoom(image, renderer.judge_x(w), max(.1, 1 + params['zoom'] * .01 * power * kick))
        elif spec.kind == 'invert':
            amount = min(1, power * math.sin(math.pi * params['cycles'] * u) ** 2)
            pixels = _pixels(image)
            rgb = pixels[:, :, :3]
            rgb[:] = rgb * (1 - amount) + (pixels[:, :, 3:] - rgb) * amount
        elif spec.kind == 'dip':
            ramp = (1 - params['hold'] / 100) / 2
            opacity = 1 - min(1, min(u / ramp, (1 - u) / ramp, 1) * power)
            pixels = _pixels(image)
            pixels[:] = pixels * opacity
        elif spec.kind == 'blinds':
            _blinds(image, u, power, params)
        elif spec.kind == 'afterimage':
            with QPainter(image) as painter:
                painter.setCompositionMode(QPainter.CompositionMode_DestinationOver)
                for i in range(1, params['count'] + 1):
                    ms = time - i * params['spacing']
                    if ms < 0:
                        break
                    painter.setOpacity(min(1, pulse * .68 ** i))
                    painter.drawImage(0, 0, source(ms, renderer._active_effects(ms)))
            renderer.frame_ms = time
    return image
