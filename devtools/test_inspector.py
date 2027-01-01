"""Chart inspection never changes intentional timing or deletes distinct notes."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rbar.core import inspector
from rbar.model import EffectCue, EffectSpec, MediaClip, Note, Project
from rbar.ui.mainwindow import MainWindow
from rbar.ui.inspector_dialog import InspectorDialog


class InspectorTest(unittest.TestCase):
    def test_review_rules(self):
        p = Project()
        p.clips = [MediaClip(duration_ms=8000)]
        p.chart.add_many([Note(0, dur=500), Note(40), Note(40), Note(6000, dur=1500), Note(9000)])
        p.effects = [EffectCue(6900, [EffectSpec(beats=1) for _ in range(6)]),
                     EffectCue(6950, [EffectSpec(enabled=False)])]
        before = p.to_dict()
        findings, unknown = inspector.inspect(p, (0, 7000))
        self.assertTrue(unknown)
        self.assertEqual({f.rule for f in findings}, {'close', 'covered', 'duplicate', 'gap', 'grid', 'hold_cut',
                                                    'outside', 'flash', 'stack', 'fx_cut'})
        self.assertEqual(before, p.to_dict())
        p.theme.plate.alpha = 1
        p.theme.plate.color = p.theme.styles['cyan'].color
        findings, unknown = inspector.inspect(p, (0, 8000), close_ms=25, grid_ms=50)
        self.assertFalse(unknown)
        self.assertEqual({f.rule for f in findings}, {'contrast', 'covered', 'duplicate', 'gap', 'outside',
                                                    'flash', 'stack'})

    def test_selective_clean_and_undo(self):
        project = Project()
        project.chart.add_many([Note(500), Note(500), Note(500), Note(500, side=1)])
        window = MainWindow(project=project)
        try:
            dialog = InspectorDialog(window)
            dialog.list.setCurrentRow(0)
            dialog._locate(dialog.list.item(0))
            self.assertEqual(window.timeline._pos_ms, 500)
            dialog.ignore.click()
            self.assertEqual(dialog.list.count(), 2)
            dialog.reset.click()
            self.assertEqual(dialog.list.count(), 3)
            self.assertFalse(window.doc.dirty)
            dialog.list.item(0).setCheckState(Qt.Checked)
            with patch.object(QMessageBox, 'question', return_value=QMessageBox.No):
                dialog.fix.click()
                self.assertEqual(len(project.chart), 4)
            with patch.object(QMessageBox, 'question', return_value=QMessageBox.Yes):
                dialog.fix.click()
                self.assertEqual([n.side for n in project.chart.notes], [0, 0, 1])
            dialog.reject()
            window.doc.undo()
            self.assertEqual([n.side for n in project.chart.notes], [0, 0, 0, 1])
        finally:
            window.shutdown()
            window.deleteLater()


if __name__ == '__main__':
    app = QApplication([])
    unittest.main()
