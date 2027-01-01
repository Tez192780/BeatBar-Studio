"""Preview and commit one batch of timestamped effects from an editor selection."""
from __future__ import annotations

from pathlib import Path
from PySide6.QtCore import QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog, QFormLayout,
    QLabel, QMessageBox, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)
from ..core.effect_rules import Rule, TooManyEffects, generate, load_group, presets
from ..core.effects import copy_selected
from ..i18n import tr, trf
from ..services.extensions import library
from ..model import EFFECT_KINDS, EffectCue, EffectSpec
from .widgets import _row


class CueStrip(QWidget):
    def __init__(self):
        super().__init__()
        self.cues = []
        self.start = 0
        self.end = 1
        self.setFixedHeight(36)

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.fillRect(self.rect(), QColor('#10151c'))
            p.setPen(QColor('#344557'))
            for i in range(9):
                x = round(6 + (self.width() - 12) * i / 8)
                p.drawLine(x, 3, x, self.height() - 4)
            span = max(1, self.end - self.start)
            for cue in self.cues:
                x = round(6 + (self.width() - 12) * (cue.t - self.start) / span)
                p.fillRect(x - 1, 8, 3, self.height() - 16, QColor('#66d6ff'))


class EffectBatchDialog(QDialog):
    def __init__(self, doc, position, parent=None):
        super().__init__(parent)
        self.doc = doc
        self.position = position
        self.added = []
        self.custom = None
        self.groups = presets()
        self.groups.update(library('effects'))
        state = doc.state
        self.setWindowTitle(tr('批量添加特效'))
        self.setMinimumWidth(475)
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)
        form = QFormLayout()
        form.setVerticalSpacing(10)
        self.form = form
        root.addLayout(form)
        self.source = QComboBox()
        if state.selected_effect >= 0:
            self.source.addItem(tr('选中的特效'), 'selected')
        for name in self.groups:
            self.source.addItem(trf('组合 · {name}', name=tr(name)), name)
        for key, title in EFFECT_KINDS.items():
            self.source.addItem(tr(title), key)
        load = QPushButton(tr('载入预设…'))
        load.clicked.connect(self._load)
        form.addRow(tr('特效'), _row(self.source, load))
        self.description = QLabel()
        self.description.setStyleSheet('color:#9cb6cc;')
        self.description.setWordWrap(True)
        form.addRow('', self.description)
        self.mode = QComboBox()
        for key, title in [('once', tr('在播放头插入')), ('beat', tr('按节拍')), ('note', tr('音符命中')),
                           ('selected', tr('选中音符命中')), ('range', tr('持续整个区间')),
                           ('hold', tr('长条持续期间')), ('dense', tr('密集连打区间'))]:
            self.mode.addItem(title, key)
        if doc.selection:
            self.mode.setCurrentIndex(self.mode.findData('selected'))
        elif state.has_range():
            self.mode.setCurrentIndex(self.mode.findData('beat'))
        form.addRow(tr('触发方式'), self.mode)
        self.start, self.end = QDoubleSpinBox(), QDoubleSpinBox()
        for field in (self.start, self.end):
            field.setDecimals(3)
            field.setRange(0, 86400)
            field.setSuffix(' s')
            field.setSingleStep(.1)
        self.range_row = _row(self.start, QLabel('→'), self.end)
        form.addRow(tr('起点 / 终点'), self.range_row)
        selection = QPushButton(tr('用当前框选'))
        selection.setEnabled(state.has_range())
        selection.clicked.connect(lambda: self._range(state.sel_t0, state.sel_t1))
        loop = QPushButton(tr('用循环区间'))
        loop.setEnabled(state.loop_b > state.loop_a)
        loop.clicked.connect(lambda: self._range(state.loop_a, state.loop_b))
        all_time = QPushButton(tr('整首'))
        all_time.clicked.connect(self._all)
        self.shortcuts = _row(selection, loop, all_time)
        form.addRow('', self.shortcuts)
        if state.has_range():
            self._range(state.sel_t0, state.sel_t1)
        else:
            self._all()
        self.interval = QDoubleSpinBox()
        self.interval.setDecimals(4)
        self.interval.setRange(.0625, 512)
        self.interval.setSingleStep(.25)
        self.interval.setValue(4)
        self.interval.setSuffix(tr(' 拍'))
        form.addRow(tr('间隔'), self.interval)
        self.notes = QComboBox()
        self.notes.addItem(tr('全部音符'), '')
        for key in doc.project.theme.active_rows():
            self.notes.addItem(doc.project.theme.styles[key].name, key)
        form.addRow(tr('音符类型'), self.notes)
        self.threshold = QSpinBox()
        self.threshold.setRange(2, 100)
        self.threshold.setValue(5)
        form.addRow(tr('每秒至少命中'), self.threshold)
        self.release = QCheckBox(tr('长条结束时追加判定点扩散'))
        self.release.setChecked(True)
        form.addRow('', self.release)
        self.offset = QSpinBox()
        self.offset.setRange(-20000, 20000)
        self.offset.setSuffix(' ms')
        self.offset.setSingleStep(10)
        form.addRow(tr('触发偏移'), self.offset)
        self.skip = QCheckBox(tr('跳过同一时刻已存在的同类特效'))
        self.skip.setChecked(True)
        form.addRow('', self.skip)
        self.strip = CueStrip()
        root.addWidget(self.strip)
        self.summary = QLabel()
        self.summary.setStyleSheet('color:#8bd0ff;')
        root.addWidget(self.summary)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.ok = buttons.button(QDialogButtonBox.Ok)
        self.ok.setText(tr('添加'))
        buttons.button(QDialogButtonBox.Cancel).setText(tr('取消'))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._update)
        for field in (self.start, self.end, self.interval, self.threshold, self.offset):
            field.valueChanged.connect(self._schedule)
        for combo in (self.mode, self.source, self.notes):
            combo.currentIndexChanged.connect(self._update)
        self.release.toggled.connect(self._update)
        self.skip.toggled.connect(self._update)
        self._update()

    def _range(self, start, end):
        self.start.setValue(start / 1000)
        self.end.setValue(end / 1000)

    def _all(self):
        project = self.doc.project
        end = max(project.media_end_ms(), project.chart.bounds()[1] + 1 if len(project.chart) else 0)
        self._range(0, max(1, round(end)) if end else 8000)

    def _schedule(self):
        self.ok.setEnabled(False)
        self.timer.start(100)

    def _load(self):
        path, _ = QFileDialog.getOpenFileName(self, tr('载入预设…'), '', 'BeatBar-Studio (*.rbarfx)')
        if not path:
            return
        try:
            self.custom = load_group(path)
        except (OSError, KeyError, TypeError, ValueError, OverflowError):
            QMessageBox.warning(self, tr('载入预设…'), tr('无效的特效预设'))
            return
        index = self.source.findData('file')
        if index < 0:
            self.source.addItem(Path(path).stem, 'file')
            index = self.source.count() - 1
        self.source.setItemText(index, Path(path).stem)
        self.source.setCurrentIndex(index)
        self._update()

    def _template(self):
        key = self.source.currentData()
        if key == 'file':
            return self.custom
        if key == 'selected':
            cues = [EffectCue.from_dict(item) for item in copy_selected(self.doc)]
            if cues:
                origin = cues[0].t
                for cue in cues:
                    cue.t -= origin
            return cues
        if key in self.groups:
            return self.groups[key]
        return [EffectCue(0, [EffectSpec.from_dict({'kind': key})])]

    def _update(self):
        self.timer.stop()
        mode = self.mode.currentData()
        for field in (self.range_row, self.shortcuts):
            self.form.setRowVisible(field, mode != 'once')
        self.form.setRowVisible(self.interval, mode == 'beat')
        self.form.setRowVisible(self.notes, mode in ('note', 'selected', 'hold', 'dense'))
        self.form.setRowVisible(self.release, mode == 'hold')
        self.form.setRowVisible(self.threshold, mode == 'dense')
        template = self._template()
        labels = [tr(spec.label()) for cue in template for spec in cue.specs]
        self.description.setText(' + '.join(labels[:6]) + (' …' if len(labels) > 6 else ''))
        start, end = self.start.value() * 1000, self.end.value() * 1000
        if mode == 'once':
            start = self.position
            end = start + max((cue.t + cue.dur_ms for cue in template), default=1)
        rule = Rule(mode, start, end, self.interval.value(), self.offset.value(), self.notes.currentData(),
                    self.threshold.value(), self.skip.isChecked(), self.release.isChecked())
        try:
            self.added = generate(self.doc.project, rule, template, self.doc.selection)
            count = sum(len(cue.specs) for cue in self.added)
            text = trf('将添加 {cues} 个特效点，共 {count} 条特效', cues=len(self.added), count=count)
            if not count:
                text = tr('没有可添加的特效，请检查区间、筛选条件或重复项。')
        except TooManyEffects:
            self.added = []
            text = tr('超过 20000 条特效，请缩短区间或增大间隔。')
        self.strip.start = min(start, self.added[0].t) if self.added else start
        self.strip.end = max(end, self.added[-1].t) if self.added else end
        self.strip.cues = self.added
        self.strip.update()
        self.summary.setText(text)
        self.ok.setEnabled(bool(self.added))
