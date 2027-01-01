"""Switch presentation and dock layouts in place; never rebuild a project or its media."""
from __future__ import annotations

from PySide6.QtCore import QByteArray, QEvent, QObject, Qt, QTimer
from PySide6.QtGui import QActionGroup, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QDialog, QDockWidget, QFormLayout, QHBoxLayout, QLabel, QMenu, QPushButton,
    QSizePolicy, QToolBar, QVBoxLayout, QWidget,
)

from ..i18n import tr
from .preview import PreviewWidget
from .studio_style import STUDIO_QSS
from .timeline import fmt_time


def _line(name):
    widget = QWidget()
    widget.setObjectName(name)
    layout = QHBoxLayout(widget)
    layout.setContentsMargins(10, 5, 10, 5)
    layout.setSpacing(7)
    return widget, layout


def _button(text, slot=None):
    button = QPushButton(text)
    button.setFocusPolicy(Qt.NoFocus)
    button.setCursor(Qt.PointingHandCursor)
    if slot is not None:
        button.clicked.connect(slot)
    return button


class LargePreview(QDialog):
    def __init__(self, editor):
        super().__init__(editor)
        self.view = PreviewWidget(editor.doc, self)
        self.view.set_safe_area(False)
        self.view.seekRequested.connect(editor.seek)
        self.view.fullscreenRequested.connect(self.reject)
        self.view.set_position(editor.position_ms)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.view)
        self.timer = QTimer(self)
        self.timer.timeout.connect(lambda: self.view.set_position(editor.position_ms))
        self.timer.start(16)
        for key, callback in [('a_fullscreen', self.reject), ('play', editor.toggle_play)]:
            if editor._sc.get(key):
                QShortcut(QKeySequence(editor._sc[key]), self, callback)


