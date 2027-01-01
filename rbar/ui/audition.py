"""Short, local click preview without changing the editor's transport or metronome."""
import numpy as np
from PySide6.QtWidgets import QPushButton

from ..audio import AudioEngine
from ..i18n import tr


class AuditionButton(QPushButton):
    def __init__(self, dialog, engine, volume, excerpt, error):
        super().__init__(tr('试听'), dialog)
        self.engine, self.volume = engine, volume
        self.excerpt, self.error = excerpt, error
        self.player = None
        self.clicked.connect(self._toggle)
        dialog.finished.connect(self._shutdown)

    def _toggle(self):
        if self.player and (self.player.playing or self.player.play_pending):
            self.stop()
            return
        if not self.player:
            self.player = AudioEngine(self)
            self.player.set_volume(self.volume)
            self.player.set_metronome(True)
            self.player.finished.connect(self.stop)
            self.player.error.connect(self.stop)
            self.player.error.connect(self.error)
        start, end, notes = self.excerpt()
        sr = self.engine.sr
        frames = max(1, round(min(15000, end - start + 100) * sr / 1000))
        samples = np.zeros((frames, 2), dtype=np.float32)
        if self.engine.samples is not None:
            first = round(start * sr / 1000)
            audio = self.engine.samples[first:first + frames]
            samples[:len(audio)] = audio * .6
        self.player.begin_mix('audition', frames, sr, 0)
        self.player.set_beats(sorted({n.t - start for n in notes if 0 <= n.t - start < 15000}))
        self.player.install_mix(samples)
        self.player.play(0)
        self.setText(tr('停止'))

    def stop(self):
        if self.player:
            self.player.stop()
            self.setText(tr('试听'))

    def _shutdown(self):
        if self.player:
            self.player.shutdown()
            self.player = None
