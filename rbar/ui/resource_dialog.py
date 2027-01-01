"""On-demand media inspection. Draft mappings never change a project until validated."""
import os
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QHeaderView, QLabel,
                               QMessageBox, QProgressDialog, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout)

from ..i18n import tr, trf
from ..model import PROJECT_EXT
from ..services import resources
from ..tasks import Task
from .widgets import _row


def run_modal(parent, title, work, *, report=False):
    progress = QProgressDialog(title, tr('取消'), 0, 100 if report else 0, parent)
    progress.setAutoReset(False)
    progress.setAutoClose(False)
    progress.setMinimumDuration(0)
    result, errors = [], []
    def execute(is_cancelled):
        if report:
            return work(is_cancelled=is_cancelled, progress=task.progress.emit)
        return work(is_cancelled=is_cancelled)

    task = Task(execute, parent=parent, cancellable=True)
    if report:
        task.progress.connect(progress.setValue)
    task.done.connect(result.append)
    task.failed.connect(errors.append)
    task.done.connect(progress.accept)
    task.failed.connect(progress.reject)
    progress.canceled.connect(task.cancel)
    task.start()
    progress.exec()
    if not result and not errors:
        task.cancel()
    progress.deleteLater()
    if errors:
        QMessageBox.warning(parent, title, errors[0].split('\n\nTraceback')[0])
    return result[0] if result else None


