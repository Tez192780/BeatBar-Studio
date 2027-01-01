"""Local, cancellable editor for an effect's normalized animation tracks."""
from __future__ import annotations

import copy
from dataclasses import replace

from PySide6.QtCore import QElapsedTimer, QPointF, QRectF, QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QLabel,
    QPushButton, QSlider, QVBoxLayout, QWidget,
)

from ..automation import PARAMETERS
from ..i18n import tr, trf
from ..keyframes import BEZIER, INTERPOLATIONS, Keyframe, channels, sample
from ..model import EffectCue
from ..render import BarRenderer
from ..rendering.colors import hex_color, sample_color
from .widgets import ColorButton, _row


class TrackGraph(QWidget):
    selected = Signal(int)
    inserted = Signal(float, float)
    moved = Signal(float, float)
    removed = Signal()

    def __init__(self):
        super().__init__()
        self.track = ()
        self.index = -1
        self.cursor = 0.
        self.drag = False
        self.setMinimumSize(480, 153)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.CrossCursor)

    def plot(self):
        return QRectF(self.rect()).adjusted(48, 12, -15, -23)

    def point(self, t, value):
        rect = self.plot()
        ratio = .5 if isinstance(value, str) else (value - self.param.low) / (self.param.high - self.param.low)
        return QPointF(rect.left() + t * rect.width(), rect.bottom() - ratio * rect.height())

    def coords(self, pos):
        rect = self.plot()
        t = max(0., min(1., (pos.x() - rect.left()) / rect.width()))
        ratio = max(0., min(1., (rect.bottom() - pos.y()) / rect.height()))
        value = self.param.low + ratio * (self.param.high - self.param.low)
        return t, round(value, 0 if self.param.step == 1 else 2)

    def paintEvent(self, event):
        rect = self.plot()
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            p.fillRect(self.rect(), QColor('#10161f'))
            for i in range(5):
                x = rect.left() + rect.width() * i / 4
                y = rect.bottom() - rect.height() * i / 4
                p.setPen(QColor('#283342'))
                p.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
                p.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
                p.setPen(QColor('#94a8be'))
                if not self.colors:
                    v = self.param.low + (self.param.high - self.param.low) * i / 4
                    p.drawText(QRectF(1, y - 10, 39, 20), Qt.AlignRight | Qt.AlignVCenter, f'{v:.3g}')
                p.drawText(QRectF(x - 17, rect.bottom() + 4, 35, 17), Qt.AlignCenter, f'{i * 25}%')
            if self.track:
                if self.colors:
                    gradient = QLinearGradient(rect.topLeft(), rect.topRight())
                    for i in range(129):
                        gradient.setColorAt(i / 128, QColor(sample(self.track, i / 128)))
                    p.fillRect(QRectF(rect.left(), rect.center().y() - 20, rect.width(), 40), gradient)
                else:
                    path = QPainterPath(self.point(0, self.track[0].value))
                    for i in range(1, 257):
                        path.lineTo(self.point(i / 256, sample(self.track, i / 256)))
                    p.setPen(QPen(QColor('#65d5ef'), 2))
                    p.drawPath(path)
            else:
                p.setPen(QColor('#9daec2'))
                p.drawText(rect, Qt.AlignCenter, tr('双击曲线区添加关键帧'))
            x = rect.left() + self.cursor * rect.width()
            p.setPen(QPen(QColor('#f6b857'), 1.4))
            p.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
            for i, frame in enumerate(self.track):
                pos = self.point(frame.time, frame.value)
                p.setPen(QPen(QColor('#ffce69' if i == self.index else '#e3f0ff'), 2))
                p.setBrush(QColor(frame.value if self.colors else '#163a50'))
                radius = 6 if i == self.index else 4
                p.drawEllipse(pos, radius, radius)

    def mousePressEvent(self, event):
        for i, frame in enumerate(self.track):
            if (self.point(frame.time, frame.value) - event.position()).manhattanLength() < 13:
                self.selected.emit(i)
                if event.button() == Qt.RightButton:
                    self.removed.emit()
                else:
                    self.drag = True
                return

    def mouseMoveEvent(self, event):
        if self.drag and event.buttons() & Qt.LeftButton:
            self.moved.emit(*self.coords(event.position()))

    def mouseReleaseEvent(self, event):
        self.drag = False

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.inserted.emit(*self.coords(event.position()))

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Delete:
            self.removed.emit()
        else:
            super().keyPressEvent(event)


