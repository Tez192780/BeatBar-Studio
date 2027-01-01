"""Review local onset proposals before they enter the chart or its history."""
from PySide6.QtCore import QAbstractListModel, QModelIndex, Qt, Signal
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QLabel, QListView, QListWidget, QListWidgetItem,
    QPushButton, QTabWidget, QVBoxLayout,
)

from ..audio.assist import analyze, thin
from ..core.assist import candidates
from ..i18n import tr, trf
from ..tasks import Task
from .audition import AuditionButton
from .timeline import fmt_time
from .widgets import _row


class CandidateModel(QAbstractListModel):
    changed = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.notes = []
        self.hits = {}
        self.rejected = set()

    def rowCount(self, parent=QModelIndex()):  # noqa: N802
        return 0 if parent.isValid() else len(self.notes)

    def flags(self, index):
        return super().flags(index) | Qt.ItemIsUserCheckable

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        note = self.notes[index.row()]
        if role == Qt.CheckStateRole:
            return Qt.Unchecked if note.t in self.rejected else Qt.Checked
        if role == Qt.DisplayRole:
            hit = self.hits[note.t]
            kind = tr('低频鼓点') if hit.bass else tr('音头')
            strength = tr('强') if hit.strong else tr('弱')
            return f'{fmt_time(note.t)}     {kind} · {strength}'

    def setData(self, index, value, role=Qt.EditRole):  # noqa: N802
        if role != Qt.CheckStateRole or not index.isValid():
            return False
        t = self.notes[index.row()].t
        if Qt.CheckState(value) == Qt.Checked:
            self.rejected.discard(t)
        else:
            self.rejected.add(t)
        self.dataChanged.emit(index, index, [role])
        self.changed.emit()
        return True

    def replace(self, notes):
        self.beginResetModel()
        self.notes = notes
        self.endResetModel()
        self.changed.emit()

    def choose_all(self, checked):
        times = {n.t for n in self.notes}
        if checked:
            self.rejected.difference_update(times)
        else:
            self.rejected.update(times)
        self.replace(self.notes)


