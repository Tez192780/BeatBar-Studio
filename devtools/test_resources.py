import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtWidgets import QApplication
from rbar.doc import Doc
from rbar.model import MediaClip, Note, Project
from rbar.services import resources
from rbar.ui.mainwindow import MainWindow
from rbar.ui.resource_dialog import ResourceDialog, run_modal


class ResourceTest(unittest.TestCase):
    def test_matching_history_and_portable_folder(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            paths = []
            for name in ['a', 'b']:
                (root / name).mkdir()
                path = root / name / '同名.mp4'
                path.write_bytes(name.encode())
                paths.append(str(path))
            project = Project()
            a, b = paths
            project.clips = [MediaClip(a, 'video', 500, 300, 900, link_id='a'),
                             MediaClip(a, 'audio', 500, 300, 900, link_id='a'), MediaClip(b, duration_ms=200)]
            note = project.chart.add(Note(700, clip_id=project.clips[1].id))
            doc = Doc(project)
            self.assertEqual(resources.find_matches(root, [a], is_cancelled=lambda: False)[a], paths)
            resources.relink(doc, {a: b})
            self.assertEqual(len(resources.groups(project)), 1)
            self.assertEqual(project.clips[1].src_start_ms, 300)
            self.assertEqual(note.clip_id, project.clips[1].id)
            doc.undo()
            self.assertEqual(project.clips[0].path, a)
            data, files = resources.bundle_data(project, True)
            self.assertEqual(len(files), 2)
            self.assertIsNone(resources.package(root, 'cancel', data, files, is_cancelled=lambda: True))
            self.assertFalse((root / 'cancel').exists())
            package = resources.package(root, 'portable', data, files, is_cancelled=lambda: False)
            for path in paths:
                Path(path).rename(path + '.offline')
            portable = Doc(Project.load(str(Path(package) / 'BeatBar.rbarproj')))
            self.assertEqual([Path(c.path).read_bytes() for c in portable.project.clips], [b'a', b'a', b'b'])
            portable.redo()
            self.assertEqual(Path(portable.project.clips[0].path).read_bytes(), b'b')
            with self.assertRaises(FileNotFoundError):
                resources.bundle_data(project)

    def test_dialog_pending(self):
        project = Project()
        project.clips = [MediaClip('missing.mp4', 'video')]
        window = MainWindow(project=project)
        try:
            dialog = ResourceDialog(window)
            dialog._offer('missing.mp4', ['a', 'b'])
            self.assertFalse(dialog.apply.isEnabled())
            dialog.boxes['missing.mp4'].setCurrentIndex(1)
            self.assertTrue(dialog.apply.isEnabled())
            self.assertFalse(dialog.pack.isEnabled())
            def worker(is_cancelled, progress):
                progress(25, 100, 0.)
                return 12
            self.assertEqual(run_modal(dialog, 'Test', worker, report=True), 12)
            dialog.reject()
            self.assertFalse(window.doc.dirty)
        finally:
            window.shutdown()


if __name__ == '__main__':
    app = QApplication([])
    unittest.main()