class Workspace(QObject):
    def __init__(self, editor):
        super().__init__(editor)
        self.w = w = editor
        self.mode = None
        self.preset = 'standard'
        self.docks = [w.dock_types, w.dock_settings]
        for widget, name in zip([*self.docks, w.toolbar], ('typesDock', 'inspectorDock', 'classicTools')):
            widget.setObjectName(name)
        self.resize_timer = QTimer(self)
        self.resize_timer.setSingleShot(True)
        self.resize_timer.timeout.connect(self._sizes)
        self._menus()
        self._toolbar()
        self._navigation()
        self._timeline_header()
        self._preview_header()
        # Dynamic effect cards are rebuilt while editing; only retain stable pages here.
        pages = [w.tabs.widget(i) for i in range(w.tabs.count()) if w.tabs.widget(i) is not w.panel_effect]
        self.combos = [(combo, combo.sizeAdjustPolicy()) for page in pages for combo in page.findChildren(QComboBox)]
        self.forms = [(form, form.rowWrapPolicy()) for page in pages for form in page.findChildren(QFormLayout)]
        self.original_style = w.styleSheet()
        self.disclosures = [*w.panel_style.sections.headers, w.panel_style.sections.details.header,
                            w.panel_types.extra.header]
        self.w.installEventFilter(self)
        w.dock_types.setFeatures(w.dock_types.features() | QDockWidget.DockWidgetClosable)
        w.split.handle(1).installEventFilter(self)
        w.bottom_split.handle(1).installEventFilter(self)
        w.preview.fullscreenRequested.connect(self.fullscreen)

    def _menus(self):
        w = self.w
        self.menu = QMenu(tr('工作区'), w)
        w.menu_view.insertMenu(w.menu_view.actions()[0], self.menu)
        w.menu_view.insertSeparator(w.menu_view.actions()[1])
        self.choices = {}
        group = QActionGroup(self)
        for key, label in [('studio', tr('新版界面')), ('classic', tr('经典界面'))]:
            action = self.menu.addAction(label)
            action.setCheckable(True)
            group.addAction(action)
            action.triggered.connect(lambda checked=False, k=key: self.switch(k))
            self.choices[key] = action
        self.menu.addSeparator()
        self.presets = {}
        for key, label in [('standard', tr('标准布局')), ('focus', tr('专注制谱')), ('design', tr('外观设计'))]:
            action = self.menu.addAction(label)
            action.triggered.connect(lambda checked=False, k=key: self.arrange(k))
            self.presets[key] = action
        self.menu.addSeparator()
        self.menu.addAction(tr('重置当前布局'), self.reset)
        self.full_action = w.menu_view.addAction(tr('全屏预览'), self.fullscreen)
        w._actions['a_fullscreen'] = self.full_action
        self.full_action.setShortcut(QKeySequence(w._sc['a_fullscreen']))
        self.quick_help = w.menu_help.addSeparator()
        self.menu.addSeparator()
        for dock in self.docks:
            self.menu.addAction(dock.toggleViewAction())

    def _toolbar(self):
        w = self.w
        self.tools = bar = QToolBar(tr('新版界面'), w)
        bar.setObjectName('studioTools')
        bar.setMovable(False)
        w.addToolBar(bar)
        bar.hide()
        for toolbar in (bar, w.toolbar):
            toolbar.toggleViewAction().setVisible(False)
        modes = QButtonGroup(self)
        modes.setExclusive(True)
        self.tool_buttons = {}
        self.bindings = []
        for key, label in [('a_video', tr('导入媒体')), ('a_open', tr('打开')), ('a_save', tr('保存')),
                           ('a_undo', tr('撤销')), ('a_redo', tr('重做'))]:
            if key == 'a_undo':
                bar.addSeparator()
            action = w._actions[key]
            button = _button(label, action.trigger)
            self.bindings.append((action, button))
            button.setEnabled(action.isEnabled())
            action.enabledChanged.connect(button.setEnabled)
            bar.addWidget(button)
        bar.addSeparator()
        for key, action in [('tool_select', w.a_select_tool), ('tool_draw', w.a_draw_tool),
                            ('tool_range', w.a_range_tool)]:
            button = _button('', action.trigger)
            button.setCheckable(True)
            modes.addButton(button)
            action.toggled.connect(button.setChecked)
            button.setChecked(action.isChecked())
            self.tool_buttons[key] = button
            self.bindings.append((action, button))
            bar.addWidget(button)
        bar.addSeparator()
        self.tool_buttons['tap'] = _button('', w.tap_note)
        bar.addWidget(self.tool_buttons['tap'])
        bar.addWidget(_button(tr('检测 BPM'), w.auto_bpm))
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        bar.addWidget(spacer)
        self.work_button = _button(tr('工作区'))
        self.work_button.setMenu(self.menu)
        bar.addWidget(self.work_button)
        export = _button(tr('导出视频'), w._actions['a_export'].trigger)
        export.setObjectName('exportPrimary')
        self.bindings.append((w._actions['a_export'], export))
        bar.addWidget(export)

    def _navigation(self):
        w = self.w
        self.nav, row = _line('studioNav')
        row.setContentsMargins(2, 0, 2, 0)
        row.setSpacing(0)
        self.pages = {}
        for page, label in [(w.panel_chart, tr('谱面')), (w.panel_style, tr('外观')),
                            (w.panel_effect, tr('特效')), (w.panel_stats, tr('统计')), (w.panel_export, tr('导出'))]:
            button = _button(label, lambda checked=False, p=page: self._page(p))
            button.setCheckable(True)
            button.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            self.pages[page] = button
            row.addWidget(button, 1)
        self.more = _button(tr('更多'))
        self.more.setCheckable(True)
        menu = QMenu(self.more)
        for page in (w.panel_score, w.panel_history, w.panel_settings):
            menu.addAction(w.tabs.tabText(w.tabs.indexOf(page)), lambda checked=False, p=page: self._page(p))
        self.more.setMenu(menu)
        row.addWidget(self.more)
        self.w.inspector_layout.insertWidget(0, self.nav)
        w.tabs.currentChanged.connect(self._sync_page)

    def _page(self, page):
        self.w.tabs.setCurrentWidget(page)
        self._sync_page()

    def _sync_page(self):
        current = self.w.tabs.currentWidget()
        for page, button in self.pages.items():
            button.setChecked(page is current)
        self.more.setChecked(current not in self.pages)
        self.more.setText(tr('更多') + '  ›')
        self.more.setToolTip(self.w.tabs.tabText(self.w.tabs.currentIndex()) if current not in self.pages else
                             tr('难度评分') + ' / ' + tr('历史') + ' / ' + tr('设置'))

    def _timeline_header(self):
        w = self.w
        self.header, row = _line('timelineHead')
        self.clock = QLabel()
        self.clock.setObjectName('clock')
        self.bpm = QLabel()
        row.addWidget(QLabel(tr('时间轴')))
        row.addWidget(self.clock)
        row.addWidget(self.bpm)
        row.addStretch(1)
        self.snap = QCheckBox(tr('吸附'))
        self.grid = QComboBox()
        chart = w.panel_chart
        for i in range(chart.cb_snap.count()):
            self.grid.addItem(chart.cb_snap.itemText(i), chart.cb_snap.itemData(i))
        self.grid.setFocusPolicy(Qt.NoFocus)
        self.grid.activated.connect(chart.cb_snap.setCurrentIndex)
        self.snap.toggled.connect(chart.chk_snap.setChecked)
        chart.chk_snap.toggled.connect(self.snap.setChecked)
        chart.cb_snap.currentIndexChanged.connect(self.grid.setCurrentIndex)
        row.addWidget(self.snap)
        row.addWidget(self.grid)
        for key, text in [('a_fit', tr('适应')), ('a_zout', '−'), ('a_zin', '＋')]:
            action = w._actions[key]
            button = _button(text, action.trigger)
            self.bindings.append((action, button))
            row.addWidget(button)
        w.center_layout.insertWidget(0, self.header)

    def _preview_header(self):
        self.preview_line, row = _line('previewHead')
        row.setContentsMargins(12, 2, 8, 2)
        row.addWidget(QLabel(tr('实时预览')))
        row.addStretch()
        self.full_button = _button(tr('全屏'), self.fullscreen)
        row.addWidget(self.full_button)
        self.w.bottom_split.parentWidget().layout().insertWidget(2, self.preview_line)

    def fullscreen(self):
        dialog = LargePreview(self.w)
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.setWindowModality(Qt.WindowModal)
        dialog.showFullScreen()

    def update_time(self, position, bpm):
        self.clock.setText(position)
        self.bpm.setText(bpm)

    def retranslate(self):
        w = self.w
        for key, title in [('tool_select', tr('选择')), ('tool_draw', tr('放置')),
                           ('tool_range', tr('框选')), ('tap', tr('打点'))]:
            shortcut = w._sc.get(key, '')
            self.tool_buttons[key].setText((title + '   ' + shortcut).rstrip())
        for action, button in self.bindings:
            button.setToolTip(action.text() + '   ' + action.shortcut().toString())
        self.work_button.setText(tr('工作区') + '  ›')
        self.menu.setTitle(tr('工作区'))
        for page, text in zip(self.pages, [tr('谱面'), tr('外观'), tr('特效'), tr('统计'), tr('导出')]):
            self.pages[page].setText(text)
            self.pages[page].setToolTip(w.tabs.tabText(w.tabs.indexOf(page)))
        self.full_button.setText((tr('全屏') + '   ' + w._sc['a_fullscreen']).rstrip())
        self._sync_page()
        if self.mode == 'studio':
            w.panel_style.sections.refresh()
        else:
            w.panel_style.btn_motion.set_caption(tr('音符运动路径…'))
        w.panel_types.extra.header.refresh()
        if self.mode == 'studio':
            for button in self.pages.values():
                button.setMinimumWidth(button.fontMetrics().horizontalAdvance(button.text()) + 9)

    def initialize(self):
        self.switch(self.w.settings.interface, startup=True)

    def switch(self, mode, *, startup=False):
        if mode == self.mode:
            return
        w = self.w
        if self.mode is not None:
            self.remember()
        self.resize_timer.stop()
        self.mode = w.settings.interface = mode
        self.choices[mode].setChecked(True)
        studio = mode == 'studio'
        w.setUpdatesEnabled(False)
        try:
            w.timeline.studio = studio
            w.panel_style.set_studio(studio)
            w.panel_types.set_studio(studio)
            w.panel_chart.set_studio(studio)
            w.panel_score.set_studio(studio)
            w.panel_export.set_studio(studio)
            for field, policy in self.combos:
                field.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon if studio else policy)
            for form, policy in self.forms:
                form.setRowWrapPolicy(QFormLayout.WrapLongRows if studio else policy)
            for color in (w.panel_types.btn_color, w.panel_types.btn_outline, w.panel_style.btn_idle,
                          w.panel_style.btn_plate, w.panel_style.btn_axc, w.panel_style.btn_gcolor):
                color.set_detailed(studio)
            w.tabs.tabBar().setVisible(not studio)
            self.nav.setVisible(studio)
            self.header.setVisible(studio)
            self.preview_line.setVisible(studio)
            w.preview.setMaximumHeight(16777215 if studio else 150)
            w.dock_settings.setMinimumWidth(310 if studio else 330)
            w.setStyleSheet(STUDIO_QSS if studio else self.original_style)
            w._toggle_live(w.a_live.isChecked())
            self.quick_help.setVisible(studio)
            for action in (w.menu_lang.menuAction(), w.a_check_update):
                source, dest = (w.menuBar(), w.menu_help) if studio else (w.menu_help, w.menuBar())
                source.removeAction(action)
                if action not in dest.actions():
                    dest.addAction(action)
            self.snap.setChecked(w.panel_chart.chk_snap.isChecked())
            self.grid.setCurrentIndex(w.panel_chart.cb_snap.currentIndex())
            self.update_time(fmt_time(w.position_ms), w.lbl_bpm.text())
            self.retranslate()
            self._restore()
            w.timeline.invalidate()
        finally:
            w.setUpdatesEnabled(True)
        if not startup:
            w.settings.save()

    def _restore(self):
        w = self.w
        data = w.settings.layouts.get(self.mode, {})
        self.preset = data.get('preset', 'standard')
        if not isinstance(self.preset, str) or self.preset not in self.presets:
            self.preset = 'standard'
        state = data.get('docks')
        restored = False
        if isinstance(state, str) and state.startswith('000000ff') and len(state) < 16384:
            restored = w.restoreState(QByteArray.fromHex(state.encode()), 1)
        if not restored:
            self.arrange(self.preset)
        else:
            for key, splitter in [('split', w.split), ('bottom', w.bottom_split)]:
                sizes = data.get(key)
                if isinstance(sizes, list) and len(sizes) == 2 and all(type(x) is int and 0 < x < 50000 for x in sizes):
                    splitter.setSizes(sizes)
            page = data.get('page')
            if type(page) is int and 0 <= page < w.tabs.count():
                w.tabs.setCurrentIndex(page)
        if self.mode == 'studio':
            expanded = data.get('sections')
            if isinstance(expanded, list) and len(expanded) == len(self.disclosures):
                for button, on in zip(self.disclosures, expanded):
                    if isinstance(on, bool):
                        button.setChecked(on)
        if self.preset == 'design':
            w.preview.setMaximumHeight(16777215)
        w.toolbar.setVisible(self.mode == 'classic')
        self.tools.setVisible(self.mode == 'studio')

    def remember(self):
        w = self.w
        if self.mode is None or not w.isVisible():
            return
        info = {'preset': self.preset, 'docks': bytes(w.saveState(1)).hex(),
                'split': w.split.sizes(), 'page': w.tabs.currentIndex()}
        if self.mode == 'studio':
            info['sections'] = [h.isChecked() for h in self.disclosures]
        if w.refvideo.isVisible():
            info['bottom'] = w.bottom_split.sizes()
        elif 'bottom' in w.settings.layouts.get(self.mode, {}):
            info['bottom'] = w.settings.layouts[self.mode]['bottom']
        w.settings.layouts[self.mode] = info

    def arrange(self, key):
        w = self.w
        self.preset = key
        w.preview.setMaximumHeight(150 if self.mode == 'classic' and key != 'design' else 16777215)
        for dock, area in zip(self.docks, (Qt.LeftDockWidgetArea, Qt.RightDockWidgetArea)):
            if dock.isFloating():
                dock.setFloating(False)
            if w.dockWidgetArea(dock) != area:
                w.addDockWidget(area, dock)
            dock.setVisible(key != 'focus')
        if key == 'design':
            self._page(w.panel_style)
        self._sizes()
        self.resize_timer.start(0)

    def _sizes(self):
        w = self.w
        if self.preset != 'focus':
            sizes = [212, 360] if self.mode == 'studio' else [272, 489]
            if self.preset == 'design':
                sizes[1] += 50
            w.resizeDocks(self.docks, sizes, Qt.Horizontal)
        ratio = {'standard': .72, 'focus': .81, 'design': .44}[self.preset]
        w.split.setSizes([round(1000 * ratio), round(1000 * (1 - ratio))])
        w.bottom_split.setSizes([300, 1000])

    def reset(self):
        self.w.settings.layouts.pop(self.mode, None)
        if self.mode == 'studio':
            for i, button in enumerate(self.disclosures):
                button.setChecked(i == 0)
        self.arrange('standard')

    def eventFilter(self, watched, event):
        if event.type() == QEvent.MouseButtonDblClick and self.mode == 'studio':
            if watched is self.w.split.handle(1) or watched is self.w.bottom_split.handle(1):
                self._sizes()
                return True
            if watched is self.w:
                point = event.position().toPoint()
                for dock, width in zip(self.docks, (212, 360)):
                    if dock.isFloating() or not dock.isVisible():
                        continue
                    rect = dock.geometry()
                    if rect.top() <= point.y() <= rect.bottom() and min(
                            abs(point.x() - rect.left()), abs(point.x() - rect.right())) < 7:
                        self.w.resizeDocks([dock], [width], Qt.Horizontal)
                        return True
        return False
