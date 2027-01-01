"""Studio side panels reuse the classic controls, including their edit and undo signals."""
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QPainter, QPolygon
from PySide6.QtWidgets import QFormLayout, QLabel, QMenu, QPushButton, QWidget

from ..i18n import tr, trf
from ..motion import KINDS
from ..theme import Theme


class SummaryButton(QPushButton):
    """Only show a secondary caption when the panel is wide enough for it."""
    def __init__(self, text):
        super().__init__(text)
        self.caption = ''
        self.title = text

    def set_caption(self, title, caption=''):
        self.title, self.caption = title, caption
        self.setToolTip(caption)
        self._fit()

    def _fit(self):
        full = self.title + '     ' + self.caption
        self.setText(full if self.caption and self.fontMetrics().horizontalAdvance(full) + 24 < self.width()
                     else self.title)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()


class Section(QPushButton):
    """A keyboard-operable disclosure with a separate, non-interactive value summary."""
    def __init__(self, title, parent, expanded=False):
        super().__init__(parent)
        self.title = title
        self.setObjectName('section')
        self.setCheckable(True)
        self.setChecked(expanded)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(34)
        self.value = QLabel(self)
        self.value.setObjectName('summary')
        self.value.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.value.setTextFormat(Qt.PlainText)
        self.toggled.connect(self.refresh)
        self.refresh()

    def refresh(self):
        self.setText('     ' + tr(self.title))
        self._align()

    def paintEvent(self, event):
        super().paintEvent(event)
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.translate(12, self.height() // 2)
            if self.isChecked():
                painter.rotate(90)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor('#68d5ce' if self.isChecked() else '#9aaabe'))
            painter.drawPolygon(QPolygon([QPoint(-2, -4), QPoint(3, 0), QPoint(-2, 4)]))

    def summary(self, text):
        self.value.setText(text)
        self.setToolTip(text)
        self._align()

    def _align(self):
        self.value.adjustSize()
        x = self.width() - self.value.width() - 10
        self.value.move(x, (self.height() - self.value.height()) // 2)
        self.value.setVisible(x > self.fontMetrics().horizontalAdvance(self.text()) + 18)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._align()


class ExtraFields:
    """Regroup rows without overriding visibility rules on individual controls."""
    def __init__(self, form, primary, title):
        self.form = form
        self.rows = []
        for i in range(form.rowCount()):
            label = form.itemAt(i, QFormLayout.LabelRole)
            field = form.itemAt(i, QFormLayout.FieldRole)
            self.rows.append((label.widget() if label else None, field.widget()))
        self.primary = primary
        parent = form.parentWidget()
        self.header = Section(title, parent)
        self.extra = QWidget(parent)
        self.more = QFormLayout(self.extra)
        self.more.setContentsMargins(0, 0, 0, 0)
        self.header.toggled.connect(self.extra.setVisible)
        self.header.hide()
        self.extra.hide()
        self.studio = False

    def switch(self, studio):
        if studio == self.studio:
            return
        self.studio = studio
        for form in (self.form, self.more):
            while form.rowCount():
                form.takeRow(0)
        for label, field in self.rows:
            form = self.more if studio and field not in self.primary else self.form
            if label:
                form.addRow(label, field)
                label.show()
            else:
                form.addRow(field)
            field.show()
        if studio:
            self.form.addRow(self.header)
            self.form.addRow(self.extra)
        self.header.setVisible(studio)
        self.extra.setVisible(studio and self.header.isChecked())


class AppearanceSections:
    def __init__(self, panel, layout, preset, judge, plate, axis, ghost):
        self.panel = p = panel
        self.layout, self.preset = layout, preset
        self.classic = [preset, p.btn_motion, p.box_seg, plate, judge, p.box_db, axis, ghost]
        self.groups = [judge, plate, axis, ghost, p.box_seg]
        self.headers = []
        for box in self.groups:
            header = Section(box.title(), layout.parentWidget(), box is judge)
            header.toggled.connect(box.setVisible)
            header.hide()
            self.headers.append(header)
        for header, field in zip(self.headers, ('judge', 'plate', 'axis', 'ghost')):
            header.setContextMenuPolicy(Qt.CustomContextMenu)
            header.customContextMenuRequested.connect(lambda pos, h=header, k=field: self._reset_menu(h, k, pos))
        self.headers[0].toggled.connect(p._apply_visibility)
        self.details = ExtraFields(judge.layout(), {p.cb_judge_mode, p.lbl_judge_credit, p.btn_idle,
            p.sl_idle_scale, p.sl_idle_alpha, p.chk_flash, p.chk_pulse, p.chk_ring}, '更多判定参数')
        self.studio = False
        p.doc.changed.connect(self._on_edit)

    def _on_edit(self, label):
        if self.panel.doc.last_changes.intersection(('theme', 'render', 'visual')):
            self.refresh()

    def _reset_menu(self, header, key, pos):
        menu = QMenu(header)
        reset = menu.addAction(tr('重置本组'))
        if menu.exec(header.mapToGlobal(pos)) == reset:
            doc = self.panel.doc
            doc.edit('重置本组', lambda: setattr(doc.project.theme, key, getattr(Theme(), key)), include_theme=True)
        menu.deleteLater()

    def switch(self, studio):
        self.studio = studio
        p = self.panel
        self.details.switch(studio)
        items = [self.preset, p.btn_motion]
        for header, group in zip(self.headers, self.groups):
            header.setVisible(studio)
            group.setVisible(not studio or header.isChecked())
            items.extend((header, group))
            if group is self.groups[0]:
                items.append(p.box_db)
        p.btn_automation.setVisible(studio)
        items.append(p.btn_automation)
        for i, widget in enumerate(items if studio else self.classic):
            self.layout.insertWidget(i, widget)
        self.layout.setSpacing(4 if studio else 8)
        if not studio:
            for group in self.groups[1:4]:
                for row in range(1, group.layout().rowCount()):
                    group.layout().setRowVisible(row, True)
        margin = 12 if studio else 8
        self.layout.setContentsMargins(margin, 8, margin, 8)
        p._apply_visibility()
        self.refresh()

    def refresh(self, *_):
        if not self.studio:
            return
        p = self.panel
        project = p.doc.project
        rs, theme = project.render, project.theme
        motion = rs.motion
        label = trf('{path} · {axis} · {n} 轨', path=tr(KINDS[motion.kind]),
                    axis=tr('竖轴') if rs.vertical else tr('横轴'), n=motion.lanes)
        if rs.motion_ranges:
            label += '  + ' + str(len(rs.motion_ranges))
        p.btn_motion.set_caption(tr('音符运动路径…'), label)
        p.btn_automation.set_caption(tr('全局参数自动化…'), (
            trf('{n} 条曲线', n=len(rs.automation.tracks)) if rs.automation.tracks else tr('未启用')))
        summaries = [p.cb_judge_mode.currentText(),
                     f'{theme.plate.alpha:.0%}' if theme.plate.mode == 'plate' else tr('关闭'),
                     tr('启用') if theme.axis.enabled else tr('关闭'), p.cb_ghost.currentText(),
                     trf('{n} 个区间', n=len(theme.segments)) if theme.segments else tr('未分段')]
        for header, text in zip(self.headers, summaries):
            header.refresh()
            header.summary(text)
        self.details.header.refresh()
        for group, enabled in zip(self.groups[1:4], (theme.plate.mode == 'plate', theme.axis.enabled,
                                                      theme.ghost.mode != 'off')):
            for row in range(1, group.layout().rowCount()):
                if group.layout().isRowVisible(row) != enabled:
                    group.layout().setRowVisible(row, enabled)
        p.list_seg.setVisible(bool(theme.segments))
