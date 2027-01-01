"""Optional current-chart view. All times inside this dialog are seconds."""
from __future__ import annotations

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog, QHBoxLayout, QLabel,
    QPushButton, QVBoxLayout, QWidget,
)

from ..i18n import tr, trf
from ..score.data import from_project
from ..score.profile import BIN, profile
from ..tasks import Task
from .audition import AuditionButton
from .timeline import fmt_time
from .widgets import _row


class Curve(QWidget):
    picked = Signal(float)
    margin = 42

    def __init__(self):
        super().__init__()
        self.setMinimumSize(530, 220)
        self.setCursor(Qt.CrossCursor)
        self.current = self.reference = None
        self.offset = self.target = 0.
        self.focus = (0., 0.)
        self.setMouseTracking(True)

    def _time(self, x):
        fraction = (x - self.margin) / max(1., self.width() - self.margin * 2)
        return min(1., max(0., fraction)) * self.current.duration

    def mousePressEvent(self, event):  # noqa: N802
        if self.current and event.button() == Qt.LeftButton:
            self.picked.emit(self._time(event.position().x()))

    def mouseMoveEvent(self, event):  # noqa: N802
        if self.current:
            t = self._time(event.position().x())
            i = min(int(t / BIN), len(self.current.density) - 1)
            text = trf('{time} · 密度 {raw:.2f} Hz · 有效强度 {rate:.2f} Hz', time=fmt_time(t * 1000),
                       raw=self.current.density[i], rate=self.current.effective[i])
            if self.reference and 0 <= t - self.offset < self.reference.duration:
                j = min(int((t - self.offset) / BIN), len(self.reference.effective) - 1)
                text += f'    /    {self.reference.effective[j]:.2f} Hz'
            self.setToolTip(text)

    def paintEvent(self, event):  # noqa: N802
        with QPainter(self) as p:
            p.fillRect(self.rect(), QColor('#121920'))
            if not self.current:
                return
            margin = self.margin
            w, h = self.width() - margin * 2, self.height() - 76
            scale = w / self.current.duration
            ceiling = max(2., self.target, self.current.effective.max(),
                          self.reference.effective.max() if self.reference else 0.)
            ceiling = int(np.ceil(ceiling / 2.)) * 2
            for i in range(5):
                y = 14 + round(h * i / 4)
                p.setPen(QColor('#304153'))
                p.drawLine(margin, y, margin + w, y)
                p.setPen(QColor('#a2b1c1'))
                p.drawText(9, y + 4, f'{ceiling * (4 - i) / 4:g}')
                p.drawText(QRectF(w * i / 4, h + 52, margin * 2, 22), Qt.AlignCenter,
                           fmt_time(self.current.duration * i * 250).split('.')[0])
            p.setClipRect(margin, 0, w, self.height())
            a, b = self.focus
            p.fillRect(QRectF(margin + a * scale, 8, (b - a) * scale, h + 43), QColor(82, 184, 255, 36))
            for spans, color in [(self.current.runs, '#ffad71'), (self.current.rests, '#6690ba')]:
                for a, b in spans:
                    p.fillRect(QRectF(margin + a * scale, h + 22, max(1., (b - a) * scale), 4), QColor(color))
            # Density heat and line plots share a timeline. Aggregate narrow bins by maximum.
            step = max(1, int(1 / (BIN * scale)))
            raw = self.current.density
            for i in range(0, len(raw), step):
                intensity = min(1., float(raw[i:i + step].max()) / 8.)
                color = QColor.fromHsvF(.53 * (1 - intensity), .65, .22 + .76 * intensity)
                p.fillRect(QRectF(margin + i * BIN * scale, h + 32, step * BIN * scale + .5, 15), color)
            if self.target:
                p.setPen(QPen(QColor('#ecab60'), 1, Qt.DashLine))
                y = round(14 + h * (1 - self.target / ceiling))
                p.drawLine(margin, y, margin + w, y)
            p.setRenderHint(QPainter.Antialiasing)
            for series, offset, color in [(self.reference, self.offset, '#efaa79'), (self.current, 0, '#6ae3d7')]:
                if not series:
                    continue
                path = QPainterPath()
                for i in range(0, len(series.effective), step):
                    value = float(series.effective[i:i + step].max())
                    point = QPointF(margin + (i * BIN + offset) * scale, 14 + h * (1 - value / ceiling))
                    if i:
                        path.lineTo(point)
                    else:
                        path.moveTo(point)
                p.setPen(QPen(QColor(color), 1.6))
                p.drawPath(path)


