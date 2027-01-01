"""Check onset timing, opt-in analysis and note-only snap behavior."""
from pathlib import Path
import sys
import time
import unittest

import numpy as np
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rbar.audio.analysis import clip_onsets
from rbar.doc import Doc
from rbar.model import MediaClip, Project
from rbar.ui.mainwindow import MainWindow
from rbar.ui.timeline import TimelineWidget


class OnsetsTest(unittest.TestCase):
    def test_block_boundary_and_silence(self):
        samples = np.zeros((48000 * 11, 2), dtype='f')
        expected = [500, 1225, 9500, 10000, 10237]
        for ms in expected:
            samples[ms * 48] = 1
        times = clip_onsets(samples, 48000, is_cancelled=lambda: False)
        np.testing.assert_allclose(times, expected, atol=3)
        self.assertEqual(clip_onsets(samples[:5000], 48000, is_cancelled=lambda: False), [])
        self.assertEqual(clip_onsets(samples, 48000, is_cancelled=lambda: True), [])
        for shape in ((48000,), (48000, 2)):
            cut = np.zeros(shape, dtype='f')
            cut[0] = 1
            cut[-480] = .9
            np.testing.assert_allclose(clip_onsets(cut, 48000, is_cancelled=lambda: False), [0, 990], atol=3)

    def test_clip_move_and_session_reset(self):
        project = Project()
        clip = MediaClip(path='test.wav', offset_ms=2000, src_start_ms=500, duration_ms=1000)
        project.clips = [clip]
        win = MainWindow(project=project)
        try:
            samples = np.zeros((96000, 2), dtype='f')
            samples[48000] = 1
            win.media.sources[clip.path] = (samples, 48000)
            self.assertIsNone(win.media.onset_task)
            panel = win.panel_chart
            panel.cb_snap.setCurrentIndex(panel.cb_snap.findData(-1.))
            self.assertTrue(win.doc.state.onset_snap)
            self.assertFalse(panel.onset_radius.isHidden())
            panel.onset_radius.setValue(22)
            for offset in [2000, 3000]:
                if offset != clip.offset_ms:
                    clip.offset_ms = offset
                    win._sync_onsets()
                deadline = time.monotonic() + 3
                while win.media.onset_task and time.monotonic() < deadline:
                    app.processEvents()
                np.testing.assert_allclose(win.timeline._onsets, [offset + 500], atol=3)
                self.assertAlmostEqual(win.timeline.snap_note(offset + 510), offset + 500, delta=3)
                self.assertEqual(win.timeline.snap_note(offset + 535), offset + 535)
            self.assertFalse(win.doc.dirty)
            win.set_project(Project())
            self.assertFalse(win.doc.state.onset_snap)
            self.assertEqual(win.timeline._onsets, [])
            self.assertTrue(panel.onset_radius.isHidden())
        finally:
            win.shutdown()
            win.deleteLater()

    def test_draw_drag_and_alt(self):
        doc = Doc()
        clip = MediaClip(duration_ms=3000)
        doc.project.clips = [clip]
        widget = TimelineWidget(doc)
        widget.resize(1000, 520)
        widget.show()
        self.addCleanup(widget.close)
        self.addCleanup(widget.deleteLater)
        widget.set_clips([(clip, None)])
        widget.set_onsets([516, 754, 1010])
        doc.state.px_per_ms = .25
        doc.state.tool = 'draw'
        doc.state.onset_snap = True
        pos = QPoint(round(widget.ms_to_x(500)), round(widget.row_y(0) + widget._row_h() / 2))
        QTest.mouseMove(widget, pos)
        self.assertEqual(widget._onset_hint, (516, 16))
        self.assertFalse(widget.grab().isNull())
        self.assertEqual(widget.snap(516), 500)
        QTest.mouseClick(widget, Qt.LeftButton, Qt.NoModifier, pos)
        QTest.mouseClick(widget, Qt.LeftButton, Qt.AltModifier, pos + QPoint(125, 0))
        self.assertEqual([n.t for n in doc.project.chart.notes], [516, 1000])
        doc.state.tool = 'select'
        QTest.mousePress(widget, Qt.LeftButton, Qt.NoModifier, pos + QPoint(4, 0))
        QTest.mouseMove(widget, pos + QPoint(64, 0))
        QTest.mouseRelease(widget, Qt.LeftButton, Qt.NoModifier, pos + QPoint(64, 0))
        self.assertEqual(doc.project.chart.notes[0].t, 754)
        doc.undo()
        self.assertEqual(doc.project.chart.notes[0].t, 516)
        doc.state.tool = 'draw'
        pos.setY(round(widget.row_y(1) + widget._row_h() / 2))
        QTest.mousePress(widget, Qt.LeftButton, Qt.NoModifier, pos)
        QTest.mouseMove(widget, pos + QPoint(125, 0))
        QTest.mouseRelease(widget, Qt.LeftButton, Qt.NoModifier, pos + QPoint(125, 0))
        self.assertEqual([n.t for n in doc.project.chart.notes if n.lane == 1], [516, 754, 1010])
        doc.undo()
        self.assertFalse(any(n.lane == 1 for n in doc.project.chart.notes))
        doc.state.snap_on = False
        self.assertEqual(widget.snap_note(500), 500)


if __name__ == '__main__':
    app = QApplication([])
    unittest.main()
