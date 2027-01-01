"""Exercise the real preview, compositing, audio offsets, gaps and alpha-only path."""
from pathlib import Path
import json
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import numpy as np
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rbar.audio import find_ffmpeg, find_ffprobe
from rbar.encoding import VIDEO_FORMATS, composite_options
from rbar.exporter import export_video, layout_rect, render_frame_image, build_command
from rbar.model import MediaClip, Project
from rbar.ui.export_preview import ExportPreview
from rbar.ui.mainwindow import MainWindow
from rbar.video import Filmstrip, PreviewStream


class CompositeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.root = Path(cls.tmp.name)
        cls.ff = find_ffmpeg()
        cls.fp = find_ffprobe(cls.ff)
        cls.src = str(cls.root / '原片 测试.mp4')
        # Two solid colors and a short noise burst. No external media required.
        subprocess.run([cls.ff, '-v', 'error', '-f', 'lavfi', '-i', 'color=red:s=320x180:r=10:d=1',
                        '-f', 'lavfi', '-i', 'color=blue:s=320x180:r=10:d=1', '-f', 'lavfi', '-i',
                        'anoisesrc=r=48000:d=2:seed=42', '-filter_complex',
                        "[0:v][1:v]concat=n=2:v=1:a=0[v];[2:a]volume=enable='not(between(t,0.6,0.8))':volume=0[a]",
                        '-map', '[v]', '-map', '[a]', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac',
                        cls.src], check=True, timeout=20)

    def setUp(self):
        p = self.p = Project()
        ex = p.export
        ex.fps, ex.width, ex.height = 10, 320, 180
        ex.range_mode, ex.t_start, ex.t_end = 'custom', 200., 1600.
        ex.bar_x, ex.bar_y, ex.bar_scale = .25, .75, .5
        ex.open_after = False
        p.theme.plate.color, p.theme.plate.alpha = '#00ff00', 1.
        p.theme.plate.top_light = p.theme.plate.bottom_shade = 0.
        p.clips = [MediaClip(self.src, 'video', 0, 1000, 600, has_audio=False),
                   MediaClip(self.src, 'video', 800, 0, 600, has_audio=False),
                   MediaClip(self.src, 'audio', 400, 400, 800)]

    def _probe(self, path):
        return json.loads(subprocess.check_output([self.fp, '-v', 'error', '-show_streams', '-of', 'json',
                                                    str(path)], timeout=10))['streams']

    def _frames(self, path):
        data = subprocess.check_output([self.ff, '-v', 'error', '-i', str(path), '-an', '-f', 'rawvideo',
                                        '-pix_fmt', 'rgba', '-'], timeout=15)
        return np.frombuffer(data, dtype='uint8').reshape(-1, 180, 320, 4)

    def test_composite_and_bar_only(self):
        path = str(self.root / '合成.mp4')
        result = export_video(self.p, path, composite=True)
        self.assertEqual(result.frames, 14)
        info = self._probe(path)
        self.assertEqual([s['codec_name'] for s in info], ['h264', 'aac'])
        for stream in info:
            self.assertAlmostEqual(float(stream['duration']), 1.4, delta=.03)
        frames = self._frames(path)
        self.assertEqual(len(frames), 14)
        self.assertTrue((frames[:4, 80, 80, 2] > 225).all())
        self.assertTrue((frames[4:6, 80, 80, :3] < 15).all())
        self.assertTrue((frames[6:12, 80, 80, 0] > 225).all())
        self.assertTrue((frames[12:, 80, 80, :3] < 15).all())
        x, y, w, h = layout_rect(self.p, 320, 180)
        self.assertEqual((x, y, w, h), (40, 128, 160, 10))
        self.assertTrue((frames[:, y + 5, x + 20, 1] > 220).all())
        audio = np.frombuffer(subprocess.check_output([self.ff, '-v', 'error', '-i', path, '-vn', '-ac', '1',
                                                       '-f', 'f32le', '-'], timeout=10), dtype='f')
        self.assertGreater(np.std(audio[48*450:48*550]), .1)
        self.assertLess(np.std(audio[:48*330]), .01)
        self.assertLess(np.std(audio[48*680:]), .01)
        path = str(self.root / '节奏条.mov')
        self.p.export.bar_opacity = .5
        export_video(self.p, path)
        self.assertEqual(len(self._probe(path)), 1)
        alpha = self._frames(path)[0, :, :, 3]
        self.assertEqual(int(alpha[50, 80]), 0)
        self.assertAlmostEqual(int(alpha[y + 5, x + 20]), 128, delta=1)
        self.assertFalse(alpha[:y].any())
        self.assertFalse(alpha[y+h:].any())

    def test_portable_project_to_animated_vertical_video(self):
        from rbar.automation import Automation
        from rbar.keyframes import Keyframe
        from rbar.model import Note
        from rbar.motion import Motion
        from rbar.services.resources import bundle_data, package
        from rbar.services.media import MediaSession
        import shutil

        source = self.root / 'local-source.mp4'
        shutil.copyfile(self.src, source)
        p = self.p
        for clip in p.clips:
            clip.path = str(source)
        p.chart.add_many([Note(400, dur=550), Note(500, 'magenta', 1)])
        p.render.vertical = True
        p.render.motion = Motion(kind='arc', lanes=2)
        p.render.automation = Automation(2000, {'judge': (Keyframe(0, 30), Keyframe(1, 60))})
        p.export.bar_scale = 1.
        p.export.width, p.export.height = 180, 320
        p.export.bar_x = .5
        data, files = bundle_data(p)
        dest = package(self.root, 'portable', data, files, is_cancelled=lambda: False)
        source.rename(self.root / 'offline.mp4')
        restored = Project.load(str(Path(dest, 'BeatBar.rbarproj')))
        decoded = MediaSession.decode(restored.clips[0].path, True, self.ff, True, is_cancelled=lambda: False)
        self.assertTrue(decoded[3].count)
        self.assertTrue(len(decoded[0]))
        for composite, ext in [(True, 'mp4'), (False, 'mov')]:
            path = str(Path(dest, 'vertical.' + ext))
            output = export_video(restored, path, composite=composite)
            self.assertEqual(output.frames, 14)
            stream = self._probe(path)[0]
            self.assertEqual((stream['width'], stream['height']), (180, 320))
        self.assertEqual(layout_rect(restored, 180, 320), (80, 0, 20, 320))

    def test_encoding_options(self):
        ex = self.p.export
        ex.t_end = 800
        ex.video_kbps, ex.audio_kbps = 1500, 128
        for mode, fmt, codec, audio in [('bitrate', 'mkv_hevc', 'hevc', 'aac'),
                                        ('crf', 'webm_vp9', 'vp9', 'opus'),
                                        ('bitrate', 'mov_h264', 'h264', 'aac')]:
            with self.subTest(fmt=fmt):
                ex.video_format, ex.rate_mode, ex.video_crf = fmt, mode, 21
                args = composite_options(ex)
                self.assertIn('1500k' if mode == 'bitrate' else '21', args)
                path = str(self.root / (fmt + VIDEO_FORMATS[fmt].suffix))
                result = export_video(self.p, path, composite=True)
                self.assertEqual(result.frames, 6)
                self.assertEqual([s['codec_name'] for s in self._probe(path)], [codec, audio])
        ex.audio_kbps = 0
        path = str(self.root / 'silent.mov')
        export_video(self.p, path, composite=True)
        self.assertEqual(len(self._probe(path)), 1)
        for fmt in ('mp4_black', 'webm_vp9', 'webm_vp8'):
            args = build_command(fmt, 320, 180, 30, 'fast', 'out', self.ff, kbps=2200)
            self.assertNotIn('-crf', args)
            self.assertEqual(args[args.index('-b:v') + 1], '2200k')

    def test_encoding_ui_switch_and_roundtrip(self):
        win = MainWindow(project=self.p)
        self.addCleanup(win.deleteLater)
        self.addCleanup(win.shutdown)
        frames = np.zeros((1, 90, 160, 4), dtype='uint8')
        win.media.films[self.src] = Filmstrip(self.src, np.array([0.]), frames, 320, 180, 100.)
        dlg = ExportPreview(win)
        self.addCleanup(dlg.reject)
        dlg.show()
        self.assertTrue(dlg.encoding.isHidden())
        dlg.more.click()
        panel = dlg.encoding
        panel.format.setCurrentIndex(panel.format.findData('webm_vp9'))
        self.assertTrue(dlg.path.text().endswith('.webm'))
        self.assertIn('Opus', panel.audio.currentText())
        panel.rate.setCurrentIndex(panel.rate.findData('bitrate'))
        panel.kbps.setValue(18000)
        panel.fps.setValue(60)
        self.assertEqual(dlg.frames, 84)
        dlg.only.click()
        self.assertTrue(dlg.tight)
        self.assertFalse(panel.rate_row.isVisible())
        panel.format.setCurrentIndex(panel.format.findData('webm_vp8'))
        panel.rate.setCurrentIndex(panel.rate.findData('bitrate'))
        panel.kbps.setValue(650)
        dlg.merge.click()
        self.assertFalse(dlg.tight)
        self.assertEqual(panel.kbps.value(), 18000)
        self.assertEqual(dlg.ex.bar_kbps, 650)
        self.assertEqual(dlg.ex.video_format, 'webm_vp9')
        self.assertEqual(dlg.ex, type(dlg.ex).from_dict(dlg.ex.to_dict()))
        self.assertEqual(self.p.export.video_format, 'mp4_h264')

    def test_silent_portrait_and_protection(self):
        self.p.clips.pop()
        self.p.export.width, self.p.export.height = 180, 320
        path = str(self.root / 'portrait.mp4')
        export_video(self.p, path, composite=True)
        streams = self._probe(path)
        self.assertEqual(len(streams), 1)
        self.assertEqual((streams[0]['width'], streams[0]['height']), (180, 320))
        previous = Path(path).read_bytes()
        result = export_video(self.p, path, composite=True, is_cancelled=lambda: True)
        self.assertTrue(result.cancelled)
        self.assertEqual(Path(path).read_bytes(), previous)
        with self.assertRaises(ValueError):
            export_video(self.p, self.src, composite=True)
        with self.assertRaises(ValueError):
            export_video(self.p, self.src)
        self.p.clips[0].path = str(self.root / 'missing.mp4')
        with self.assertRaises(FileNotFoundError):
            export_video(self.p, path, composite=True)
        self.assertEqual(Path(path).read_bytes(), previous)

    def test_preview_stream_seek_and_close(self):
        stream = PreviewStream(self.src, 900, 2000, 320, 180, 10, self.ff)
        try:
            for ms, channel in [(900, 0), (1100, 2)]:
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    frame = stream.image(ms)
                    if frame is not None and frame.pixelColor(40, 40).getRgb()[channel] > 220:
                        break
                    time.sleep(.01)
                else:
                    self.fail('Missing preview frame')
        finally:
            stream.close()
            stream.worker.join(3)
        self.assertFalse(stream.worker.is_alive())

    def test_dialog_gestures_and_cancel(self):
        win = MainWindow(project=self.p)
        self.addCleanup(win.deleteLater)
        self.addCleanup(win.shutdown)
        frames = np.zeros((1, 90, 160, 4), dtype='uint8')
        win.media.films[self.src] = Filmstrip(self.src, np.array([0.]), frames, 320, 180, 100.)
        before = self.p.to_dict()
        win.seek(350)
        dlg = ExportPreview(win)
        dlg.show()
        app.processEvents()
        self.assertTrue(dlg.composite)
        self.assertNotEqual(dlg.path.text(), self.src)
        view = dlg.view
        origin = view.bar().center().toPoint()
        stop = origin + QPoint(55, -75)
        QTest.mousePress(view, Qt.LeftButton, Qt.NoModifier, origin)
        QTest.mouseMove(view, stop)
        QTest.mouseRelease(view, Qt.LeftButton, Qt.NoModifier, stop)
        self.assertLess((view.bar().center().toPoint() - stop).manhattanLength(), 4)
        dlg.scale.setValue(64)
        dlg.opacity.setValue(75)
        dlg.xpos.setValue(32)
        dlg.ypos.setValue(45)
        layout = layout_rect(dlg.project, 320, 180)
        self.assertEqual(layout[:2], (32, 45))
        dlg.slider.setValue(9)
        self.assertEqual(view.t_ms, 1100)
        self.assertEqual(view._active()[2], 300)
        dlg.only.click()
        self.assertFalse(dlg.composite)
        self.assertTrue(dlg.path.text().endswith('.mov'))
        self.assertFalse(view.grab().isNull())
        self.assertTrue(dlg.tight)
        self.assertTrue(dlg.crop.isChecked())
        dlg.strip_box.setCurrentIndex(1)
        self.assertEqual((dlg.ex.width, dlg.ex.height), (1280, 80))
        dlg.crop.click()
        self.assertFalse(dlg.tight)
        dlg.merge.click()
        self.assertFalse(dlg.tight)
        self.assertEqual(layout_rect(dlg.project, 320, 180), layout)
        dlg.path.setText(self.src)
        with patch.object(QMessageBox, 'warning') as warning:
            dlg.accept()
            warning.assert_called_once()
        dlg.reject()
        self.assertEqual(self.p.to_dict(), before)
        self.assertEqual(win.position_ms, 350)
        self.assertFalse(win.doc.dirty)

    def test_preview_to_background_export(self):
        win = MainWindow(project=self.p)
        self.addCleanup(win.deleteLater)
        self.addCleanup(win.shutdown)
        win.settings.ffmpeg = self.ff
        frames = np.zeros((1, 90, 160, 4), dtype='uint8')
        win.media.films[self.src] = Filmstrip(self.src, np.array([0.]), frames, 320, 180, 100.)
        path = str(self.root / 'final-from-preview.mp4')
        captured = []

        def confirm():
            dlg = app.activeModalWidget()
            dlg.xpos.setValue(52)
            dlg.ypos.setValue(32)
            dlg.path.setText(path)
            captured.append(dlg.view.bar())
            dlg.export.click()

        with patch.object(QMessageBox, 'information'), patch.object(QMessageBox, 'critical') as error:
            QTimer.singleShot(0, confirm)
            win.panel_export.btn_export.click()
            self.assertTrue(captured)
            self.assertIsNotNone(win._export_task)
            until = time.monotonic() + 12
            while win._export_task and time.monotonic() < until:
                app.processEvents()
                time.sleep(.005)
            self.assertIsNone(win._export_task)
            error.assert_not_called()
        self.assertEqual(win.doc.project.export.fmt, 'mov_qtrle')
        self.assertNotEqual(win.doc.project.export.output, path)
        self.assertEqual(layout_rect(self.p, 320, 180)[:2], (52, 32))
        rgb = self._frames(path)[0]
        self.assertGreater(rgb[37, 70, 1], 220)
        self.assertLess(rgb[133, 70, 1], 25)

    def test_entry_and_saved_layout(self):
        p = self.p
        p.clips = []
        win = MainWindow(project=p)
        self.addCleanup(win.deleteLater)
        self.addCleanup(win.shutdown)
        calls = []
        def confirm():
            dlg = app.activeModalWidget()
            calls.append((type(dlg), dlg.merge.isEnabled()))
            calls.append(dlg.crop.isChecked())
            dlg.crop.click()
            dlg.xpos.setValue(27)
            dlg.path.setText(str(self.root / 'alpha.mov'))
            dlg.export.click()
        with patch.object(win, '_run_export') as run:
            for action in (win.panel_export.btn_export.click, win._actions['a_export'].trigger):
                QTimer.singleShot(0, confirm)
                action()
                self.assertFalse(run.call_args.args[1])
            self.assertEqual(calls, [(ExportPreview, False), True] * 2)
        restored = Project()
        restored.load_dict(p.to_dict())
        self.assertEqual(layout_rect(restored, 320, 180)[0], 27)
        self.assertEqual(render_frame_image(restored, 200, 320, 180), render_frame_image(p, 200, 320, 180))


if __name__ == '__main__':
    app = QApplication([])
    unittest.main()
