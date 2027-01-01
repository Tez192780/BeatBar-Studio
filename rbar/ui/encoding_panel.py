"""Small optional encoding panel shared by the two export-preview modes."""
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QComboBox, QFormLayout, QLabel, QSpinBox, QWidget

from ..encoding import AUDIO_RATES, BAR_BITRATE, VIDEO_FORMATS, suffix
from ..i18n import tr
from .widgets import _row


BAR_LABELS = {
    'mov_qtrle': 'MOV · QuickTime RLE', 'mov_prores': 'MOV · ProRes 4444',
    'webm_vp9': 'WebM · VP9 Alpha', 'webm_vp8': 'WebM · VP8 Alpha',
    'png_seq': 'PNG', 'mp4_black': 'MP4 · H.264',
}


def _number(low, high, value, unit='', step=1):
    field = QSpinBox()
    field.setRange(low, high)
    field.setValue(value)
    field.setSingleStep(step)
    field.setSuffix(unit)
    field.setKeyboardTracking(False)
    return field


class EncodingPanel(QWidget):
    changed = Signal(str, str)

    def __init__(self, ex, composite, has_audio):
        super().__init__()
        self.ex, self.has_audio = ex, has_audio
        form = QFormLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        self.format = QComboBox()
        self.fps = _number(1, 240, ex.fps, ' fps')
        self.quality = QComboBox()
        for key, label in [('fast', tr('快速')), ('balanced', tr('标准')), ('high', tr('高质量'))]:
            self.quality.addItem(label, key)
        self.quality.setCurrentIndex(max(0, self.quality.findData(ex.quality)))
        form.addRow(tr('格式'), _row(self.format, self.fps, self.quality))
        self.rate = QComboBox()
        self.kbps = _number(100, 500000, ex.video_kbps, ' kbps', 500)
        self.crf = _number(1, 51, ex.video_crf)
        self.crf.setToolTip(tr('数值越小，画质越高，文件通常越大。'))
        self.audio_title = QLabel(tr('音频'))
        self.audio = QComboBox()
        self.rate_row = _row(self.rate, self.kbps, self.crf, self.audio_title, self.audio)
        form.addRow(tr('码率控制'), self.rate_row)
        self.form = form
        self.set_mode(composite)
        for field in (self.format, self.rate, self.audio, self.quality):
            field.currentIndexChanged.connect(self._apply)
        for field in (self.fps, self.kbps, self.crf):
            field.valueChanged.connect(self._apply)

    def set_mode(self, composite):
        self.composite = composite
        self.loading = True
        ex = self.ex
        self.format.clear()
        if composite:
            for key, spec in VIDEO_FORMATS.items():
                self.format.addItem(spec.label, key)
        else:
            for key, label in BAR_LABELS.items():
                self.format.addItem(label, key)
        self.format.setCurrentIndex(self.format.findData(ex.video_format if composite else ex.fmt))
        self.rate.clear()
        self.rate.addItem(tr('自动'), 'auto')
        if composite:
            self.rate.addItem(tr('恒定质量 · CRF'), 'crf')
        self.rate.addItem(tr('目标平均码率'), 'bitrate')
        mode = ex.rate_mode if composite else ('bitrate' if ex.bar_kbps else 'auto')
        self.rate.setCurrentIndex(self.rate.findData(mode))
        self.kbps.setValue(ex.video_kbps if composite else ex.bar_kbps or 4000)
        self._audio_options()
        self._visibility()
        self.loading = False

    def _audio_options(self):
        codec = 'Opus' if VIDEO_FORMATS[self.ex.video_format].audio == 'libopus' else 'AAC'
        self.audio.blockSignals(True)
        self.audio.clear()
        for kbps in AUDIO_RATES:
            self.audio.addItem(f'{codec} · {kbps} kbps' if kbps else tr('不导出音频'), kbps)
        self.audio.setCurrentIndex(self.audio.findData(self.ex.audio_kbps))
        self.audio.blockSignals(False)

    def _visibility(self):
        self.form.setRowVisible(self.rate_row, self.composite or self.ex.fmt in BAR_BITRATE)
        self.quality.setVisible(self.composite or self.ex.fmt != 'mov_qtrle')
        self.kbps.setVisible(self.rate.currentData() == 'bitrate')
        self.crf.setVisible(self.rate.currentData() == 'crf')
        self.audio.setVisible(self.composite and self.has_audio)
        self.audio_title.setVisible(self.composite and self.has_audio)

    def _apply(self):
        if self.loading:
            return
        ex = self.ex
        old = suffix(ex, self.composite)
        ex.fps = self.fps.value()
        ex.quality = self.quality.currentData()
        if self.composite:
            ex.audio_kbps = self.audio.currentData()
            if ex.video_format != self.format.currentData():
                ex.video_format = self.format.currentData()
                self._audio_options()
            ex.rate_mode = self.rate.currentData()
            ex.video_kbps = self.kbps.value()
            ex.video_crf = self.crf.value()
        else:
            ex.fmt = self.format.currentData()
            ex.bar_kbps = self.kbps.value() if self.rate.currentData() == 'bitrate' else 0
        self._visibility()
        self.changed.emit(old, suffix(ex, self.composite))
