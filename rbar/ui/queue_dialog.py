"""Non-modal queue view. Closing this window does not cancel exports."""
import os

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (QDialog, QHeaderView, QLabel, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout)

from ..i18n import tr, trf
from .widgets import _row


class QueueDialog(QDialog):
    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor
        self.queue = editor.render_queue
        self.resize(760, 340)
        root = QVBoxLayout(self)
        self.table = QTableWidget(0, 4)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.currentCellChanged.connect(self._buttons)
        root.addWidget(self.table)
        self.details = QLabel()
        self.details.setTextFormat(Qt.PlainText)
        self.details.setWordWrap(True)
        self.details.setTextInteractionFlags(Qt.TextSelectableByMouse)
        root.addWidget(self.details)
        self.cancel, self.retry, self.remove, self.folder = [QPushButton() for _ in range(4)]
        self.cancel.clicked.connect(lambda: self.queue.cancel(self._current()))
        self.retry.clicked.connect(self._retry)
        self.remove.clicked.connect(self._remove)
        self.folder.clicked.connect(self._folder)
        root.addWidget(_row(self.cancel, self.retry, self.remove, self.folder))
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.refresh)
        self.queue.changed.connect(self._schedule)

    def _schedule(self):
        if self.isVisible() and not self.timer.isActive():
            self.timer.start(120)

    def showEvent(self, event):  # noqa: N802
        self.setWindowTitle(tr('渲染队列…'))
        self.table.setHorizontalHeaderLabels([tr('输出'), tr('尺寸与帧率'), tr('状态'), tr('进度')])
        for button, title in [(self.cancel, tr('取消任务')), (self.retry, tr('重试')),
                              (self.remove, tr('移除')), (self.folder, tr('打开所在文件夹'))]:
            button.setText(title)
        self.refresh()
        super().showEvent(event)

    def refresh(self):
        states = {'waiting': tr('等待中'), 'running': tr('正在导出…'), 'stopping': tr('正在取消…'),
                  'done': tr('已完成'), 'failed': tr('失败'), 'cancelled': tr('已取消')}
        self.table.setRowCount(len(self.queue.entries))
        for i, entry in enumerate(self.queue.entries):
            progress = f'{entry.percent}%'
            if entry.state == 'running' and entry.eta:
                progress += trf(' · 约 {n} 秒', n=round(entry.eta))
            for j, value in enumerate((os.path.basename(entry.output), entry.label, states[entry.state], progress)):
                if not self.table.item(i, j):
                    self.table.setItem(i, j, QTableWidgetItem())
                self.table.item(i, j).setText(value)
        if self.table.currentRow() < 0 and self.table.rowCount():
            self.table.setCurrentCell(0, 0)
        self._buttons()

    def _current(self):
        row = self.table.currentRow()
        return self.queue.entries[row] if 0 <= row < len(self.queue.entries) else None

    def _buttons(self):
        e = self._current()
        self.cancel.setEnabled(bool(e and e.state in ('waiting', 'running')))
        self.retry.setEnabled(bool(e and e.state in ('failed', 'cancelled')))
        self.remove.setEnabled(bool(e and e.state in ('failed', 'cancelled', 'done')))
        self.folder.setEnabled(bool(e))
        text = tr('从成品预览中加入任务，关闭此窗口不影响后台导出。')
        if e:
            text = e.output + ('\n' + tr(e.error) if e.error else '')
        self.details.setText(text)

    def _retry(self):
        if not self.queue.retry(self._current()):
            self.details.setText(tr('队列中已有相同输出路径，请更换文件名。'))
        self.refresh()

    def _remove(self):
        self.queue.entries.remove(self._current())
        self.refresh()

    def _folder(self):
        entry = self._current()
        self.editor._open_folder(entry.output if entry.sequence else os.path.dirname(entry.output))
