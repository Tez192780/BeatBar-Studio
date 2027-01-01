"""Manual review only: no background scans, startup prompts, or export blockers."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QLabel, QListWidget, QListWidgetItem, QMessageBox,
    QPushButton, QSpinBox, QVBoxLayout,
)

from ..core import inspector
from ..exporter import compute_range
from ..i18n import tr, trf
from .audition import AuditionButton
from .timeline import fmt_time
from .widgets import _row


def _labels():
    return {
        'duplicate': tr('完全重复的音符'), 'overlap': tr('同类音符重叠'),
        'covered': tr('同类长按覆盖'), 'close': tr('音符间隔过短'), 'gap': tr('长时间空拍'),
        'grid': tr('偏离当前网格'), 'outside': tr('超出媒体或位于空档'),
        'hold_cut': tr('导出将截断长按'), 'fx_cut': tr('导出将截断特效'),
        'stack': tr('同时生效的特效达到 6 条'), 'flash': tr('多个闪光同时生效'),
        'contrast': tr('音符与底色接近'),
    }


class InspectorDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.editor = window
        self.doc = window.doc
        self.ignored, self.disabled = set(), set()
        self.marked = set()
        self.labels = _labels()
        self.setWindowTitle(tr('谱面检查器…'))
        self.resize(600, 435)
        root = QVBoxLayout(self)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setTextFormat(Qt.PlainText)
        more = QPushButton(tr('检查阈值'))
        more.setCheckable(True)
        root.addWidget(_row(self.summary, more))
        self.close_ms, self.gap_s, self.grid_ms = QSpinBox(), QSpinBox(), QSpinBox()
        for field, value, maximum, suffix in ((self.close_ms, 60, 500, ' ms'), (self.gap_s, 4, 300, ' s'),
                                               (self.grid_ms, 25, 500, ' ms')):
            field.setRange(1, maximum)
            field.setValue(value)
            field.setSuffix(suffix)
            field.setKeyboardTracking(False)
            field.valueChanged.connect(self._scan)
        limits = _row(QLabel(tr('最短间隔')), self.close_ms, QLabel(tr('空拍')), self.gap_s,
                      QLabel(tr('网格偏差')), self.grid_ms)
        limits.hide()
        more.toggled.connect(limits.setVisible)
        root.addWidget(limits)
        self.list = QListWidget()
        self.list.itemClicked.connect(self._locate)
        self.list.itemChanged.connect(self._mark)
        self.list.currentRowChanged.connect(self._buttons)
        root.addWidget(self.list)
        self.back, self.next = QPushButton('‹'), QPushButton('›')
        self.back.clicked.connect(lambda: self._refresh(self.page - 1))
        self.next.clicked.connect(lambda: self._refresh(self.page + 1))
        self.page_number = QLabel()
        self.pager = _row(self.back, self.page_number, self.next)
        root.addWidget(self.pager)
        self.listen = AuditionButton(self, window.engine, window.settings.volume, self._excerpt, self.summary.setText)
        self.ignore = QPushButton(tr('忽略此项'))
        self.ignore.clicked.connect(lambda: self._ignore(False))
        self.disable = QPushButton(tr('忽略此类'))
        self.disable.clicked.connect(lambda: self._ignore(True))
        self.reset = QPushButton(tr('恢复已忽略项'))
        self.reset.clicked.connect(self._reset)
        root.addWidget(_row(self.listen, self.ignore, self.disable, self.reset))
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.button(QDialogButtonBox.Close).setText(tr('关闭'))
        buttons.rejected.connect(self.reject)
        self.fix = buttons.addButton(tr('移除勾选的重复音符…'), QDialogButtonBox.ActionRole)
        self.fix.clicked.connect(self._fix)
        root.addWidget(buttons)
        self._scan()

    def _scan(self):
        p = self.doc.project
        self.findings, self.unknown = inspector.inspect(
            p, compute_range(p, self.editor.engine.duration_ms), self.doc.state.snap_divisor,
            self.close_ms.value(), self.gap_s.value() * 1000, self.grid_ms.value())
        self._refresh()

    def _refresh(self, page=0):
        self.listen.stop()
        self.list.blockSignals(True)
        self.list.clear()
        remaining = [f for f in self.findings if f.rule not in self.disabled and f not in self.ignored]
        self.marked.intersection_update(remaining)
        pages = max(1, (len(remaining) + 499) // 500)
        self.page = min(page, pages - 1)
        self.pager.setVisible(pages > 1)
        self.page_number.setText(f'{self.page + 1} / {pages}')
        self.back.setEnabled(self.page > 0)
        self.next.setEnabled(self.page + 1 < pages)
        self.results = remaining[self.page * 500:(self.page + 1) * 500]
        for finding in self.results:
            text = f'{fmt_time(finding.at)}    {self.labels[finding.rule]}'
            if finding.note:
                style = self.doc.project.theme.styles.get(finding.note.type)
                text += ' · ' + (style.name if style else finding.note.type)
            if finding.ms:
                text += f'   {finding.ms:+.1f} ms' if finding.rule == 'grid' else f'   {finding.ms:.1f} ms'
            item = QListWidgetItem(text, self.list)
            if finding.rule == 'duplicate':
                item.setCheckState(Qt.Checked if finding in self.marked else Qt.Unchecked)
        self.list.blockSignals(False)
        text = trf('待复查 {n} 项，点击定位。', n=len(remaining)) if remaining else tr('没有待复查项。')
        if self.unknown:
            text += '\n' + tr('部分底色或音符颜色不固定，未检查其对比度。')
        self.summary.setText(text)
        self._buttons()

    def _buttons(self):
        for btn in (self.ignore, self.disable, self.listen):
            btn.setEnabled(self.list.currentRow() >= 0)
        self.reset.setEnabled(bool(self.ignored or self.disabled))
        self.fix.setEnabled(bool(self.marked))

    def _locate(self, item):
        self.listen.stop()
        t = self.results[self.list.row(item)].at
        self.editor.seek(t)
        self.editor.timeline.ensure_visible(t)

    def _excerpt(self):
        at = self.results[self.list.currentRow()].at
        start, end = max(0, at - 1000), at + 1500
        return start, end, self.doc.project.chart.in_range(start, end)

    def _ignore(self, by_rule):
        finding = self.results[self.list.currentRow()]
        if by_rule:
            self.disabled.add(finding.rule)
        else:
            self.ignored.add(finding)
        self._refresh(self.page)

    def _reset(self):
        self.ignored.clear()
        self.disabled.clear()
        self._refresh()

    def _mark(self, item):
        finding = self.results[self.list.row(item)]
        if item.checkState() == Qt.Checked:
            self.marked.add(finding)
        else:
            self.marked.discard(finding)
        self._buttons()

    def _fix(self):
        checked = self.marked.copy()
        count = len(self.doc.project.chart)
        message = trf('音符数：{before} → {after}。每组至少保留一个，整批可撤销。',
                      before=count, after=count - len(checked))
        if checked and QMessageBox.question(self, tr('清理重复音符'), message) == QMessageBox.Yes:
            inspector.remove_duplicates(self.doc, checked)
            self._scan()
