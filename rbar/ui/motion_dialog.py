"""Draft per-section note paths. Time edits remain separate from visual changes."""
import copy
import math
from dataclasses import replace

from PySide6.QtCore import QElapsedTimer, Qt, QTimer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel,
                               QPushButton, QSlider, QVBoxLayout)

from ..i18n import tr
from ..motion import KINDS, Motion
from .keyframe_dialog import CurveHandles, EffectPreview
from .timeline import fmt_time
from .widgets import FloatSlider, _row


class MotionDialog(QDialog):
    def __init__(self, editor):
        super().__init__(editor)
        self.setWindowTitle(tr('音符运动路径…'))
        self.resize(640, 420)
        self.doc = editor.doc
        self.draft = copy.copy(self.doc.project)
        self.rs = self.draft.render = copy.deepcopy(self.doc.project.render)
        self.loading = True
        self.duration = max(5000., self.draft.media_end_ms(), self.draft.chart.last_end + 1000,
                            self.doc.state.sel_t1, editor.position_ms + 1000)
        root = QVBoxLayout(self)
        self.preview = EffectPreview(self.draft)
        root.addWidget(self.preview)
        self.scrub = QSlider(Qt.Horizontal)
        self.scrub.setRange(0, min(86400000, math.ceil(self.duration)))
        self.scrub.setValue(round(editor.position_ms))
        self.time = QLabel()
        self.clock = QElapsedTimer()
        self.timer = QTimer(self)
        self.timer.setInterval(20)
        self.timer.timeout.connect(self._tick)
        self.loop = QPushButton(tr('循环预览'))
        self.loop.setCheckable(True)
        self.loop.toggled.connect(self._play)
        self.scrub.valueChanged.connect(self._preview)
        self.scrub.sliderPressed.connect(lambda: self.loop.setChecked(False))
        root.addWidget(_row(self.loop, self.scrub, self.time))
        self.section = QComboBox()
        self.section.currentIndexChanged.connect(self._select)
        add = QPushButton(tr('为框选区间创建路径'))
        add.setEnabled(self.doc.state.has_range())
        add.clicked.connect(self._add)
        self.remove = QPushButton(tr('删除区间'))
        self.remove.clicked.connect(self._remove)
        root.addWidget(_row(self.section, add, self.remove))
        form = self.form = QFormLayout()
        root.addLayout(form)
        self.vertical = QCheckBox(tr('竖轴（全程）'))
        self.vertical.setChecked(self.rs.vertical)
        self.vertical.toggled.connect(self._change)
        self.lanes = QComboBox()
        for number in range(1, 5):
            self.lanes.addItem(str(number), number)
        self.lanes.currentIndexChanged.connect(self._change)
        form.addRow(tr('判定轨道数'), _row(self.lanes, self.vertical))
        self.source, self.target = QComboBox(), QComboBox()
        for key in self.draft.theme.active_rows():
            self.source.addItem(self.draft.theme.styles[key].name, key)
        self.source.currentIndexChanged.connect(self._routing)
        self.target.currentIndexChanged.connect(self._route)
        self.assignment = _row(self.source, QLabel('→'), self.target)
        form.addRow(tr('类型分轨'), self.assignment)
        self.kind = QComboBox()
        for key, name in KINDS.items():
            self.kind.addItem(tr(name), key)
        self.kind.currentIndexChanged.connect(self._change)
        form.addRow(tr('运动路径'), self.kind)
        self.handles = CurveHandles(spatial=True)
        self.handles.changed.connect(self._curve)
        form.addRow(self.handles)
        self.fields = {}
        for key, title, lo, hi, step, suffix in [
                ('amplitude', tr('路径幅度'), -50, 50, 1, '%'), ('cycles', tr('波浪周期'), .25, 8, .25, ''),
                ('spin', tr('旋转角度'), -1440, 1440, 1, '°'), ('left', tr('左侧速度'), .25, 4, .05, '×'),
                ('right', tr('右侧速度'), .25, 4, .05, '×')]:
            field = FloatSlider(lo, hi, getattr(self.rs.motion, key), step, 0 if step == 1 else 2, suffix)
            field.valueChanged.connect(self._change)
            form.addRow(title, field)
            self.fields[key] = field
        hint = QLabel(tr('区间路径优先于默认路径。速度按音符进入的一侧生效，不改变命中时间。'))
        hint.setWordWrap(True)
        root.addWidget(hint)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        reset = buttons.addButton(tr('恢复默认'), QDialogButtonBox.ResetRole)
        reset.clicked.connect(self._reset)
        buttons.button(QDialogButtonBox.Ok).setText(tr('确定'))
        buttons.button(QDialogButtonBox.Cancel).setText(tr('取消'))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self._sections(0)

    def _sections(self, index):
        self.section.blockSignals(True)
        self.section.clear()
        self.section.addItem(tr('默认路径'))
        for item in self.rs.motion_ranges:
            self.section.addItem(f'{fmt_time(item.start)} → {fmt_time(item.end)}')
        self.section.setCurrentIndex(index)
        self.section.blockSignals(False)
        self._select(index)

    def _select(self, index):
        self.loop.setChecked(False)
        self.loading = True
        self.current = self.rs.motion_ranges[index - 1] if index else self.rs.motion
        self.remove.setEnabled(bool(index))
        self.lanes.setCurrentIndex(self.current.lanes - 1)
        self.kind.setCurrentIndex(self.kind.findData(self.current.kind))
        for key, field in self.fields.items():
            field.setValue(getattr(self.current, key))
        self.handles.curve = self.current.curve
        self.handles.update()
        self.loading = False
        if index:
            self.scrub.setValue(math.ceil(self.current.start))
        self._change()

    def _add(self):
        a, b = self.doc.state.sel_t0, self.doc.state.sel_t1
        for i, item in enumerate(self.rs.motion_ranges, 1):
            if (a, b) == (item.start, item.end):
                self.section.setCurrentIndex(i)
                return
        self.rs.motion_ranges.append(replace(self.current, start=a, end=b, routing=self.current.routing.copy()))
        self._sections(len(self.rs.motion_ranges))

    def _remove(self):
        self.rs.motion_ranges.pop(self.section.currentIndex() - 1)
        self._sections(0)

    def _reset(self):
        i = self.section.currentIndex()
        if i:
            self.rs.motion_ranges[i - 1] = Motion(start=self.current.start, end=self.current.end)
        else:
            self.rs.motion = Motion()
        self._select(i)

    def _curve(self, curve):
        self.current.curve = self.handles.curve = curve
        self.handles.update()
        self._preview()

    def _routing(self):
        self.target.blockSignals(True)
        self.target.clear()
        self.target.addItem(tr('自动'), -1)
        for i in range(self.current.lanes):
            self.target.addItem(str(i + 1), i)
        lane = self.current.routing.get(self.source.currentData(), -1)
        self.target.setCurrentIndex(lane % self.current.lanes + 1 if lane >= 0 else 0)
        self.target.blockSignals(False)

    def _route(self):
        key, lane = self.source.currentData(), self.target.currentData()
        if lane < 0:
            self.current.routing.pop(key, None)
        else:
            self.current.routing[key] = lane
        self._preview()

    def _change(self):
        if self.loading:
            return
        self.rs.vertical = self.vertical.isChecked()
        self.preview.setFixedHeight(180 if self.rs.vertical else 92)
        self.form.labelForField(self.fields['left']).setText(tr('上侧速度') if self.rs.vertical else tr('左侧速度'))
        self.form.labelForField(self.fields['right']).setText(tr('下侧速度') if self.rs.vertical else tr('右侧速度'))
        self.current.lanes = self.lanes.currentData()
        self.form.setRowVisible(self.assignment, self.current.lanes > 1)
        self._routing()
        self.current.kind = self.kind.currentData()
        for key, field in self.fields.items():
            setattr(self.current, key, field.value())
        self.form.setRowVisible(self.fields['cycles'], self.current.kind == 'wave')
        self.form.setRowVisible(self.fields['amplitude'], self.current.kind != 'line')
        self.form.setRowVisible(self.handles, self.current.kind == 'bezier')
        self._preview()

    def _preview(self):
        self.preview.time = self.scrub.value()
        self.time.setText(fmt_time(self.preview.time))
        self.preview.update()

    def _play(self, on):
        if on:
            self.begin = self.current.start if self.current.end else self.preview.time
            self.span = self.current.end - self.begin if self.current.end else min(5000, self.duration - self.begin)
            self.clock.start()
            self.timer.start()
        else:
            self.timer.stop()

    def _tick(self):
        self.scrub.setValue(round(self.begin + self.clock.elapsed() % max(1, self.span)))

    def done(self, result):
        self.timer.stop()
        super().done(result)
