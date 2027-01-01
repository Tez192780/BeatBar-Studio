"""On-demand pattern browser. Audition uses a short, private mix, not the editor transport."""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QPainter
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog,
    QFormLayout, QLabel, QMenu, QMessageBox, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from ..audio import AudioEngine
from ..core import patterns
from ..i18n import tr, trf
from ..settings import _config_dir
from .widgets import _row

FILTER = 'BeatBar-Studio (*.rbarpattern)'


def _folder():
    return Path(_config_dir()) / 'patterns'


def _save(parent, pattern, name=''):
    try:
        folder = _folder()
        folder.mkdir(parents=True, exist_ok=True)
        dialog = QFileDialog(parent, tr('保存为节奏模式…'), str(folder), FILTER)
        dialog.setAcceptMode(QFileDialog.AcceptSave)
        dialog.setDefaultSuffix('rbarpattern')
        if name:
            dialog.selectFile(name + '.rbarpattern')
        if not dialog.exec():
            return None
        path = Path(dialog.selectedFiles()[0])
        patterns.save(path, pattern)
        return path
    except patterns.PatternLimit:
        QMessageBox.warning(parent, tr('节奏模式库…'), tr('模式过大，请缩短区间或减少重复次数。'))
    except (OSError, ValueError) as exc:
        QMessageBox.warning(parent, tr('保存为节奏模式…'), str(exc))


def save_range(parent, doc):
    state = doc.state
    if not state.has_range():
        return None
    try:
        pattern = patterns.capture(doc.project, state.sel_t0, state.sel_t1)
    except patterns.PatternLimit:
        QMessageBox.warning(parent, tr('节奏模式库…'), tr('模式过大，请缩短区间或减少重复次数。'))
        return None
    if not pattern.hits and not pattern.accents:
        QMessageBox.information(parent, tr('保存为节奏模式…'), tr('框选区间内没有音符或特效。'))
        return None
    return _save(parent, pattern)