class CurveHandles(QWidget):
    changed = Signal(tuple)

    def __init__(self, *, spatial=False):
        super().__init__()
        self.spatial = spatial
        self.curve = BEZIER
        self.drag = None
        self.setFixedHeight(105)
        self.setCursor(Qt.PointingHandCursor)

    def point(self, x, y):
        if self.spatial:
            y = (1 - y) / 2
        return QPointF(12 + x * (self.width() - 24), self.height() - 12 - y * (self.height() - 24))

    def paintEvent(self, event):
        x1, y1, x2, y2 = self.curve
        a, b = self.point(x1, y1), self.point(x2, y2)
        start, end = self.point(0, 0), self.point(1, 0 if self.spatial else 1)
        with QPainter(self) as p:
            p.fillRect(self.rect(), QColor('#10161f'))
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(QPen(QColor('#74889f'), 1, Qt.DashLine))
            p.drawLine(start, a)
            p.drawLine(b, end)
            path = QPainterPath(start)
            path.cubicTo(a, b, end)
            p.setPen(QPen(QColor('#73dcee'), 2))
            p.drawPath(path)
            p.setBrush(QColor('#ffc66b'))
            p.setPen(Qt.NoPen)
            for handle in (a, b):
                p.drawEllipse(handle, 6, 6)

    def mousePressEvent(self, event):
        self.drag = min((0, 2), key=lambda i: (self.point(*self.curve[i:i+2]) - event.position()).manhattanLength())
        self.mouseMoveEvent(event)

    def mouseMoveEvent(self, event):
        if self.drag is None:
            return
        curve = list(self.curve)
        x = (event.position().x() - 12) / (self.width() - 24)
        y = 1 - (event.position().y() - 12) / (self.height() - 24)
        y = max(0, min(1, y))
        curve[self.drag:self.drag+2] = (round(max(0, min(1, x)), 4), round(1 - y * 2 if self.spatial else y, 4))
        self.changed.emit(tuple(curve))

    def mouseReleaseEvent(self, event):
        self.drag = None


class EffectPreview(QWidget):
    def __init__(self, project):
        super().__init__()
        self.setFixedHeight(92)
        self.renderer = BarRenderer(project)
        self.time = 0

    def paintEvent(self, event):
        rs = self.renderer.rs
        width, height = (rs.height, rs.width) if rs.vertical else (rs.width, rs.height)
        factor = min(self.width() / max(1, width), self.height() / max(1, height))
        width, height = width * factor, height * factor
        with QPainter(self) as p:
            p.fillRect(self.rect(), QColor('#080e18'))
            p.translate((self.width() - width) / 2, (self.height() - height) / 2)
            p.setClipRect(QRectF(0, 0, width, height))
            self.renderer.render(p, width, height, self.time, clear=False)


