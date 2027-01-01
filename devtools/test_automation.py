from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtWidgets import QApplication
from rbar.automation import Automation, evaluate
from rbar.doc import Doc
from rbar.exporter import render_frame_image
from rbar.keyframes import Keyframe
from rbar.model import EffectCue, EffectSpec, Note, Project
from rbar.ui.keyframe_dialog import AutomationDialog
from rbar.ui.mainwindow import MainWindow


class AutomationTest(unittest.TestCase):
    def test_timestamp_and_persistence(self):
        p = Project()
        p.chart.add(Note(2000, dur=500))
        p.effects = [EffectCue(1000, [EffectSpec('afterimage', 1800)])]
        doc = Doc(p)
        original = render_frame_image(p, 1500, 800, 50)
        curves = Automation(3000, {k: (Keyframe(0, a, 'bezier', (.3, .1, .7, .9)), Keyframe(1, b))
                                   for k, a, b in [('speed', 1, 3), ('plate', 10, 90), ('judge', 20, 60),
                                                   ('rotation', 0, 4), ('size', 1, 2)]})
        doc.edit('animate', lambda: setattr(p.render, 'automation', curves), include_render=True)
        before = p.to_dict()
        rs, theme, rotation = evaluate(p, 1500)
        self.assertAlmostEqual(rs.approach_s, .5, places=4)
        self.assertAlmostEqual(theme.plate.alpha, .5, places=4)
        self.assertAlmostEqual(rotation, 2., places=4)
        frame = render_frame_image(p, 1500, 800, 50)
        self.assertNotEqual(original, frame)
        render_frame_image(p, 2300, 800, 50)
        self.assertEqual(render_frame_image(p, 1500, 800, 50), frame)
        self.assertEqual(before, p.to_dict())
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder, 'curves.rbarproj'))
            p.save(path)
            reopened = Doc(Project.load(path))
            self.assertEqual(reopened.project.render.automation, curves)
            reopened.undo()
            self.assertFalse(reopened.project.render.automation.tracks)
            reopened.redo()
            self.assertEqual(reopened.project.render.automation, curves)
        curves.extend(6000)
        self.assertEqual(render_frame_image(p, 1500, 800, 50), frame)

    def test_dialog_tracks(self):
        window = MainWindow()
        try:
            d = AutomationDialog(window)
            d._insert(.25, 2.)
            d._insert(.75, 3.)
            d.enabled.setChecked(False)
            self.assertEqual(d.spec.values(1500), {})
            d.channel.setCurrentIndex(1)
            d._insert_here()
            self.assertEqual(d.spec.values(1500), {'size': 1})
            self.assertFalse(d.grab().isNull())
            d.reject()
            self.assertFalse(window.doc.dirty)
        finally:
            window.shutdown()
            window.deleteLater()


if __name__ == '__main__':
    app = QApplication([])
    unittest.main()