class ResourceDialog(QDialog):
    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor
        self.setWindowTitle(tr('工程资源与打包…'))
        self.resize(850, 440)
        root = QVBoxLayout(self)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)
        root.addWidget(self.status)
        self.table = QTableWidget(0, 5)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setHorizontalHeaderLabels([tr('素材'), tr('状态'), tr('片段数'), 'MiB', tr('替换为')])
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(4, QHeaderView.Stretch)
        root.addWidget(self.table, 1)
        scan = QPushButton(tr('匹配缺失目录…'))
        scan.clicked.connect(self._scan)
        choose = QPushButton(tr('选择替换文件…'))
        choose.clicked.connect(self._pick)
        self.apply = QPushButton(tr('应用关联'))
        self.apply.clicked.connect(self._apply)
        root.addWidget(_row(scan, choose, self.apply))
        self.history = QCheckBox(tr('打包时包含撤销历史及历史引用的旧素材'))
        root.addWidget(self.history)
        snapshot = QPushButton(tr('另存快照…'))
        snapshot.clicked.connect(self._snapshot)
        self.pack = QPushButton(tr('打包到新文件夹…'))
        self.pack.clicked.connect(self._package)
        close = QPushButton(tr('关闭'))
        close.clicked.connect(self.reject)
        root.addWidget(_row(snapshot, self.pack, close))
        self._refresh()

    def _refresh(self):
        project, session = self.editor.doc.project, self.editor.media
        self.groups = resources.groups(project)
        self.boxes, self.missing = {}, []
        self.table.setRowCount(0)
        for path, clips in self.groups.items():
            row = self.table.rowCount()
            self.table.insertRow(row)
            try:
                size = f'{os.path.getsize(path)/1048576:.1f}'
                if any(c.kind == 'video' for c in clips) and path not in session.films:
                    state = tr('视频不可用')
                elif any(c.kind == 'audio' for c in clips) and path not in session.sources:
                    state = tr('音频不可用')
                else:
                    state = tr('已加载')
            except OSError:
                state, size = tr('文件缺失'), '—'
            if state != tr('已加载'):
                self.missing.append(path)
            for i, text in enumerate((os.path.basename(path) or '—', state, str(len(clips)), size)):
                item = QTableWidgetItem(text)
                item.setToolTip(path)
                self.table.setItem(row, i, item)
            box = QComboBox()
            box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            box.addItem('—', '')
            box.currentIndexChanged.connect(self._changed)
            self.table.setCellWidget(row, 4, box)
            self.boxes[path] = box
        images = resources.skin_images(project.theme)
        self.status.setText(trf('媒体 {n} 个 · 待检查 {m} 个 · 皮肤图片 {k} 张，随工程嵌入。',
                                 n=len(self.groups), m=len(self.missing), k=len(images)))
        self._changed()

    def _changed(self):
        pending = any(box.currentData() for box in self.boxes.values())
        self.apply.setEnabled(pending)
        self.pack.setEnabled(not pending)

    def _offer(self, path, matches):
        box = self.boxes[path]
        box.setItemText(0, '—')
        while box.count() > 1:
            box.removeItem(1)
        for choice in matches:
            box.addItem(choice, choice)
            box.setItemData(box.count() - 1, choice, Qt.ToolTipRole)
        if len(matches) == 1:
            box.setCurrentIndex(1)
        elif matches:
            box.setItemText(0, trf('{n} 个匹配，请选择', n=len(matches)))

    def _scan(self):
        folder = QFileDialog.getExistingDirectory(self, tr('匹配缺失目录…'))
        if folder:
            paths = list(self.missing)
            result = run_modal(self, tr('匹配缺失目录…'),
                               lambda is_cancelled: resources.find_matches(folder, paths, is_cancelled=is_cancelled))
            for path, matches in (result or {}).items():
                self._offer(path, matches)

    def _pick(self):
        row = self.table.currentRow()
        if row < 0:
            self.status.setText(tr('请先选择一行素材。'))
            return
        path, _ = QFileDialog.getOpenFileName(self, tr('选择替换文件…'))
        if path:
            self._offer(list(self.groups)[row], [path])

    def _apply(self):
        mapping = {p: box.currentData() for p, box in self.boxes.items() if box.currentData()}
        needs = {}
        for path, new in mapping.items():
            req = needs.setdefault(new, {})
            for c in self.groups[path]:
                req[c.kind] = max(req.get(c.kind, 0), c.source_end_ms())
        ff = self.editor.settings.ffmpeg
        result = run_modal(self, tr('验证素材…'), lambda is_cancelled: resources.validate(
            needs, ff, is_cancelled=is_cancelled))
        if not result:
            return
        decoded, short = result
        if short and QMessageBox.question(self, tr('素材长度不足'), '\n'.join(short) + '\n' +
                                          tr('部分切片可能被截断，仍要关联吗？'),
                                          QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        for path, res in decoded.items():
            self.editor.media.remember(path, res, ff)
        resources.relink(self.editor.doc, mapping)
        self.editor._rebuild_media()
        self._refresh()

    def _snapshot(self):
        folder = QFileDialog.getExistingDirectory(self, tr('另存快照…'))
        if folder:
            project = self.editor.doc.project
            path = Path(folder) / (resources.unique_name(project) + PROJECT_EXT)
            try:
                project.save(str(path), update_path=False)
                self.status.setText(str(path))
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, tr('保存失败'), str(exc))

    def _package(self):
        project = self.editor.doc.project
        try:
            data, files = resources.bundle_data(project, self.history.isChecked())
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, tr('打包到新文件夹…'), str(exc))
            return
        folder = QFileDialog.getExistingDirectory(self, tr('打包到新文件夹…'))
        if not folder:
            return
        name = resources.unique_name(project)
        if self.history.isChecked():
            extra = [str(p) for p in files if p not in {Path(k).resolve() for k in self.groups}]
            if extra and QMessageBox.question(self, tr('包含历史素材'), '\n'.join(extra) + '\n' +
                                              tr('确认一起复制这些旧素材？'), QMessageBox.Yes | QMessageBox.No,
                                              QMessageBox.No) != QMessageBox.Yes:
                return
        path = run_modal(self, tr('打包到新文件夹…'), lambda **kw: resources.package(
            folder, name, data, files, **kw), report=True)
        if path:
            self.status.setText(path)
            self.editor._open_folder(path)
