from pathlib import Path
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtWidgets import QApplication
from rbar import stylepack
from rbar.core import patterns, effect_rules
from rbar.model import Project, EffectCue
from rbar.services import extensions
from rbar.storage import write_json
from rbar.ui.extension_dialog import ExtensionDialog
from rbar.ui.effect_batch import EffectBatchDialog
from rbar.ui.pattern_dialog import PatternDialog
from rbar.ui.mainwindow import MainWindow


class ExtensionTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, RBAR_CONFIG_DIR=tmp.name)
        env.start()
        self.addCleanup(env.stop)
        project = Project()
        project.theme.judge.mode = 'dumbbell'
        style = self.root / 'judge.rbarstyle'
        effect = self.root / 'light.rbarfx'
        pattern = self.root / 'beat.rbarpattern'
        stylepack.save_pack(project.theme, project.render, str(style), notes_only=True)
        effect_rules.save_group(effect, [EffectCue(250)])
        patterns.save(pattern, patterns.presets(['cyan'])['三连音'])
        self.pack = extensions.create('Demo', 'Tester', [style, effect, pattern])

    def test_share_preview_install_remove(self):
        path = self.root / 'external.rbarpack'
        write_json(path, self.pack.data())
        w = MainWindow()
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.shutdown)
        d = ExtensionDialog(w)
        d.pending = extensions.load(path)
        d._refresh()
        self.assertFalse(d.use.isEnabled())
        for i in range(3):
            d.list.setCurrentRow(i)
            self.assertFalse(d.grab().isNull())
        d.toggle.click()
        self.assertEqual(len(list(extensions.installed())), 1)
        fx = EffectBatchDialog(w.doc, 0)
        self.assertIn('Demo / light.rbarfx', fx.groups)
        pattern = PatternDialog(w.doc, 0, w.engine, .6)
        pattern.source.setCurrentIndex(pattern.source.findText('Demo / beat.rbarpattern'))
        self.assertEqual(len(pattern.placement.notes), 12)
        d.toggle.click()
        self.assertEqual(list(extensions.library('effects')), [])
        d.toggle.click()
        d.use.click()
        self.assertEqual(w.doc.project.theme.judge.mode, 'dumbbell')
        self.pack.remove()
        self.assertEqual(list(extensions.installed()), [])
        self.assertTrue(path.exists())
        self.assertEqual(w.doc.project.theme.judge.mode, 'dumbbell')
        w.doc.undo()
        self.assertEqual(w.doc.project.theme.judge.mode, 'diamond')
        pattern.reject()
        fx.reject()

    def test_manifest_boundaries(self):
        for patch in ({'version': 5}, {'script': 'not supported'}, {'items': []}):
            with self.assertRaises(ValueError):
                extensions.parse(dict(self.pack.data(), **patch))
        data = self.pack.data()
        data['items'][0]['data']['theme']['judge']['image'] = 'unavailable.png'
        with self.assertRaises(ValueError):
            extensions.parse(data)


if __name__ == '__main__':
    app = QApplication([])
    unittest.main()
