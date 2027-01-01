"""Opening a project must not require a complete filmstrip or display offline tracks."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtWidgets import QApplication
from rbar.audio import find_ffmpeg
from rbar.model import MediaClip, Project
from rbar.services import film_cache
from rbar.ui.mainwindow import MainWindow
from rbar.video import extract_filmstrip


def wait_for(predicate):
    until = time.monotonic() + 12
    while not predicate():
        if time.monotonic() > until:
            raise AssertionError('Timed out waiting for media')
        app.processEvents()
        time.sleep(.005)


class MediaCacheTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = patch.dict(os.environ, RBAR_CONFIG_DIR=folder.name)
        env.start()
        self.addCleanup(env.stop)
        self.path = str(Path(folder.name) / '测试.mp4')
        subprocess.run([find_ffmpeg(), '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=s=160x90:r=12:d=4',
                        '-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo', '-t', '4', self.path], check=True)
        self.win = MainWindow()
        self.win.silent = True
        self.win.a_spec.setChecked(False)
        self.addCleanup(self.win.deleteLater)
        self.addCleanup(self.win.shutdown)

    def project(self):
        p = Project()
        p.clips = [MediaClip(self.path, 'video', duration_ms=4000, has_audio=False),
                   MediaClip(self.path, 'audio', duration_ms=4000)]
        return p

    def test_cache_and_early_playback(self):
        w = self.win
        started, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def slow(*args, **kwargs):
            started.set()
            release.wait(10)
            return extract_filmstrip(*args, **kwargs)

        with patch('rbar.services.media.extract_filmstrip', side_effect=slow):
            w.import_media(self.path, 'replace')
            wait_for(lambda: started.is_set() and not w.media.mix_task and not w.engine._pcm_task)
            self.assertTrue(w.media.films[self.path].pending)
            self.assertIsNotNone(w.engine.samples)
            self.assertTrue(w.timeline._video_h())
            self.assertIsNotNone(w.refvideo.frame_image()[1])
            release.set()
            wait_for(lambda: not w.media.film_task)
        entry = film_cache.key(self.path)
        self.assertTrue(entry.is_file())
        with patch('rbar.services.media.extract_filmstrip', side_effect=AssertionError), \
                patch('rbar.services.media.probe_video', side_effect=AssertionError):
            w.set_project(self.project())
            wait_for(lambda: not w.media.restoring and not w.media.mix_task)
            self.assertEqual(w.media.films[self.path].count, 48)
        stat = os.stat(self.path)
        os.utime(self.path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2000000000))
        self.assertNotEqual(entry, film_cache.key(self.path))
        entry.write_bytes(b'broken')
        self.assertIsNone(film_cache.read(self.path, entry))
        w._clear_film_cache()
        self.assertFalse(entry.exists())
        self.assertTrue(Path(self.path).exists())

    def test_missing_and_failed_video_keep_audio(self):
        w = self.win
        p = self.project()
        p.clips.append(MediaClip('missing.mp4', 'video', duration_ms=500))
        with patch('rbar.services.media.decode_frame', side_effect=RuntimeError('no frames')):
            w.set_project(p)
            wait_for(lambda: not w.media.restoring and not w.media.mix_task)
        self.assertTrue(w.media.restore_failures)
        self.assertTrue(w.timeline._audio_h())
        self.assertFalse(w.timeline._video_h())
        self.assertTrue(w.refvideo.isHidden())
        self.assertEqual(len(p.video_clips), 2)
        self.assertFalse(w.doc.dirty)

    def test_late_film_never_revives_deleted_track(self):
        w = self.win
        started, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def slow(*args, **kwargs):
            started.set()
            release.wait(10)
            return extract_filmstrip(*args, **kwargs)

        with patch('rbar.services.media.extract_filmstrip', side_effect=slow):
            w.set_project(self.project())
            wait_for(started.is_set)
            w.set_project(Project())
            release.set()
            wait_for(lambda: not w.media.children())
        self.assertFalse(w.media.films)
        self.assertFalse(w.timeline._video_h())
        self.assertFalse(w.media.sources)


if __name__ == '__main__':
    app = QApplication([])
    unittest.main()
