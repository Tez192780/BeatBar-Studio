"""Per-effect controls. Slider gestures produce one undo entry on release."""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QComboBox, QDoubleSpinBox, QFormLayout, QWidget

from ...effect_types import EASINGS, EFFECT_TYPES, GLOBAL_EFFECTS, LAYERS, NOTE_EFFECTS
from ...i18n import tr
from ...theme import SHAPE_LABELS
from ..widgets import FloatSlider, _row


class EffectControls(QWidget):
    edited = Signal(str, object, bool)
    finished = Signal()

    def __init__(self, spec, theme):
        super().__init__()
        self.spec = spec
        form = QFormLayout(self)
        form.setContentsMargins(0, 4, 0, 2)
        form.setVerticalSpacing(7)
        if spec.kind not in GLOBAL_EFFECTS:
            form.addRow(tr('绘制层级'), self._choice('layer', LAYERS))
        form.addRow(tr('缓动'), self._choice('easing', EASINGS))
        form.addRow(tr('淡入 / 淡出'), _row(self._time('fade_in'), self._time('fade_out')))
        if spec.kind in NOTE_EFFECTS:
            choices = {'': tr('全部音符')}
            choices.update({key: theme.styles[key].name for key in theme.active_rows()})
            if spec.note_type and spec.note_type not in choices:
                choices[spec.note_type] = spec.note_type
            form.addRow(tr('音符类型'), self._choice('note_type', choices, translate=False))
        if spec.kind == 'crystal':
            form.addRow(tr('粒子形状'), self._choice('particle_shape', SHAPE_LABELS))
        if spec.kind not in EFFECT_TYPES:
            return
        values = spec.parameters()
        for key, control in EFFECT_TYPES[spec.kind].controls.items():
            decimals = 0 if control.step == 1 else 2
            if key == 'seed':
                field = QDoubleSpinBox()
                field.setRange(control.low, control.high)
                field.setDecimals(0)
                field.setValue(values[key])
                field.editingFinished.connect(self.finished.emit)
            else:
                field = FloatSlider(control.low, control.high, values[key], control.step, decimals, control.suffix)
                field.spin.editingFinished.connect(self.finished.emit)
                field.slider.sliderReleased.connect(self.finished.emit)
            field.setObjectName(key)
            field.valueChanged.connect(lambda v, name=key, widget=field: self._parameter(name, v, widget))
            form.addRow(tr(control.label), field)

    def _choice(self, attr, labels, *, translate=True):
        combo = QComboBox()
        combo.setObjectName(attr)
        for value, label in labels.items():
            combo.addItem(tr(label) if translate else label, value)
        combo.setCurrentIndex(max(0, combo.findData(getattr(self.spec, attr))))
        combo.currentIndexChanged.connect(lambda: self.edited.emit(attr, combo.currentData(), True))
        return combo

    def _time(self, attr):
        field = QDoubleSpinBox()
        field.setObjectName(attr)
        field.setRange(0, 20000)
        field.setDecimals(0)
        field.setSingleStep(10)
        field.setSuffix(' ms')
        field.setValue(getattr(self.spec, attr))
        field.valueChanged.connect(lambda value: self.edited.emit(attr, value, False))
        field.editingFinished.connect(self.finished.emit)
        return field

    def _parameter(self, key, value, field):
        params = self.spec.params.copy()
        params[key] = EFFECT_TYPES[self.spec.kind].controls[key].normalized(value)
        instant = isinstance(field, FloatSlider) and not (field.slider.isSliderDown() or field.spin.hasFocus())
        self.edited.emit('params', params, instant)