class PatternStrip(QWidget):
    result = None

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.fillRect(self.rect(), QColor('#10151c'))
            result = self.result
            if not result:
                return
            scale = (self.width() - 16) / max(1, result.end - result.start)
            p.setPen(QColor('#344557'))
            for i in range(9):
                x = round(8 + (self.width() - 16) * i / 8)
                p.drawLine(x, 4, x, self.height() - 5)
            lanes = sorted({n.lane for n in result.notes})
            height = 32 / max(1, len(lanes))
            positions = {lane: round(22 + (i + .5) * height - 16) for i, lane in enumerate(lanes)}
            for note in result.notes:
                x = round(8 + (note.t - result.start) * scale)
                w = max(3, min(self.width(), round(note.dur * scale)))
                h = max(1, min(6, int(height - 1)))
                p.fillRect(x - 1, positions[note.lane] - h // 2, w, h, QColor('#64d6ff'))
            for cue in result.cues:
                x = round(8 + (cue.t - result.start) * scale)
                p.fillRect(x - 1, 43, 3, 6, QColor('#f9bf78'))


class PatternDialog(QDialog):
    def __init__(self, doc, position, engine, volume, parent=None):
        super().__init__(parent)
        self.doc, self.engine, self.volume = doc, engine, volume
        self.player = self.pattern = self.placement = None
        self.rows = doc.project.theme.active_rows()
        self.setWindowTitle(tr('节奏模式库…'))
        root = QVBoxLayout(self)
        root.setSizeConstraint(QVBoxLayout.SetFixedSize)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)
        form = QFormLayout()
        form.setVerticalSpacing(10)
        root.addLayout(form)
        self.source = QComboBox()
        self.source.setMinimumWidth(215)
        self.source.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        for name, pattern in patterns.presets(self.rows, doc.state.current_lane).items():
            self.source.addItem(tr(name), pattern)
        for path in sorted(_folder().glob('*.rbarpattern')):
            self._add_path(path)
        files = QPushButton(tr('文件'))
        menu = QMenu(files)
        menu.addAction(tr('载入模式…'), self._open)
        save = menu.addAction(tr('保存为节奏模式…'), self._save_range)
        save.setEnabled(doc.state.has_range())
        self.save_copy = menu.addAction(tr('收藏或另存为…'), self._copy)
        menu.addAction(tr('打开收藏文件夹'), self._show_folder)
        files.setMenu(menu)
        form.addRow(tr('模式'), _row(self.source, files))
        self.start = QDoubleSpinBox()
        self.start.setDecimals(3)
        self.start.setRange(0, 86400)
        self.start.setSuffix(' s')
        self.start.setSingleStep(.1)
        self.start.setValue(position / 1000)
        self.repeats = QSpinBox()
        self.repeats.setRange(1, 256)
        form.addRow(tr('起点'), _row(self.start, QLabel(tr('重复')), self.repeats))
        more = QPushButton(tr('更多选项'))
        more.setCheckable(True)
        more.setFlat(True)
        more.setStyleSheet('QPushButton { background:transparent; border:none; color:#9fbed2; }'
                           'QPushButton:hover, QPushButton:checked { color:#76d4ff; }')
        form.addRow('', more)
        self.advanced = QWidget()
        advanced = QFormLayout(self.advanced)
        advanced.setContentsMargins(0, 0, 0, 0)
        self.speed = QComboBox()
        for factor in (.5, 1., 2.):
            self.speed.addItem(f'{factor:g}×', factor)
        self.speed.setCurrentIndex(1)
        self.mirror = QCheckBox(tr('镜像类型'))
        self.reverse = QCheckBox(tr('倒序'))
        advanced.addRow(tr('速度'), _row(self.speed, self.mirror, self.reverse))
        self.original, self.target = QComboBox(), QComboBox()
        for field in (self.original, self.target):
            field.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            field.setMinimumContentsLength(10)
        for key in self.rows:
            self.target.addItem(doc.project.theme.styles[key].name, key)
        advanced.addRow(tr('音符类型'), _row(self.original, QLabel('→'), self.target))
        self.advanced.hide()
        more.toggled.connect(self.advanced.setVisible)
        root.addWidget(self.advanced)
        self.strip = PatternStrip()
        self.strip.setMinimumWidth(432)
        self.strip.setFixedHeight(56)
        root.addWidget(self.strip)
        self.summary = QLabel()
        self.summary.setTextFormat(Qt.PlainText)
        self.summary.setStyleSheet('color:#9fbed2;')
        root.addWidget(self.summary)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.ok = buttons.button(QDialogButtonBox.Ok)
        self.ok.setText(tr('插入'))
        self.ok.setDefault(True)
        buttons.button(QDialogButtonBox.Cancel).setText(tr('取消'))
        self.listen = buttons.addButton(tr('试听'), QDialogButtonBox.ActionRole)
        self.listen.setToolTip(tr('跟随原音频试听前 15 秒，点击声表示音符落点。'))
        self.listen.clicked.connect(self._listen)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._preview)
        self.source.currentIndexChanged.connect(self._select)
        self.original.currentIndexChanged.connect(self._show_mapping)
        self.target.currentIndexChanged.connect(self._map)
        for signal in (self.start.valueChanged, self.repeats.valueChanged, self.speed.currentIndexChanged,
                       self.mirror.toggled, self.reverse.toggled):
            signal.connect(self._schedule)
        self._select()

    def _add_path(self, path):
        title = ('★ ' if path.parent == _folder() else '') + path.stem
        self.source.addItem(title, path)
        self.source.setItemData(self.source.count() - 1, str(path), Qt.ToolTipRole)

    def _choose(self, path):
        if not path:
            return
        index = next((i for i in range(self.source.count()) if self.source.itemData(i) == path), -1)
        if index < 0:
            self._add_path(path)
            index = self.source.count() - 1
        if index == self.source.currentIndex():
            self._select()
        else:
            self.source.setCurrentIndex(index)

    def _open(self):
        path, _ = QFileDialog.getOpenFileName(self, tr('载入模式…'), '', FILTER)
        if path:
            self._choose(Path(path))

    def _save_range(self):
        self._choose(save_range(self, self.doc))

    def _copy(self):
        self._choose(_save(self, self.pattern, self.source.currentText().removeprefix('★ ')))

    def _show_folder(self):
        try:
            _folder().mkdir(parents=True, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(_folder())))
        except OSError as exc:
            QMessageBox.warning(self, tr('打开收藏文件夹'), str(exc))

    def _select(self):
        source = self.source.currentData()
        try:
            self.pattern = patterns.load(source) if isinstance(source, Path) else source
        except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
            self.pattern = None
        self.save_copy.setEnabled(self.pattern is not None)
        self.original.clear()
        self.mapping = {}
        for i, key in enumerate(self.pattern.keys() if self.pattern else ()):
            style = self.doc.project.theme.styles.get(key)
            self.mapping[key] = key if key in self.rows else self.rows[i % len(self.rows)]
            self.original.addItem(style.name if style else key, key)
        self.target.setEnabled(bool(self.mapping))
        self._preview()

    def _show_mapping(self):
        if self.original.currentIndex() >= 0:
            self.target.blockSignals(True)
            self.target.setCurrentIndex(self.rows.index(self.mapping[self.original.currentData()]))
            self.target.blockSignals(False)

    def _map(self):
        self.mapping[self.original.currentData()] = self.target.currentData()
        self._schedule()

    def _schedule(self):
        self._stop()
        self.ok.setEnabled(False)
        self.listen.setEnabled(False)
        self.placement = None
        self.timer.start(75)

    def _preview(self):
        self.timer.stop()
        self._stop()
        self.placement = None
        text = tr('模式文件无效或版本不受支持。')
        if self.pattern:
            try:
                self.placement = patterns.place(
                    self.doc.project, self.pattern, self.start.value() * 1000,
                    repeats=self.repeats.value(), speed=self.speed.currentData(),
                    mirror=self.mirror.isChecked(), reverse=self.reverse.isChecked(), mapping=self.mapping)
                r = self.placement
                text = trf('{beats:g} 拍 · {notes} 个音符 · {fx} 条特效 · {seconds:.2f} 秒',
                           beats=self.pattern.beats * self.repeats.value() / self.speed.currentData(),
                           notes=len(r.notes), fx=sum(len(c.specs) for c in r.cues), seconds=(r.end - r.start) / 1000)
                if r.skipped:
                    text += '\n' + trf('已跳过 {n} 个重复或空档中的元素。', n=r.skipped)
            except patterns.PatternLimit:
                text = tr('模式过大，请缩短区间或减少重复次数。')
        self.strip.result = self.placement
        self.strip.update()
        self.summary.setText(text)
        self.ok.setEnabled(bool(self.placement and (self.placement.notes or self.placement.cues)))
        self.listen.setEnabled(bool(self.placement and self.placement.notes))

    def _listen(self):
        if self.player and (self.player.playing or self.player.play_pending):
            self._stop()
            return
        if not self.player:
            self.player = AudioEngine(self)
            self.player.set_volume(self.volume)
            self.player.set_metronome(True)
            self.player.finished.connect(self._stop)
            self.player.error.connect(self._error)
        result = self.placement
        sr = self.engine.sr
        frames = max(1, round(min(15000, result.end - result.start + 100) * sr / 1000))
        samples = np.zeros((frames, 2), dtype=np.float32)
        if self.engine.samples is not None:
            first = round(result.start * sr / 1000)
            audio = self.engine.samples[first:first + frames]
            samples[:len(audio)] = audio * .6
        self.player.begin_mix('pattern', frames, sr, 0)
        self.player.set_beats(sorted({n.t - result.start for n in result.notes if n.t - result.start < 15000}))
        self.player.install_mix(samples)
        self.player.play(0)
        self.listen.setText(tr('停止'))

    def _error(self, message):
        self._stop()
        self.summary.setText(message)

    def _stop(self):
        if self.player:
            self.player.stop()
            self.listen.setText(tr('试听'))

    def done(self, code):
        self.timer.stop()
        if self.player:
            self.player.shutdown()
            self.player = None
        super().done(code)