class CurveEditor(QDialog):
    absolute = False

    def _build(self, preview):
        self.resize(680, 510)
        self.units = self.duration if self.absolute else 100
        self.resolution = max(1, round(self.duration)) if self.absolute else 10000
        root = QVBoxLayout(self)
        root.setContentsMargins(15, 15, 15, 15)
        root.setSpacing(9)
        self.preview = EffectPreview(preview)
        root.addWidget(self.preview)
        self.loop = QPushButton(tr('循环预览'))
        self.loop.setCheckable(True)
        self.clock = QElapsedTimer()
        self.timer = QTimer(self)
        self.timer.setInterval(20)
        self.timer.timeout.connect(self._tick)
        self.loop.toggled.connect(self._play)
        self.scrub = QSlider(Qt.Horizontal)
        self.scrub.setRange(0, self.resolution)
        self.scrub.valueChanged.connect(self._preview)
        self.scrub.sliderPressed.connect(self._stop)
        self.time_label = QLabel()
        root.addWidget(_row(self.loop, self.scrub, self.time_label))
        self.channel = QComboBox()
        for name, param in self.controls.items():
            self.channel.addItem(("◆ " if name in self.spec.tracks else "") + tr(param.label), name)
        self.channel.currentIndexChanged.connect(self._switch)
        self.add = QPushButton(tr('添加关键帧'))
        self.add.clicked.connect(self._insert_here)
        self.remove = QPushButton(tr('移除'))
        self.remove.clicked.connect(self._remove)
        self.clear = QPushButton(tr('清空当前曲线'))
        self.clear.clicked.connect(self._clear)
        root.addWidget(_row(self.channel, self.add, self.remove, self.clear))
        if self.absolute:
            self.enabled = QCheckBox(tr('启用当前曲线'))
            self.enabled.toggled.connect(self._enable)
            self.live = QLabel()
            root.addWidget(_row(self.enabled, self.live))
        self.graph = TrackGraph()
        self.graph.selected.connect(self._select)
        self.graph.inserted.connect(self._insert)
        self.graph.moved.connect(self._move)
        self.graph.removed.connect(self._remove)
        root.addWidget(self.graph)
        self.position = QDoubleSpinBox()
        self.position.setDecimals(2)
        self.position.setSuffix(' ms' if self.absolute else '%')
        self.position.setRange(0, self.units)
        self.position.valueChanged.connect(lambda v: self._move(v / self.units, self.value.value()))
        self.value = QDoubleSpinBox()
        self.value.setKeyboardTracking(False)
        self.position.setKeyboardTracking(False)
        self.value.valueChanged.connect(lambda v: self._move(self.current.time, v))
        self.color = ColorButton()
        self.color.setToolTip(tr('颜色关键帧使用纯色，渐变和动态配色取当前预览的中心色。'))
        self.color.colorChanged.connect(self._set_color)
        self.mode = QComboBox()
        for name, title in INTERPOLATIONS.items():
            self.mode.addItem(tr(title), name)
        self.mode.currentIndexChanged.connect(self._mode)
        root.addWidget(_row(QLabel(tr('位置')), self.position, QLabel(tr('数值')), self.value,
                            self.color, QLabel(tr('到下一帧')), self.mode))
        self.handles = CurveHandles()
        self.handles.changed.connect(self._curve)
        root.addWidget(self.handles)
        tip = QLabel(tr('双击添加，拖动调整，右键删除。贝塞尔模式下拖动下方两个控制点。'))
        tip.setWordWrap(True)
        tip.setStyleSheet('color:#97abc1')
        root.addWidget(tip)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText(tr('确定'))
        buttons.button(QDialogButtonBox.Cancel).setText(tr('取消'))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self._switch()

    def done(self, result):
        self.timer.stop()
        super().done(result)

    @property
    def current(self):
        return self.graph.track[self.graph.index]

    def _stop(self):
        self.loop.setChecked(False)

    def _play(self, active):
        if active:
            self.clock.start()
            self.timer.start()
        else:
            self.timer.stop()

    def _tick(self):
        self.scrub.setValue(round(self.resolution * (self.clock.elapsed() % self.duration) / self.duration))

    def _preview(self):
        self.graph.cursor = self.scrub.value() / self.resolution
        elapsed = self.graph.cursor * self.duration
        self.time_label.setText(f'{elapsed:.0f} / {self.duration:.0f} ms')
        self.preview.time = self.start + min(elapsed, self.duration - .001)
        self.preview.update()
        self.graph.update()

    def _switch(self):
        self.key = self.channel.currentData()
        self.graph.colors = self.key == 'color'
        self.graph.param = self.controls[self.key]
        self.value.setVisible(not self.graph.colors)
        self.color.setVisible(self.graph.colors)
        with QSignalBlocker(self.value):
            param = self.graph.param
            self.value.setDecimals(0 if param.step == 1 else 2)
            self.value.setRange(param.low, param.high)
            self.value.setSingleStep(param.step)
            self.value.setSuffix(param.suffix)
        if self.absolute:
            with QSignalBlocker(self.enabled):
                self.enabled.setChecked(self.key not in self.spec.disabled)
        self.graph.track = self.spec.tracks.get(self.key, ())
        self._select(0 if self.graph.track else -1)

    def _select(self, index, seek=True):
        self.graph.index = index
        exists = index >= 0
        for widget in (self.position, self.remove, self.clear, self.value, self.color):
            widget.setEnabled(exists)
        self.mode.setEnabled(exists and index + 1 < len(self.graph.track))
        if exists:
            point = self.current
            if seek:
                self._stop()
                self.scrub.setValue(round(point.time * self.resolution))
            with QSignalBlocker(self.position):
                self.position.setValue(point.time * self.units)
            if self.graph.colors:
                self.color.setColor(point.value)
            else:
                with QSignalBlocker(self.value):
                    self.value.setValue(point.value)
            with QSignalBlocker(self.mode):
                self.mode.setCurrentIndex(self.mode.findData(point.mode))
            self.handles.curve = point.curve
            self.handles.update()
        self.handles.setVisible(self.mode.isEnabled() and self.mode.currentData() == 'bezier')
        self._preview()

    def _store(self, points, index, seek=True):
        self.graph.track = tuple(points)
        label = tr(self.graph.param.label)
        self.channel.setItemText(self.channel.currentIndex(), ("◆ " if points else "") + label)
        if points:
            self.spec.tracks[self.key] = self.graph.track
        else:
            self.spec.tracks.pop(self.key, None)
        self._select(index, seek)

    def _insert_here(self):
        time = self.scrub.value() / self.resolution
        if self.graph.track:
            value = sample(self.graph.track, time)
        elif self.absolute:
            value = self.defaults[self.key]
        elif self.key == 'intensity':
            value = self.spec.intensity
        else:
            value = self.spec.params.get(self.key, self.graph.param.default)
        self._insert(time, value)

    def _insert(self, time, value):
        time = round(time * self.resolution) / self.resolution if self.absolute else round(time, 4)
        points = list(self.graph.track)
        index = sum(frame.time < time for frame in points)
        if self.absolute:
            for i in (index - 1, index):
                if 0 <= i < len(points) and abs(points[i].time - time) < .5 / self.resolution:
                    self._select(i)
                    return
        if index < len(points) and points[index].time == time:
            self._select(index)
            return
        if self.graph.colors:
            value = sample(points, time) if points else hex_color(sample_color(self.spec.color, self.start + time * self.duration))
        elif self.graph.param.step == 1:
            value = round(value)
        points.insert(index, Keyframe(time, value))
        self._store(points, index)

    def _move(self, time, value):
        index = self.graph.index
        if index < 0:
            return
        points = list(self.graph.track)
        gap = 1 / self.resolution
        low = points[index - 1].time + gap if index else 0
        high = points[index + 1].time - gap if index < len(points) - 1 else 1
        time = round(max(low, min(high, time)), 9 if self.absolute else 4)
        points[index] = replace(self.current, time=time, value=self.current.value if self.graph.colors else value)
        self._store(points, index)

    def _set_color(self, value):
        self._update_current(value=hex_color(sample_color(value, self.preview.time)))

    def _mode(self):
        self._update_current(mode=self.mode.currentData())

    def _curve(self, curve):
        self._update_current(curve=curve)

    def _update_current(self, **attributes):
        points = list(self.graph.track)
        points[self.graph.index] = replace(self.current, **attributes)
        self._store(points, self.graph.index, seek=False)

    def _remove(self):
        if self.graph.index < 0:
            return
        points = list(self.graph.track)
        points.pop(self.graph.index)
        self._store(points, min(self.graph.index, len(points) - 1))

    def _clear(self):
        self._store([], -1)


