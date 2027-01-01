"""Preview and manage data-only resource packs without modifying built-in assets."""
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QFileDialog, QInputDialog, QLabel, QListWidget,
                               QMessageBox, QPushButton, QSlider, QVBoxLayout)

from ..core import patterns
from ..demo import make_demo_project
from ..i18n import tr, trf
from ..model import Project
from ..render import BarRenderer
from ..services import extensions
from ..storage import write_json
from .keyframe_dialog import EffectPreview
from .widgets import _row


class ExtensionDialog(QDialog):
    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor
        self.setWindowTitle(tr('资源扩展包…'))
        self.resize(630, 480)
        self.pending = None
        root = QVBoxLayout(self)
        self.packs = QComboBox()
        self.packs.currentIndexChanged.connect(self._select)
        load = QPushButton(tr('导入扩展包…'))
        load.clicked.connect(self._open)
        create = QPushButton(tr('制作扩展包…'))
        create.clicked.connect(self._create)
        root.addWidget(_row(self.packs, load, create))
        self.author = QLabel()
        self.author.setTextFormat(Qt.PlainText)
        self.author.setWordWrap(True)
        root.addWidget(self.author)
        self.list = QListWidget()
        self.list.currentRowChanged.connect(self._preview)
        root.addWidget(self.list, 1)
        self.preview = EffectPreview(Project())
        self.slider = QSlider(Qt.Horizontal)
        self.slider.valueChanged.connect(self._seek)
        root.addWidget(self.preview)
        root.addWidget(self.slider)
        self.info = QLabel()
        self.info.setWordWrap(True)
        self.info.setTextFormat(Qt.PlainText)
        root.addWidget(self.info)
        self.toggle = QPushButton()
        self.toggle.clicked.connect(self._toggle)
        self.remove = QPushButton(tr('移除'))
        self.remove.clicked.connect(self._remove)
        self.use = QPushButton(tr('应用样式'))
        self.use.clicked.connect(self._apply)
        close = QPushButton(tr('关闭'))
        close.clicked.connect(self.reject)
        root.addWidget(_row(self.toggle, self.remove, self.use, close))
        self._refresh()

    def _refresh(self, name=None):
        self.catalog = list(extensions.installed())
        if self.pending:
            self.catalog.insert(0, self.pending)
        self.packs.blockSignals(True)
        self.packs.clear()
        for pack in self.catalog:
            prefix = '＋ ' if pack is self.pending else ('● ' if pack.enabled else '○ ')
            self.packs.addItem(prefix + pack.name)
        index = next((i for i, p in enumerate(self.catalog) if p.name == name), 0)
        self.packs.setCurrentIndex(index)
        self.packs.blockSignals(False)
        self._select(self.packs.currentIndex())

    def _select(self, index):
        self.list.clear()
        self.pack = self.catalog[index] if index >= 0 else None
        pack = self.pack
        for widget in (self.preview, self.slider, self.toggle, self.remove, self.use, self.list):
            widget.setVisible(pack is not None)
        if not pack:
            self.author.setText(tr('尚未安装扩展包。'))
            self.info.setText(tr('可从样式包、特效预设和节奏模式制作扩展包。'))
            return
        self.author.setText(trf('作者：{name} · 资源格式 v1 · 共 {n} 项', name=pack.author or '—', n=len(pack.items)))
        if pack is self.pending:
            self.toggle.setText(tr('替换同名扩展包') if pack.path.exists() else tr('安装'))
        else:
            self.toggle.setText(tr('禁用') if pack.enabled else tr('启用'))
        self.remove.setEnabled(pack is not self.pending)
        self.list.addItems([item['name'] for item in pack.items])
        self.list.setCurrentRow(0)

    def _preview(self, row):
        if row < 0:
            return
        item = self.pack.items[row]
        kind = extensions.KINDS[item['data']['app']]
        self.use.setVisible(kind == 'style')
        self.use.setEnabled(self.pack is not self.pending and self.pack.enabled)
        demo = make_demo_project(bars=3)
        try:
            data = extensions.decode(item)
            if kind == 'style':
                demo.theme, demo.render = data
                keys = demo.theme.active_rows()
                for i, note in enumerate(demo.chart.notes):
                    note.type, note.lane = keys[i % len(keys)], i % len(keys)
                duration = 4000
                message = tr('应用样式只修改外观，可一步撤销。')
            elif kind == 'effects':
                demo.effects = data
                demo.sort_effects()
                duration = max(c.t + demo.cue_duration(c) for c in data)
                message = tr('启用后可在「批量添加特效」中选择此组合。')
            else:
                demo = Project()
                placement = patterns.place(demo, data, 0)
                demo.chart.add_many(placement.notes)
                demo.effects = placement.cues
                demo.sort_effects()
                duration = placement.end
                message = tr('启用后可在「节奏模式库」中选择此模式。')
            self.preview.renderer = BarRenderer(demo)
            self.slider.setRange(0, max(1, round(min(duration, 86400000))))
            self.slider.setValue(round(self.slider.maximum() * .2))
            self._seek(self.slider.value())
            self.info.setText(message)
        except extensions.ERRORS as exc:
            self.preview.renderer = BarRenderer(Project())
            self.preview.update()
            self.info.setText(str(exc))
            self.use.setEnabled(False)

    def _seek(self, ms):
        self.preview.time = ms
        self.preview.update()

    def _open(self):
        file, _ = QFileDialog.getOpenFileName(self, tr('导入扩展包…'), '', 'BeatBar (*.rbarpack)')
        if file:
            try:
                self.pending = extensions.load(file)
                self._refresh()
            except extensions.ERRORS as exc:
                QMessageBox.warning(self, tr('无效的资源扩展包'), str(exc))

    def _create(self):
        files, _ = QFileDialog.getOpenFileNames(self, tr('选择资源文件'), '',
                                                 'BeatBar (*.rbarstyle *.rbarfx *.rbarpattern)')
        if not files:
            return
        name, ok = QInputDialog.getText(self, tr('制作扩展包…'), tr('名称'))
        if not ok or not name.strip():
            return
        author, ok = QInputDialog.getText(self, tr('制作扩展包…'), tr('作者'))
        if not ok:
            return
        try:
            pack = extensions.create(name, author, files)
            dialog = QFileDialog(self, tr('制作扩展包…'), str(Path(files[0]).parent), 'BeatBar (*.rbarpack)')
            dialog.setAcceptMode(QFileDialog.AcceptSave)
            dialog.setDefaultSuffix('rbarpack')
            if dialog.exec():
                write_json(dialog.selectedFiles()[0], pack.data(), indent=None)
                self.pending = pack
                self._refresh()
        except extensions.ERRORS as exc:
            QMessageBox.warning(self, tr('制作扩展包…'), str(exc))

    def _toggle(self):
        pack = self.pack
        if pack is self.pending and pack.path.exists() and QMessageBox.question(
                self, tr('替换同名扩展包'), tr('确认替换已安装的同名扩展包？'),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        if pack is not self.pending:
            pack.enabled = not pack.enabled
        try:
            pack.install()
            self.pending = None
        except OSError as exc:
            QMessageBox.warning(self, tr('资源扩展包…'), str(exc))
        self._refresh(pack.name)

    def _remove(self):
        if QMessageBox.question(self, tr('移除'), tr('移除本机扩展包？已应用的内容不受影响。'),
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
            try:
                self.pack.remove()
            except OSError as exc:
                QMessageBox.warning(self, tr('移除'), str(exc))
            self._refresh()

    def _apply(self):
        item = self.pack.items[self.list.currentRow()]
        doc = self.editor.doc
        theme, render = extensions.decode(item, doc.project)
        before = doc.snapshot(include_theme=True, include_render=True)
        doc.project.theme, doc.project.render = theme, render
        doc.commit_external('导入样式包', before)
        self.accept()
