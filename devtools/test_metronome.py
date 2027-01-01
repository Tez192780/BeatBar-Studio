"""Verify live metronome mixing without a physical output device."""
import sys
from pathlib import Path
import unittest
from unittest.mock import patch

import numpy as np
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rbar.audio.device import _PCMDevice
from rbar.audio.mixer import mix_metronome
from rbar.ui.mainwindow import MainWindow


class ClickTest(unittest.TestCase):
    def test_split_buffers_and_rate(self):
        reference = None
        for rate in (.5, 1., 1.5):
            data = np.zeros((48000, 2), dtype=np.int16)
            beats = (0., 240., 387.)
            expected = data.copy()
            mix_metronome(expected, 48000, rate, beats)
            device = _PCMDevice(data, beats=beats, rate=rate)
            chunks = b''.join(device.readData(1024) for _ in range(200))
            self.assertEqual(chunks, expected.tobytes())
            self.assertFalse(data.any())
            start = round(.240 * 48000 / rate)
            click = expected[start:start + 1500]
            self.assertGreater(np.max(click), 12000)
            if reference is not None:
                np.testing.assert_array_equal(click, reference)
            reference = click
            device.set_pos(4 * (start + 100))
            self.assertEqual(device.readData(80), click[100:120].tobytes())
            device.beats = ()
            self.assertEqual(device.readData(80), bytes(80))
        silent = _PCMDevice(None, frames=48000, beats=(0.,))
        self.assertNotEqual(silent.readData(128), bytes(128))

    def test_live_toggle_does_not_rebuild_or_clear_loop(self):
        window = MainWindow()
        try:
            engine = window.engine
            self.assertFalse(hasattr(window, 'chk_loop'))
            window.seek(1000)
            window.set_loop_here()
            window.seek(3000)
            window.set_loop_here()
            self.assertTrue(window.doc.state.loop_on)
            window.timeline._clear_loop()
            self.assertFalse(window.doc.state.loop_on)
            with patch.object(engine, '_rebuild') as rebuild, patch.object(engine, 'play') as play:
                window.chk_meta.click()
                window.play()
                self.assertGreater(play.call_args.kwargs['click_end_ms'], 3000)
                engine.set_beats([0., 500., 500., 1000.])
                self.assertEqual(engine._beats_ms, [0., 500., 1000.])
                window.chk_meta.click()
                rebuild.assert_not_called()
        finally:
            window.shutdown()
            window.deleteLater()


if __name__ == '__main__':
    app = QApplication([])
    unittest.main()