class AssistDialog(QDialog):
    def __init__(self, editor, inputs):
        super().__init__(editor)
        self.editor = editor
        self.attacks, self.notes, self.drifts = [], [], []
        self.start = inputs[0][4]
        self.setWindowTitle(tr('辅助制谱…'))
        self.resize(550, 430)
        root = QVBoxLayout(self)
        self.summary = QLabel(tr('正在分析音头…'))
        self.summary.setTextFormat(Qt.PlainText)
        self.summary.setWordWrap(True)
        root.addWidget(self.summary)
        self.tabs = QTabWidget()
        self.model = CandidateModel(self)
        self.list = QListView()
        self.list.setUniformItemSizes(True)
        self.list.setModel(self.model)
        self.list.clicked.connect(lambda i: self._locate(self.model.notes[i.row()].t))
        self.filter = QComboBox()
        for label, key in [(tr('全部音头'), 'all'), (tr('低频鼓点'), 'bass'), (tr('仅强音'), 'strong')]:
            self.filter.addItem(label, key)
        self.density = QComboBox()
        for label, interval in [(tr('稀疏'), 400), (tr('适中'), 210), (tr('密集'), 100), (tr('全部音头'), 60)]:
            self.density.addItem(label, interval)
        self.density.setCurrentIndex(1)
        self.type = QComboBox()
        theme = editor.doc.project.theme
        for key in theme.active_rows():
            self.type.addItem(theme.styles[key].name, key)
        self.type.setCurrentIndex(min(max(0, editor.doc.state.current_lane), self.type.count() - 1))
        for combo in (self.filter, self.density, self.type):
            combo.currentIndexChanged.connect(self._filter)
        self.controls = _row(self.filter, self.density, self.type)
        root.addWidget(self.controls)
        self.review = QListWidget()
        self.review.itemClicked.connect(lambda it: self._locate(it.data(Qt.UserRole)))
        self.review.itemChanged.connect(self._update)
        self.tabs.addTab(self.list, tr('候选音符'))
        self.tabs.addTab(self.review, tr('BPM 漂移与段落'))
        root.addWidget(self.tabs)
        self.all = QPushButton(tr('全选'))
        self.none = QPushButton(tr('全部取消'))
        self.all.clicked.connect(lambda: self.model.choose_all(True))
        self.none.clicked.connect(lambda: self.model.choose_all(False))
        self.listen = AuditionButton(self, editor.engine, editor.settings.volume, self._excerpt, self.summary.setText)
        root.addWidget(_row(self.all, self.none, self.listen))
        self.tip = QLabel()
        self.tip.setWordWrap(True)
        self.tip.setStyleSheet('color:#9fbed2;')
        root.addWidget(self.tip)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.ok = buttons.button(QDialogButtonBox.Ok)
        self.ok.setText(tr('应用勾选项'))
        buttons.button(QDialogButtonBox.Cancel).setText(tr('取消'))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self.tabs.currentChanged.connect(self._tab)
        self.model.changed.connect(self._update)
        self._tab(0)
        self.ok.setEnabled(False)
        self.listen.setEnabled(False)
        self.all.setEnabled(False)
        self.none.setEnabled(False)
        self.tabs.setEnabled(False)
        self.controls.setEnabled(False)
        self.task = Task(analyze, inputs, parent=self, cancellable=True)
        self.task.done.connect(self._ready)
        self.task.failed.connect(self._failed)
        self.task.start()

    def _tab(self, index):
        self.listen.stop()
        for widget in (self.controls, self.all, self.none):
            widget.setVisible(index == 0)
        self.tip.setText(tr('点击定位，取消勾选即可排除。虚线音符仅为预览。') if not index else
                         tr('漂移为估计值。仅勾选的区间会改变 BPM，已有音符不移动。'))

    def _failed(self, error):
        self.task = None
        self.summary.setText(error.splitlines()[0])

    def _ready(self, result):
        self.task = None
        self.attacks, drifts, sections = result
        self.model.hits = {h.t: h for h in self.attacks}
        self.review.blockSignals(True)
        for drift in drifts:
            label = (f'{fmt_time(drift.start)} → {fmt_time(drift.end)}     '
                     f'{drift.current:g} → {drift.suggested:g} BPM')
            item = QListWidgetItem(label, self.review)
            item.setData(Qt.UserRole, drift.start)
            item.setData(Qt.UserRole + 1, drift)
            item.setCheckState(Qt.Unchecked)
        for t in sections:
            item = QListWidgetItem(fmt_time(t) + '   ' + tr('停顿后重新起拍'), self.review)
            item.setData(Qt.UserRole, t)
        if not self.review.count():
            item = QListWidgetItem(tr('未发现明显漂移或长停顿。'), self.review)
            item.setFlags(Qt.NoItemFlags)
        self.review.blockSignals(False)
        self.all.setEnabled(True)
        self.none.setEnabled(True)
        self.tabs.setEnabled(True)
        self.controls.setEnabled(True)
        self._filter()
        if self.notes:
            self._locate(self.notes[0].t)

    def _filter(self):
        hits = thin(self.attacks, self.filter.currentData(), self.density.currentData())
        self.model.replace(candidates(self.editor.doc.project, hits, self.type.currentData()))

    def _update(self):
        self.listen.stop()
        self.notes = [n for n in self.model.notes if n.t not in self.model.rejected]
        items = (self.review.item(i) for i in range(self.review.count()))
        self.drifts = [it.data(Qt.UserRole + 1) for it in items if it.checkState() == Qt.Checked]
        self.editor.timeline.set_candidates(self.notes)
        self.summary.setText(trf('将添加 {n}/{total} 个候选音符，调整 {m} 个 BPM 区间。',
                                 n=len(self.notes), total=len(self.model.notes), m=len(self.drifts)))
        self.ok.setEnabled(bool(self.notes or self.drifts))
        self.listen.setEnabled(bool(self.attacks))

    def _locate(self, t):
        self.listen.stop()
        self.start = t
        self.editor.seek(t)
        self.editor.timeline.ensure_visible(t)

    def _excerpt(self):
        return max(0., self.start - 500), self.start + 7500, self.notes

    def done(self, code):
        if self.task:
            self.task.cancel()
        self.editor.timeline.set_candidates([])
        super().done(code)
