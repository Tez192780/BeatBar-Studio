from pathlib import Path
import sys
import tempfile
import time
import unittest

import numpy as np
from PySide6.QtCore import Qt, QPoint
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rbar.model import Note, Project
from rbar.score import from_project, score_project
from rbar.score.profile import profile
from rbar.ui.difficulty_dialog import DifficultyDialog
from rbar.ui.mainwindow import MainWindow


class CurveTest(unittest.TestCase):
    def test_short_and_dense(self):
        brief = profile({'times': [0], 'T': 1., 'name': 'single'})
        for a, b, hz in brief.peaks.values():
            self.assertEqual((a, b), (0., 1.))
            self.assertGreater(hz, 0.)
        chart = Project()
        chart.chart.add_many([Note(t) for t in range(20000, 33000, 80)] + [Note(75000)])
        initial = score_project(chart)
        curve = profile(from_project(chart))
        self.assertEqual(score_project(chart), initial)
        self.assertTrue(curve.runs and curve.rests)
        self.assertGreater(curve.density.max(), curve.effective.max())
        self.assertGreater(curve.peaks[10][2], curve.peaks[30][2])
        self.assertGreater(curve.peaks[30][2], curve.peaks[60][2])
        self.assertTrue(19.9 < curve.peaks[10][0] < 23.1)
        with self.assertRaises(ValueError):
            profile({'times': [0.], 'T': float('inf'), 'name': 'invalid'})

    def test_current_chart_comparison_and_seek(self):
        project = Project()
        project.chart.add_many([Note(t) for t in range(15000, 26000, 125)])
        window = MainWindow(project=project)
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.shutdown)
        dialog = DifficultyDialog(window)
        self.addCleanup(dialog.reject)
        dialog.show()

        def wait():
            until = time.monotonic() + 4
            while dialog.task and time.monotonic() < until:
                app.processEvents()
            self.assertIsNone(dialog.task)

        wait()
        plot = dialog.plot
        self.assertIsNotNone(plot.current)
        dialog.peak_buttons[60].click()
        self.assertEqual(plot.focus, (0., plot.current.duration))
        dialog.target.setValue(3.)
        dialog.jump.click()
        self.assertGreater(window.timeline._pos_ms, 14000)
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder, 'reference.rbarproj'))
            project.save(path, update_path=False)
            dialog._load(path)
            wait()
            np.testing.assert_allclose(plot.current.effective, plot.reference.effective)
            dialog.offset.setValue(2.5)
            self.assertEqual(plot.offset, 2.5)
            QTest.mouseClick(plot, Qt.LeftButton, Qt.NoModifier, QPoint(plot.width() // 2, 50))
            self.assertAlmostEqual(window.timeline._pos_ms, plot.current.duration * 500, delta=50)
            self.assertFalse(dialog.grab().isNull())
            self.assertFalse(window.doc.dirty)


if __name__ == '__main__':
    app = QApplication([])
    unittest.main()
