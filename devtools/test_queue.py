from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtWidgets import QApplication
from rbar.exporter import ExportResult
from rbar.model import Note, Project
from rbar.services.render_queue import RenderQueue
from rbar.ui.mainwindow import MainWindow


def wait_for(check):
    until = time.monotonic() + 6
    while not check():
        if time.monotonic() > until:
            raise AssertionError('Timed out')
        app.processEvents()
        time.sleep(.005)


class QueueTest(unittest.TestCase):
    def test_snapshots_continue_after_failure_and_retry(self):
        queue = RenderQueue()
        self.addCleanup(queue.shutdown)
        project = Project()
        project.chart.add(Note(300))
        runs, reports = [], []
        gate = threading.Event()
        self.addCleanup(gate.set)
        queue.drained.connect(lambda *counts: reports.append(counts))

        def fake(project, path, *, is_cancelled, progress, **kwargs):
            runs.append((project.chart.notes[0].t, project.export.fps))
            progress(5, 10, 2.)
            if len(runs) == 1:
                gate.wait(4)
                raise ValueError('failed')
            return ExportResult(path, 10, 1, is_cancelled())

        with tempfile.TemporaryDirectory() as folder, patch('rbar.services.export.export_video', side_effect=fake):
            def enqueue(name):
                project.export.output = str(Path(folder, name))
                return queue.add(project, project.export, False, 'ffmpeg', 1200)
            a = enqueue('a.mov')
            with self.assertRaises(ValueError):
                enqueue('a.mov')
            project.export.fps = 60
            project.chart.notes[0].t = 800
            b = enqueue('b.mov')
            c = enqueue('c.mov')
            project.chart.notes[0].t = 999
            queue.cancel(b)
            wait_for(lambda: a.percent == 50)
            gate.set()
            wait_for(lambda: len(reports) == 1)
            self.assertEqual(reports, [(1, 1, 1)])
            self.assertEqual(runs, [(300, 30), (800, 60)])
            self.assertEqual([a.state, b.state, c.state], ['failed', 'cancelled', 'done'])
            self.assertTrue(queue.retry(a))
            wait_for(lambda: a.state == 'done')
            self.assertEqual(runs[-1], (300, 30))
            self.assertIsNone(a.project)

    def test_dialog_and_real_export(self):
        w = MainWindow()
        try:
            with tempfile.TemporaryDirectory() as folder:
                p = w.doc.project
                ex = p.export
                ex.width, ex.height, ex.fps, ex.supersample = 320, 48, 10, 1
                ex.output = str(Path(folder, 'job.mov'))
                w.show_queue()
                entry = w.render_queue.add(p, ex, False, w.settings.ffmpeg, 500)
                w.queue_dialog.close()
                w.set_project(Project())
                wait_for(lambda: not w.render_queue.pending())
                self.assertEqual(entry.state, 'done', entry.error)
                self.assertGreater(Path(entry.output).stat().st_size, 0)
        finally:
            w.shutdown()
            w.deleteLater()


if __name__ == '__main__':
    app = QApplication([])
    unittest.main()
