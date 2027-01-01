"""Rhythm patterns: beat mapping, private previews, file round trips and atomic history."""
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rbar import i18n
from rbar.core import patterns
from rbar.doc import Doc
from rbar.keyframes import Keyframe
from rbar.model import EffectCue, EffectSpec, MediaClip, Note, Project
from rbar.timing import BpmSegment, TimeMap
from rbar.ui.pattern_dialog import PatternDialog, save_range


class PatternsTest(unittest.TestCase):
    def test_range_to_trimmed_clip_and_history(self):
        source = Project()
        source.chart.add_many([Note(0), Note(750, dur=500, side=-1, clip_id='old'), Note(2500)])
        source.effects = [EffectCue(750, [EffectSpec('burst', beats=1, note_type='cyan',
                            tracks={'intensity': (Keyframe(0, .3), Keyframe(1, .9))}),
                            EffectSpec('flash', 250)]), EffectCue(2500)]
        phrase = patterns.capture(source, 500, 2500)
        self.assertEqual((phrase.beats, len(phrase.hits), len(phrase.accents)), (4, 1, 2))
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder, '副歌.rbarpattern')
            patterns.save(file, phrase)
            self.assertNotIn('clip_id', file.read_text('utf8'))
            loaded = patterns.load(file)
        dest = Project()
        clip = MediaClip(offset_ms=500, src_start_ms=1000, duration_ms=8000,
                         timemap=TimeMap([BpmSegment(200, 150), BpmSegment(1400, 60)], 200))
        dest.clips = [clip]
        doc = Doc(dest)
        result = patterns.place(dest, loaded, 500, repeats=2, mapping={'cyan': 'magenta'})
        self.assertFalse(doc.dirty)
        self.assertEqual([n.t for n in result.notes], [700, 4400])
        self.assertEqual(result.end, 7900)
        self.assertEqual(result.notes[0].values(), (700, 'magenta', 1, 700, -1, clip.id))
        self.assertEqual(result.cues[0].t, 700)
        first, second = result.cues[0].specs
        self.assertEqual((first.note_type, first.beats, first.dur_ms, second.dur_ms), ('magenta', 1, 700, 200))
        self.assertEqual(first.tracks['intensity'][1].value, .9)
        self.assertIsNot(first, result.cues[1].specs[0])
        patterns.insert(doc, result)
        self.assertEqual(doc.history_index(), 1)
        doc.undo()
        self.assertEqual((len(dest.chart), len(dest.effects)), (0, 0))
        doc.redo()
        self.assertEqual((len(dest.chart), len(dest.effects)), (2, 2))
        with tempfile.TemporaryDirectory() as folder:
            file = str(Path(folder, 'song.rbarproj'))
            dest.save(file)
            restored = Doc(Project.load(file))
            restored.undo()
            self.assertEqual((len(restored.project.chart), len(restored.project.effects)), (0, 0))

    def test_cross_clip_reverse_mirror_and_skips(self):
        p = Project()
        left = MediaClip(duration_ms=1000)
        right = MediaClip(offset_ms=1000, duration_ms=5000, timemap=TimeMap([BpmSegment(0, 60)]))
        p.clips = [left, right]
        phrase = patterns.Pattern(4, [patterns.Hit(0, 'cyan', 1, 1), patterns.Hit(2, 'gray')], [])
        out = patterns.place(p, phrase, 0)
        self.assertEqual(out.end, 3000)
        self.assertEqual([n.clip_id for n in out.notes], [left.id, right.id])
        patterns.insert(Doc(p), out)
        self.assertEqual(patterns.capture(p, 0, 3000), phrase)
        self.assertEqual(patterns.place(p, phrase, 0).skipped, 2)
        out = patterns.place(p, phrase, 2000, reverse=True, mirror=True, speed=2)
        self.assertEqual([(n.t, n.type, n.dur, n.side) for n in out.notes],
                         [(2000, 'cyan', 0, 0), (3000, 'gray', 500, -1)])
        self.assertEqual(patterns.place(p, phrase, 9000).skipped, 2)

    def test_presets_and_invalid_files(self):
        p = Project()
        presets = patterns.presets(p.theme.active_rows())
        self.assertEqual(len(presets), 10)
        for title, phrase in presets.items():
            self.assertIn(title, i18n._TABLE)
            self.assertEqual(patterns.place(p, phrase, 0, speed=.5).end, 4000)
        with self.assertRaises(patterns.PatternLimit):
            patterns.place(p, phrase, 0, repeats=20001)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'bad.rbarpattern')
            for beat in (-1, 4, float('nan')):
                path.write_text(json.dumps({'app': 'rbar-pattern', 'version': 1, 'beats': 4,
                                           'notes': [{'beat': beat, 'key': 'cyan'}], 'effects': []}))
                with self.assertRaises(ValueError):
                    patterns.load(path)

    def test_library_and_audition_do_not_edit(self):
        doc = Doc()
        doc.project.chart.add(Note(500))
        doc.state.set_range(0, 2000)
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, RBAR_CONFIG_DIR=folder):
            path = Path(folder, 'patterns', 'chorus.rbarpattern')
            with patch('rbar.ui.pattern_dialog.QFileDialog') as dialog:
                dialog.return_value.selectedFiles.return_value = [str(path)]
                self.assertEqual(save_range(None, doc), path)
            audio = SimpleNamespace(sr=48000, samples=np.ones((144000, 2), dtype='f'))
            dlg = PatternDialog(doc, 2000, audio, .7)
            dlg._choose(path)
            self.assertEqual(dlg.source.count(), 11)
            self.assertEqual(dlg.placement.notes[0].t, 2500)
            dlg.target.setCurrentIndex(1)
            dlg.repeats.setValue(12)
            self.assertFalse(dlg.ok.isEnabled())
            dlg._preview()
            self.assertEqual(dlg.placement.notes[0].type, 'magenta')
            with patch('rbar.ui.pattern_dialog.AudioEngine') as player:
                dlg._listen()
                mix = player.return_value.install_mix.call_args.args[0]
                self.assertEqual(len(mix), 15 * audio.sr)
                self.assertAlmostEqual(mix[0, 0], .6)
                self.assertEqual(mix[-1, 0], 0)
                self.assertEqual(player.return_value.set_beats.call_args.args[0][0], 500)
                dlg.reject()
                player.return_value.shutdown.assert_called_once()
            self.assertFalse(doc.dirty)
            self.assertEqual(len(doc.project.chart), 1)


if __name__ == '__main__':
    app = QApplication([])
    unittest.main()