class DifficultyDialog(QDialog):
    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor
        self.task = None
        self.setWindowTitle(tr('难度曲线…'))
        self.resize(730, 425)
        root = QVBoxLayout(self)
        self.legend = QLabel(tr('青线：有效强度 · 热图：音符密度 · 橙条：连打 · 蓝条：休息'))
        self.legend.setWordWrap(True)
        root.addWidget(self.legend)
        self.plot = Curve()
        self.plot.picked.connect(self._select)
        root.addWidget(self.plot, 1)
        self.peaks = QHBoxLayout()
        self.peak_buttons = {}
        for seconds in (10, 30, 60):
            btn = QPushButton()
            btn.clicked.connect(lambda checked=False, n=seconds: self._peak(n))
            self.peak_buttons[seconds] = btn
            self.peaks.addWidget(btn)
        root.addLayout(self.peaks)
        self.summary = QLabel(tr('正在计算…'))
        self.summary.setTextFormat(Qt.PlainText)
        self.summary.setWordWrap(True)
        root.addWidget(self.summary)
        self.compare = QPushButton(tr('对比工程…'))
        self.compare.clicked.connect(self._compare)
        self.offset = QDoubleSpinBox()
        self.offset.setRange(-86400., 86400.)
        self.offset.setDecimals(2)
        self.offset.setSingleStep(.1)
        self.offset.setSuffix(' s')
        self.offset.valueChanged.connect(self._offset)
        self.other = _row(QLabel(tr('对比偏移')), self.offset)
        self.other.hide()
        self.target = QDoubleSpinBox()
        self.target.setRange(0., 8.)
        self.target.setSingleStep(.25)
        self.target.setSuffix(' Hz')
        self.target.setSpecialValueText(tr('关闭'))
        self.target.valueChanged.connect(self._target)
        self.jump = QPushButton(tr('下一处超标'))
        self.jump.clicked.connect(self._next)
        self.jump.setEnabled(False)
        root.addWidget(_row(self.compare, self.other, QLabel(tr('目标强度')), self.target, self.jump))
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.button(QDialogButtonBox.Close).setText(tr('关闭'))
        buttons.rejected.connect(self.reject)
        self.listen = AuditionButton(self, editor.engine, editor.settings.volume, self._excerpt,
                                     self.summary.setText, repeat=True)
        buttons.addButton(self.listen, QDialogButtonBox.ActionRole)
        root.addWidget(buttons)
        for widget in [self.listen, self.compare, self.target, *self.peak_buttons.values()]:
            widget.setEnabled(False)
        self._load(from_project(editor.doc.project))

    def _load(self, source):
        self.compare.setEnabled(False)
        self.task = Task(profile, source, parent=self)
        self.task.done.connect(self._ready)
        self.task.failed.connect(self._failed)
        self.task.start()

    def _failed(self, message):
        self.task = None
        self.compare.setEnabled(self.plot.current is not None)
        self.summary.setText(tr('解析失败') + ' · ' + message.splitlines()[0])

    def _ready(self, result):
        self.task = None
        self.compare.setEnabled(True)
        if self.plot.current:
            self.plot.reference = result
            self.offset.setValue(0.)
            self.other.show()
            self._describe()
        else:
            self.plot.current = result
            self.target.setEnabled(True)
            self.listen.setEnabled(True)
            for seconds, button in self.peak_buttons.items():
                a, b, hz = result.peaks[seconds]
                button.setEnabled(True)
                button.setText(trf('峰值 {n} s · {hz:.2f} Hz', n=seconds, hz=hz))
                button.setToolTip(f'{fmt_time(a * 1000)} → {fmt_time(b * 1000)}')
            self.plot.focus = result.peaks[10][:2]
            self._describe()
        self.plot.update()

    def _compare(self):
        path, _ = QFileDialog.getOpenFileName(self, tr('对比工程…'), '', 'BeatBar-Studio (*.rbarproj)')
        if path:
            self._load(path)

    def _offset(self, seconds):
        self.plot.offset = seconds
        self.plot.update()

    def _target(self, value):
        self.plot.target = value
        self.jump.setEnabled(bool(value and (self.plot.current.effective > value).any()))
        self.plot.update()

    def _next(self):
        high = self.plot.current.effective > self.plot.target
        starts = np.flatnonzero(high & ~np.r_[False, high[:-1]]) * BIN
        if len(starts):
            index = np.searchsorted(starts, self.plot.focus[0], side='right') % len(starts)
            self._select(float(starts[index]))

    def _peak(self, seconds):
        self._focus(*self.plot.current.peaks[seconds][:2])

    def _select(self, time):
        end = self.plot.current.duration
        start = max(0., min(time, end - .25))
        self._focus(start, min(end, start + 10))

    def _focus(self, a, b):
        self.listen.stop()
        self.plot.focus = (a, b)
        self.editor.seek(a * 1000)
        self.editor.timeline.ensure_visible(a * 1000)
        self.plot.update()
        self._describe()

    def _describe(self):
        a, b = self.plot.focus
        text = trf('{start} → {end} · 实际 {seconds:.2f} 秒', start=fmt_time(a * 1000),
                   end=fmt_time(b * 1000), seconds=b - a)
        if self.plot.reference:
            text += '   ' + trf('橙线：{name}', name=self.plot.reference.name)
        self.summary.setText(text)

    def _excerpt(self):
        a, b = self.plot.focus
        return a * 1000, b * 1000, self.editor.doc.project.chart.in_range(a * 1000, b * 1000)

    def done(self, code):
        if self.task:
            self.task.cancel()
        super().done(code)