class KeyframeDialog(CurveEditor):
    def __init__(self, project, cue, spec, parent=None):
        super().__init__(parent)
        self.setWindowTitle(trf('关键帧 · {name}', name=tr(spec.label())))
        self.spec = replace(spec, tracks=spec.tracks.copy())
        self.duration = project.effect_duration(cue, spec)
        self.start = cue.t
        self.controls = channels(spec.kind)
        preview = copy.copy(project)
        preview.effects = [EffectCue(cue.t, [self.spec if s is spec else s for s in cue.specs])
                           if other is cue else other for other in project.effects]
        preview.invalidate_effects()
        self._build(preview)


class AutomationDialog(CurveEditor):
    absolute = True

    def __init__(self, editor):
        super().__init__(editor)
        self.setWindowTitle(tr('全局参数自动化…'))
        project = editor.doc.project
        self.spec = copy.deepcopy(project.render.automation)
        self.start = 0.
        end = max(5000., project.media_end_ms(), project.chart.last_end + 1000.,
                  editor.position_ms + 1000., editor.doc.state.sel_t1,
                  max((c.t + project.cue_duration(c) for c in project.effects), default=0.))
        self.spec.extend(min(86400000., end))
        self.duration = self.spec.duration
        self.controls = PARAMETERS
        self.defaults = {key: param.default for key, param in PARAMETERS.items()}
        self.defaults.update(plate=project.theme.plate.alpha * 100, judge=project.render.judge_ratio * 100)
        preview = copy.copy(project)
        preview.render = replace(project.render, automation=self.spec)
        self._build(preview)
        self.scrub.setValue(round(editor.position_ms))

    def _enable(self, on):
        if on and self.key in self.spec.disabled:
            self.spec.disabled.remove(self.key)
        elif not on and self.key not in self.spec.disabled:
            self.spec.disabled.append(self.key)
        self._preview()

    def _preview(self):
        super()._preview()
        value = self.spec.values(self.preview.time).get(self.key, self.defaults[self.key])
        self.live.setText(trf('当前值：{value}', value=f'{value:.2f}{self.controls[self.key].suffix}'))

    def _clear(self):
        self.enabled.setChecked(True)
        super()._clear()
