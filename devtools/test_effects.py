"""Effect timing, frame reproducibility and per-spec editing across project saves."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog
from rbar.core.effects import EffectDrag, insert_cues
from rbar.core.effect_rules import Rule, generate, load_group, presets, save_group
from rbar.keyframes import Keyframe, sample
from rbar.ui.keyframe_dialog import KeyframeDialog
from rbar.doc import Doc
from rbar.exporter import render_frame_image
from rbar.model import EffectCue, EffectSpec, MediaClip, Note, Project
from rbar.timing import BpmSegment, TimeMap
from rbar.ui.panels.effects import EffectPanel


class EffectsTest(unittest.TestCase):
    def test_beats_and_drag(self):
        project = Project()
        clock = TimeMap([BpmSegment(0, 120), BpmSegment(1250, 60)])
        project.clips.append(MediaClip(offset_ms=5000, src_start_ms=1000, duration_ms=4000, timemap=clock))
        spec = EffectSpec('wave', beats=1)
        cue = EffectCue(5000, [spec])
        project.effects = [cue]
        self.assertEqual(project.effect_duration(cue, spec), 750)
        self.assertIn(cue, project.visible_effects(5600))
        doc = Doc(project)
        doc.state.select_effects([(0, 0)])
        drag = EffectDrag(doc, True)
        drag.update(1000)
        drag.finish()
        self.assertEqual(spec.beats, 2)
        doc.undo()
        self.assertEqual(project.effects[0].specs[0].beats, 1)
        clock.set_segments([BpmSegment(0, 60)])
        doc.touch('BPM', 'timing')
        self.assertIn(project.effects[0], project.visible_effects(5900))

    def test_render_and_roundtrip(self):
        project = Project()
        project.render.width, project.render.height = 640, 96
        project.chart.add(Note(500))
        def frame(ms=170):
            return render_frame_image(project, ms, 640, 96)
        reference = frame()
        for kind in ('crystal', 'charge', 'echo', 'shockwave', 'wave', 'meteor', 'prism', 'edge'):
            with self.subTest(kind=kind):
                spec = EffectSpec(kind, 700, color='#53dffc', easing='smooth', fade_out=100)
                project.effects = [EffectCue(0, [spec])]
                project.invalidate_effects()
                image = frame()
                self.assertNotEqual(image, reference)
                frame(490)
                self.assertEqual(frame(), image)
                spec.enabled = False
                self.assertEqual(frame(), reference)
                spec.enabled = True
                if kind in ('meteor', 'prism'):
                    spec.note_type = 'magenta'
                    self.assertEqual(frame(), reference)
                self.assertEqual(EffectSpec.from_dict(spec.to_dict()).to_dict(), spec.to_dict())

    def test_batch_timing_and_undo(self):
        project = Project()
        clock = TimeMap([BpmSegment(0, 120), BpmSegment(1500, 60)])
        project.clips = [MediaClip(offset_ms=500, src_start_ms=1000, duration_ms=2000, timemap=clock),
                         MediaClip(offset_ms=3500, duration_ms=1000)]
        template = [EffectCue(0, [EffectSpec('wave', 600)])]
        rule = Rule('beat', 0, 4500, offset=25)
        added = generate(project, rule, template)
        self.assertEqual([cue.t for cue in added], [525, 1025, 2025, 3525, 4025])
        doc = Doc(project)
        insert_cues(doc, added, '批量添加特效')
        self.assertFalse(generate(project, rule, template))
        doc.undo()
        self.assertFalse(project.effects)
        doc.redo()
        self.assertEqual(len(project.effects), 5)
        project.chart.add_many([Note(0), Note(100), Note(100, 'magenta'), Note(180), Note(1500, dur=500)])
        self.assertEqual([cue.t for cue in generate(project, Rule('note', 0, 2000, note_type='magenta'), template)], [100])
        selected = generate(project, Rule('selected', 0, 500), template, {project.chart.notes[0]})
        self.assertEqual([cue.t for cue in selected], [0])
        dense = generate(project, Rule('dense', 0, 3000, density=3), template)
        self.assertEqual([(cue.t, cue.dur_ms) for cue in dense], [(0, 330)])
        holds = generate(project, Rule('hold', 1550, 2300, release=True), template)
        self.assertEqual([(cue.t, cue.dur_ms) for cue in holds], [(1550, 450), (2000, 420)])
        self.assertEqual(generate(project, Rule('range', 500, 800), template)[0].dur_ms, 300)

    def test_curves_combo_and_filters(self):
        project = Project()
        cue = EffectCue(0, [EffectSpec('crystal', 600)])
        project.effects = [cue]
        dialog = KeyframeDialog(project, cue, cue.specs[0])
        self.addCleanup(dialog.deleteLater)
        dialog._insert(0, 0)
        dialog._insert(1, 2)
        dialog._select(0)
        dialog.mode.setCurrentIndex(dialog.mode.findData('bezier'))
        dialog._curve((.2, .9, .8, 1))
        self.assertGreater(sample(dialog.spec.tracks['intensity'], .5), 1.5)
        self.assertFalse(cue.specs[0].tracks)
        cue.specs[0] = dialog.spec
        cue.specs[0].tracks['color'] = (Keyframe(0, '#ff0000'), Keyframe(1, '#00ff00'))
        group = [cue, EffectCue(325, [EffectSpec('glitch'), EffectSpec('split')])]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'group.rbarfx'
            save_group(path, group)
            self.assertEqual([c.to_dict() for c in load_group(path)], [c.to_dict() for c in group])
        self.assertEqual(len(presets()), 7)
        project.render.width, project.render.height = 640, 96
        project.theme.plate.mode = 'none'
        project.chart.add_many([Note(400), Note(600)])
        for kind in ('glitch', 'split', 'impact', 'afterimage', 'blinds', 'dip', 'invert'):
            with self.subTest(kind=kind):
                spec = EffectSpec(kind, 700)
                project.effects = [EffectCue(0, [spec])]
                project.invalidate_effects()
                image = render_frame_image(project, 159, 640, 96)
                self.assertEqual(image, render_frame_image(project, 159, 640, 96))
                self.assertEqual(image.pixelColor(10, 5).alpha(), 0)
                spec.enabled = False
                self.assertNotEqual(image, render_frame_image(project, 159, 640, 96))

    def test_panel_and_preset(self):
        doc = Doc()
        panel = EffectPanel(doc)
        self.addCleanup(panel.deleteLater)
        panel.create(1000)
        def card():
            return panel.spec_box.itemAt(0).widget()
        def current():
            return doc.project.effects[0].specs[0]
        kind = card().findChild(QComboBox)
        kind.setCurrentIndex(kind.findData('crystal'))
        card().findChild(QComboBox, 'duration_unit').setCurrentIndex(1)
        self.assertAlmostEqual(current().beats, .4)
        card().findChild(QCheckBox).click()
        self.assertFalse(current().enabled)
        seed = card().findChild(QDoubleSpinBox, 'seed')
        seed.setValue(29)
        seed.editingFinished.emit()
        self.assertEqual(current().params['seed'], 29)
        expected = current().to_dict()
        with tempfile.TemporaryDirectory() as folder:
            preset = str(Path(folder) / 'test.rbarfx')
            with patch.object(QFileDialog, 'getSaveFileName', return_value=(preset, '')):
                panel._save_preset(current())
            panel._replace(doc.project.effects[0], 0, EffectSpec())
            with patch.object(QFileDialog, 'getOpenFileName', return_value=(preset, '')):
                panel._load_preset(doc.project.effects[0], 0)
            self.assertEqual(current().to_dict(), expected)
            path = str(Path(folder) / 'test.rbarproj')
            doc.project.save(path)
            doc.project = Project.load(path)
            self.assertEqual(current().to_dict(), expected)
            doc.undo()
            self.assertEqual(current().kind, 'flash')
            doc.redo()
            self.assertEqual(current().to_dict(), expected)


if __name__ == '__main__':
    app = QApplication([])
    unittest.main()
