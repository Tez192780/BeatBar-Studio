"""Synthetic transients only: no audio device or external media required."""
from pathlib import Path
import sys
import time
import unittest

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rbar.audio.assist import analyze, thin
from rbar.core.assist import commit
from rbar.model import MediaClip, Note, Project
from rbar.ui.mainwindow import MainWindow
from rbar.ui.assist_dialog import AssistDialog


class AssistTest(unittest.TestCase):
    def setUp(self):
        p = Project()
        self.clip = MediaClip(path='a.wav', offset_ms=2000, src_start_ms=500, duration_ms=11000)
        p.clips = [self.clip]
        p.chart.add(Note(2500, clip_id=self.clip.id))
        self.window = MainWindow(project=p)
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.shutdown)
        sr = 48000
        samples = np.zeros((sr * 12, 2), dtype='f')
        t = np.arange(4800) / sr
        for i in range(20):
            pos = (1000 + 400 * i) * 48
            hit = np.sin(t * 2 * np.pi * (80 if i % 2 == 0 else 1100)) * np.exp(-t * 42)
            samples[pos:pos + len(hit)] = (hit * (1 if i % 2 == 0 else .35))[:, None]
        self.window.media.sources[self.clip.path] = samples, sr
        self.inputs = self.window.media.analysis_inputs(p, 2400, 10400)

    def test_accents_and_regular_tempo(self):
        hits, drifts, _ = analyze(self.inputs, is_cancelled=lambda: False)
        self.assertEqual(len(hits), 20)
        self.assertEqual(len(thin(hits, 'bass', 60)), 10)
        self.assertEqual(len(thin(hits, 'strong', 60)), 10)
        self.assertEqual(len(drifts), 1)
        self.assertAlmostEqual(drifts[0].suggested, 150, delta=.5)
        self.assertTrue(all(2400 <= h.t < 10400 for h in hits))
        self.assertFalse(analyze(self.inputs, is_cancelled=lambda: True)[0])

    def test_ghost_review_cancel_and_commit(self):
        w = self.window
        for accept in (False, True):
            d = AssistDialog(w, self.inputs)
            d.show()
            until = time.monotonic() + 4
            while d.task and time.monotonic() < until:
                app.processEvents()
            self.assertEqual(len(w.timeline._candidates), 19, d.summary.text())
            self.assertEqual(len(w.doc.project.chart), 1)
            self.assertFalse(w.doc.dirty)
            self.assertFalse(w.timeline.grab().isNull())
            d.none.click()
            self.assertFalse(d.ok.isEnabled())
            d.model.setData(d.model.index(3), Qt.Checked, Qt.CheckStateRole)
            self.assertEqual(len(d.notes), 1)
            self.assertFalse(d.drifts)
            d.review.item(0).setCheckState(Qt.Checked)
            self.assertEqual(len(d.drifts), 1)
            if not accept:
                d.reject()
                self.assertFalse(w.timeline._candidates)
                continue
            d.accept()
            commit(w.doc, d.notes, d.drifts)
            self.assertFalse(w.timeline._candidates)
            self.assertEqual(len(w.doc.project.chart), 2)
            self.assertAlmostEqual(self.clip.timemap.bpm_at(1200), 150, delta=.5)
            self.assertEqual(self.clip.timemap.bpm_at(9000), 120)
            self.assertEqual(w.doc.project.chart.notes[0].t, 2500)
            w.doc.undo()
            self.assertEqual(len(w.doc.project.chart), 1)
            self.assertEqual(w.doc.project.audio_clips[0].timemap.bpm_at(1200), 120)


if __name__ == '__main__':
    app = QApplication([])
    unittest.main()
