"""Studio is the first-run/upgrade default; switching does not touch project state."""
from pathlib import Path
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from rbar import i18n
from rbar.app import QSS, build_palette
from rbar.demo import make_demo_project
from rbar.settings import AppSettings, CONFIG_NAME
from rbar.ui.mainwindow import MainWindow
from rbar.ui.workspace import LargePreview


def settle():
    for _ in range(4):
        app.processEvents()


class WorkspaceTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = patch.dict(os.environ, RBAR_CONFIG_DIR=temp.name)
        env.start()
        self.addCleanup(env.stop)
        self.config = Path(temp.name, CONFIG_NAME)
        self.addCleanup(i18n.set_language, 'zh')

    def window(self):
        w = MainWindow(project=make_demo_project())
        w.silent = True
        w.resize(1440, 900)
        w.show()
        settle()
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.shutdown)
        return w

    def test_upgrade_and_remember_choice(self):
        self.assertEqual(AppSettings().interface, 'studio')
        self.config.write_text(json.dumps({'language': 'zh', 'tap_min_ms': 117}), encoding='utf8')
        w = self.window()
        self.assertEqual(w.settings.tap_min_ms, 117)
        self.assertTrue(w.workspace.tools.isVisible())
        self.assertTrue(w.workspace.choices['studio'].isChecked())
        self.assertFalse(w.toolbar.isVisible())
        self.assertTrue(w.spectrum.isHidden())
        w.workspace.presets['design'].trigger()
        settle()
        self.assertEqual(w.tabs.currentWidget(), w.panel_style)
        w.panel_style.sections.headers[1].click()
        w.resizeDocks([w.dock_settings], [444], Qt.Horizontal)
        settle()
        width = w.dock_settings.width()
        w.workspace.choices['classic'].trigger()
        settle()
        self.assertTrue(w.toolbar.isVisible())
        self.assertTrue(w.tabs.tabBar().isVisible())
        self.assertFalse(w.panel_style.btn_automation.isVisible())
        self.assertTrue(w.spectrum.isVisible())
        w.tabs.setCurrentWidget(w.panel_chart)
        w.close()
        settle()
        self.assertEqual(AppSettings().interface, 'classic')
        other = self.window()
        self.assertEqual(other.workspace.mode, 'classic')
        other.workspace.choices['studio'].trigger()
        settle()
        self.assertEqual(other.tabs.currentWidget(), other.panel_style)
        self.assertTrue(other.panel_style.sections.headers[1].isChecked())
        self.assertAlmostEqual(other.dock_settings.width(), width, delta=8)
        self.assertEqual(AppSettings().interface, 'studio')

    def test_repeated_switch_preserves_state(self):
        w = self.window()
        doc, project, media = w.doc, w.doc.project, w.media
        w.seek(1700)
        doc.state.set_range(800, 3000)
        doc.set_selection(project.chart.notes[:2])
        doc.change_notes('nudge', lambda: setattr(project.chart.notes[0], 't', 19))
        before = project.to_dict()
        selected, index = doc.selection.copy(), doc.history_index()
        with patch.object(w, '_rebuild_media') as rebuild:
            for _ in range(3):
                for mode in ('classic', 'studio'):
                    w.workspace.choices[mode].trigger()
                    settle()
                    self.assertIs(w.doc.project, project)
                    self.assertIs(w.media, media)
                    self.assertEqual(w.position_ms, 1700)
                    self.assertEqual(project.to_dict(), before)
                    self.assertEqual(doc.history_index(), index)
                    self.assertEqual(doc.selection, selected)
                    self.assertEqual((doc.state.sel_t0, doc.state.sel_t1), (800, 3000))
            rebuild.assert_not_called()
        doc.undo()
        self.assertEqual(project.chart.notes[0].t, 0)

    def test_controls_and_focus(self):
        w = self.window()
        ws = w.workspace
        ws.tool_buttons['tool_draw'].click()
        self.assertEqual(w.doc.state.tool, 'draw')
        ws.tool_buttons['tool_draw'].click()
        self.assertTrue(ws.tool_buttons['tool_draw'].isChecked())
        ws.snap.click()
        self.assertFalse(w.doc.state.snap_on)
        w._run_shortcut('snap')
        self.assertTrue(ws.snap.isChecked())
        ws.grid.setCurrentIndex(1)
        ws.grid.activated.emit(1)
        self.assertEqual(w.doc.state.snap_divisor, 2.)
        ws.presets['focus'].trigger()
        settle()
        self.assertTrue(all(d.isHidden() for d in ws.docks))
        ws.presets['standard'].trigger()
        settle()
        self.assertTrue(all(d.isVisible() for d in ws.docks))
        ws.pages[w.panel_style].click()
        self.assertTrue(w.panel_style.btn_motion.isVisible())
        self.assertFalse(w.panel_style.box_seg.isVisible())
        ws.more.menu().actions()[0].trigger()
        self.assertIs(w.tabs.currentWidget(), w.panel_score)
        self.assertTrue(ws.more.isChecked())
        ws.full_action.trigger()
        settle()
        preview = w.findChild(LargePreview)
        self.assertIsNotNone(preview)
        self.assertTrue(preview.isFullScreen())
        preview.reject()
        self.assertFalse(w.doc.dirty)

    def test_panel_state_and_hotkeys(self):
        w = self.window()
        ws = w.workspace
        p = w.panel_style
        ws.pages[p].click()
        w.settings.shortcuts = {'tool_draw': 'D', 'a_fullscreen': 'F10'}
        w._apply_shortcuts()
        self.assertTrue(ws.tool_buttons['tool_draw'].text().endswith('D'))
        self.assertTrue(ws.full_button.text().endswith('F10'))
        self.assertTrue(w.dock_types.toggleViewAction().isEnabled())
        w.dock_types.toggleViewAction().trigger()
        settle()
        self.assertTrue(w.dock_types.isHidden())
        ws.reset()
        settle()
        self.assertTrue(w.dock_types.isVisible())
        p.sections.headers[1].click()
        p.cb_plate.setCurrentIndex(1)
        self.assertFalse(p.sl_alpha.isVisible())
        p.cb_plate.setCurrentIndex(0)
        self.assertTrue(p.sl_alpha.isVisible())
        p.cb_judge_mode.setCurrentIndex(1)
        p.sections.headers[0].click()
        self.assertFalse(p.box_db.isVisible())
        p.sections.headers[0].click()
        self.assertTrue(p.box_db.isVisible())
        w.panel_effect.create(800)
        w.panel_effect.refresh()
        settle()
        ws.switch('classic')
        ws.switch('studio')
        self.assertEqual(w.doc.state.selected_effect, 0)

    def test_languages_and_invalid_preferences(self):
        self.config.write_text(json.dumps({'interface': 'obsolete', 'layouts': {'studio': {
            'preset': [], 'docks': 'bad'}}}), encoding='utf8')
        w = self.window()
        for lang in ('ja', 'en', 'zh'):
            w.set_language(lang)
            w.workspace.switch('classic')
            w.workspace.switch('studio')
            self.assertEqual(w.workspace.choices['classic'].text(), i18n.tr('经典界面'))
            self.assertIn(i18n.tr('选择'), w.workspace.tool_buttons['tool_select'].text())
            self.assertIn(i18n.tr('音符运动路径…'), w.panel_style.btn_motion.text())
            self.assertEqual(w.menuBar().actions().count(w.menu_lang.menuAction()), 0)
            self.assertEqual(w.menu_help.actions().count(w.menu_lang.menuAction()), 1)
        self.assertFalse(w.doc.dirty)


if __name__ == '__main__':
    app = QApplication([])
    app.setStyle('Fusion')
    app.setPalette(build_palette())
    app.setStyleSheet(QSS)
    unittest.main()
