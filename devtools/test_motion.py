from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtWidgets import QApplication
from rbar.model import Project, Note
from rbar.motion import KINDS, Motion
from rbar.exporter import render_frame_image
from rbar.render import BarRenderer
from rbar.ui.mainwindow import MainWindow
from rbar.ui.motion_dialog import MotionDialog


class MotionTest(unittest.TestCase):
    def test_all_paths_and_holds(self):
        p = Project()
        p.chart.add_many([Note(1000), Note(1200, dur=800)])
        baseline = render_frame_image(p, 600, 800, 50)
        for kind in KINDS:
            p.render.motion = Motion(kind=kind, spin=120, left=.7, right=1.25)
            r = BarRenderer(p)
            self.assertNotEqual(baseline, render_frame_image(p, 600, 800, 50))
            self.assertFalse(render_frame_image(p, 1300, 800, 50).isNull())
            for side in (-1, 1):
                self.assertEqual(r.note_x(1000, 1000, 800, side), r.judge_x(800))
                self.assertEqual(r.path_y(1, 50, r.judge_x(800), 800, side), 25)
        self.assertEqual(p.chart.notes[1].end, 2000)

    def test_dialog_and_undo(self):
        p = Project()
        win = MainWindow(project=p)
        try:
            win.doc.state.set_range(10, 2010)
            dlg = MotionDialog(win)
            dlg._add()
            dlg.kind.setCurrentIndex(dlg.kind.findData('bezier'))
            dlg._curve((.15, -.9, .81, .35))
            self.assertFalse(dlg.grab().isNull())
            self.assertEqual(p.render.motion_ranges, [])
            dlg.accept()
            win.doc.edit('motion', lambda: setattr(p, 'render', dlg.rs), include_render=True)
            self.assertEqual(len(p.render.motion_ranges), 1)
            with tempfile.TemporaryDirectory() as folder:
                path = str(Path(folder, 'motion.rbarproj'))
                p.save(path)
                self.assertEqual(Project.load(path).render.motion_ranges, p.render.motion_ranges)
            win.doc.undo()
            self.assertEqual(p.render.motion_ranges, [])
            win.doc.redo()
            self.assertEqual(p.render.motion_ranges[0].kind, 'bezier')
        finally:
            win.shutdown()
            win.deleteLater()


if __name__ == '__main__':
    app = QApplication([])
    unittest.main()
