"""特效面板。"""

from __future__ import annotations

from PySide6.QtCore import QElapsedTimer, QEvent, QSignalBlocker, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout,
    QLabel, QMessageBox, QPushButton, QVBoxLayout, QWidget,
)
from ...core.effect_rules import load_group, save_group
from ...core.effects import copy_selected
from ...doc import Doc
from ...effect_types import GLOBAL_EFFECTS, NOTE_EFFECTS
from ...i18n import tr, trf
from ...keyframes import COMMON, channels
from ...model import EFFECT_DEFAULT_DUR, EFFECT_KINDS, EffectCue, EffectSpec
from ...storage import write_json
from ..keyframe_dialog import KeyframeDialog
from ..widgets import ColorButton, _scroll, _row, _clear_layout
from .effect_controls import EffectControls


class EffectPanel(QWidget):
    """右侧「特效」页：编辑特效轨上当前选中的特效点。

    一个特效点（EffectCue）可以同时挂多条特效（EffectSpec）；
    「判定点扩散」「全屏闪白」等都在这里配置。
    """

    changed = Signal()             # 数据已改，时间轴 / 预览需要重画
    specSelected = Signal()
    batchRequested = Signal()
    editingAnimation = Signal()
    createRequested = Signal()     # 在播放头处新建（主窗口负责统一快照）

    def __init__(self, doc: Doc, parent=None):
        super().__init__(parent)
        self.doc = doc
        self._loading = False
        self._pend: dict | None = None
        self._pend_label = "编辑特效"
        self._spec_sig: tuple = ()
        self._duration_fields: list[QDoubleSpinBox] = []
        self._clock = QElapsedTimer()
        self._expanded: set[EffectSpec] = set()
        self._reveal_timer = QTimer(self)
        self._reveal_timer.setSingleShot(True)
        self._reveal_timer.timeout.connect(self._reveal_spec)

        inner = QWidget()
        root = QVBoxLayout(inner)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(8)

        self.lbl_title = QLabel()
        self.lbl_title.setWordWrap(True)
        self.lbl_title.setStyleSheet("color:#c9a8ff;")
        root.addWidget(self.lbl_title)

        bar = QHBoxLayout()
        self.btn_new = QPushButton(tr("在播放头新建"))
        self.btn_new.clicked.connect(self.createRequested.emit)
        self.btn_del = QPushButton(tr("删除特效点"))
        self.btn_del.clicked.connect(self.delete_current)
        bar.addWidget(self.btn_new)
        bar.addWidget(self.btn_del)
        root.addLayout(bar)
        self.batch = QPushButton(tr("批量添加特效…"))
        self.batch.clicked.connect(self.batchRequested.emit)
        self.save_group = QPushButton(tr("保存组合…"))
        self.save_group.clicked.connect(self._save_group)
        root.addWidget(_row(self.batch, self.save_group))

        self.box_cue = QGroupBox(tr("特效点"))
        f = QFormLayout(self.box_cue)
        self.sp_t = QDoubleSpinBox()
        self.sp_t.setRange(0, 3600000)
        self.sp_t.setDecimals(0)
        self.sp_t.setSuffix(" ms")
        self.sp_t.valueChanged.connect(self._apply_t)
        self.sp_t.editingFinished.connect(lambda: self._end_edit("移动特效点"))
        self.loop_button = QPushButton(tr("循环预览"))
        self.loop_button.setCheckable(True)
        self.loop_button.toggled.connect(self._start_loop)
        self.loop_button.setToolTip(tr("在下方预览区循环播放这组特效，播放头保持原位"))
        f.addRow(tr("时间"), _row(self.sp_t, self.loop_button))
        root.addWidget(self.box_cue)

        self.box_specs = QGroupBox(tr("包含的特效"))
        sv = QVBoxLayout(self.box_specs)
        sv.setSpacing(6)
        self.spec_box = QVBoxLayout()
        self.spec_box.setSpacing(6)
        sv.addLayout(self.spec_box)
        add = QHBoxLayout()
        self.cb_kind = QComboBox()
        for key, label in EFFECT_KINDS.items():
            self.cb_kind.addItem(tr(label), key)
        b_add = QPushButton(tr("添加"))
        b_add.clicked.connect(self.add_spec)
        add.addWidget(self.cb_kind, 1)
        add.addWidget(b_add)
        sv.addLayout(add)
        root.addWidget(self.box_specs)

        tip = QLabel(tr("拖菱形移动整组，拖色条移动单条，拖右端调整该条时长。Alt 临时关闭吸附。"))
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#8b949e;")
        root.addWidget(tip)
        root.addStretch(1)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.scroll = _scroll(inner)
        lay.addWidget(self.scroll)
        self.refresh()

    # ------------------------------------------------------------- 基础
    def _cue(self):
        cues = self.doc.project.effects
        idx = int(getattr(self.doc.state, "selected_effect", -1))
        if 0 <= idx < len(cues):
            return cues[idx]
        return None

    def _start_loop(self, active: bool) -> None:
        if active:
            self._clock.start()

    def preview_position(self) -> float:
        cue = self._cue()
        if cue is None:
            self.loop_button.setChecked(False)
            return 0.0
        duration = self.doc.project.cue_duration(cue)
        return cue.t + self._clock.elapsed() % (duration + 250)

    def hideEvent(self, event):
        self.loop_button.setChecked(False)
        super().hideEvent(event)

    def _spec_sig_now(self) -> tuple:
        cue = self._cue()
        if cue is None:
            return ()
        choices = ()
        if any(s.kind in NOTE_EFFECTS for s in cue.specs):
            theme = self.doc.project.theme
            choices = tuple((key, theme.styles[key].name) for key in theme.active_rows())
        return (choices, self.doc.project.effect_audio is not None,
                tuple((s.kind, id(s), bool(s.beats)) for s in cue.specs))

    # ------------------------------------------------------------- 撤销
    def _begin_edit(self, label: str) -> None:
        if self._pend is None:
            self._pend = self.doc.effect_snapshot()
        self._pend_label = label

    def cancel_edit(self):
        self._pend = None

    def finish_edit(self):
        self._end_edit()

    def _end_edit(self, label: str = "") -> None:
        if self._pend is None:
            return
        before, self._pend = self._pend, None
        self.doc.commit_external(label or self._pend_label, before)
        self.changed.emit()

    def _live(self) -> None:
        """连续编辑只重画；editingFinished 一次性提交历史和脏状态。"""
        self.doc.project.invalidate_effects()
        self.changed.emit()
        self._refresh_title()

    # ------------------------------------------------------------- 刷新
    def refresh(self) -> None:
        """完整重建（切换选中特效点 / 结构变化时）。"""
        self._loading = True
        cue = self._cue()
        has = cue is not None
        if not has:
            self.loop_button.setChecked(False)
        self.save_group.setEnabled(has)
        self.btn_del.setEnabled(has)
        self.box_cue.setEnabled(has)
        self.box_specs.setEnabled(has)
        if cue is not None:
            self.sp_t.blockSignals(True)
            self.sp_t.setValue(float(cue.t))
            self.sp_t.blockSignals(False)
        self._rebuild_specs(cue)
        self._loading = False
        self._refresh_title()
        self._highlight_spec()
        if self.doc.state.selected_spec >= 0:
            self._reveal_timer.start(0)

    def sync(self) -> None:
        """轻量同步：只在特效列表结构变了时才重建控件。"""
        cue = self._cue()
        if self._spec_sig_now() != self._spec_sig:
            self.refresh()
            return
        if cue is not None:
            self.sp_t.blockSignals(True)
            self.sp_t.setValue(float(cue.t))
            self.sp_t.blockSignals(False)
            for field, spec in zip(self._duration_fields, cue.specs):
                with QSignalBlocker(field):
                    field.setValue(spec.beats or spec.dur_ms)
        self._refresh_title()

    def _reveal_spec(self) -> None:
        index = self.doc.state.selected_spec
        if 0 <= index < self.spec_box.count():
            self.scroll.ensureWidgetVisible(self.spec_box.itemAt(index).widget(), 0, 8)

    def _highlight_spec(self) -> None:
        for i in range(self.spec_box.count()):
            box = self.spec_box.itemAt(i).widget()
            state = self.doc.state
            border = "#ffd166" if state.effect_selected(state.selected_effect, i) else "#333a42"
            box.setStyleSheet(f"QGroupBox {{ margin-top:0; padding-top:0; border:1px solid {border}; }}")

    def eventFilter(self, obj, event):
        if not self._loading and event.type() in (QEvent.MouseButtonPress, QEvent.FocusIn):
            index = obj.property("specIndex")
            if index is not None and (index != self.doc.state.selected_spec or self.doc.state.extra_effects):
                self.doc.state.select_effects([(self.doc.state.selected_effect, index)])
                self.doc.clear_selection()
                self._highlight_spec()
                self._refresh_title()
                self.specSelected.emit()
        return super().eventFilter(obj, event)

    def _refresh_title(self) -> None:
        cue = self._cue()
        cues = self.doc.project.effects
        self.btn_del.setEnabled(cue is not None)
        if cue is None:
            self.lbl_title.setText(
                trf("未选中特效点（工程里共 {n} 个）。双击时间轴「特效轨」空白处新建。",
                    n=len(cues)))
            return
        if self.doc.state.extra_effects:
            self.lbl_title.setText(trf("已选中 {n} 条特效", n=len(self.doc.state.extra_effects) + 1))
            return
        self.lbl_title.setText(
            trf("特效点 #{i} @ {t:.2f}s · {n} 条特效",
                i=int(self.doc.state.selected_effect) + 1,
                t=float(cue.t) / 1000.0, n=len(cue.specs)))

    def _rebuild_specs(self, cue) -> None:
        self._duration_fields.clear()
        _clear_layout(self.spec_box)
        self._spec_sig = self._spec_sig_now()
        if cue is None:
            self._expanded.clear()
            return
        self._expanded.intersection_update(cue.specs)
        for i, spec in enumerate(list(cue.specs)):
            self.spec_box.addWidget(self._spec_widget(cue, i, spec))

    def _spec_widget(self, cue, i: int, spec) -> QWidget:
        box = QGroupBox()
        f = QFormLayout(box)
        kind = QComboBox()
        for key, label in EFFECT_KINDS.items():
            kind.addItem(tr(label), key)
        if kind.findData(spec.kind) < 0:
            kind.addItem(spec.kind, spec.kind)
        kind.setCurrentIndex(kind.findData(spec.kind))
        enabled = QCheckBox(trf("特效 {n}", n=i + 1))
        enabled.setToolTip(tr("启用特效"))
        enabled.setChecked(spec.enabled)
        enabled.toggled.connect(lambda value: self._set_spec(spec, "enabled", value, True))
        f.addRow(enabled, kind)
        sp_dur = QDoubleSpinBox()
        self._duration_fields.append(sp_dur)
        sp_dur.setDecimals(3 if spec.beats else 0)
        sp_dur.setRange(.001 if spec.beats else 1, 64 if spec.beats else 86400000)
        sp_dur.setSingleStep(.25 if spec.beats else 10)
        sp_dur.setValue(spec.beats or spec.dur_ms)
        sp_dur.valueChanged.connect(lambda v: self._set_duration(cue, spec, v))
        sp_dur.editingFinished.connect(lambda: self._end_edit("修改特效时长"))
        units = QComboBox()
        units.setObjectName("duration_unit")
        units.setFixedWidth(86)
        units.addItem("ms", "ms")
        units.addItem(tr("拍"), "beats")
        units.setCurrentIndex(int(bool(spec.beats)))
        units.currentIndexChanged.connect(lambda: self._switch_unit(cue, spec, units.currentData()))
        f.addRow(tr("时长"), _row(sp_dur, units))
        sp_int = QDoubleSpinBox()
        sp_int.setRange(0.0, 3.0)
        sp_int.setSingleStep(0.05)
        sp_int.setDecimals(2)
        sp_int.setValue(float(spec.intensity))
        sp_int.valueChanged.connect(lambda v: self._set_spec(spec, "intensity", float(v)))
        sp_int.editingFinished.connect(lambda: self._end_edit("修改特效强度"))
        f.addRow(tr("强度"), sp_int)
        if spec.kind not in GLOBAL_EFFECTS:
            color = ColorButton(spec.color)
            color.colorChanged.connect(lambda value: self._set_spec(spec, "color", value, True))
            f.addRow(tr("颜色"), color)
        if spec.kind == "spectrum" and self.doc.project.effect_audio is None:
            hint = QLabel(tr("频谱律动使用工程混音，请先导入音频。"))
            hint.setWordWrap(True)
            f.addRow(hint)
        kind.currentIndexChanged.connect(lambda: self._change_kind(spec, kind.currentData()))
        details = EffectControls(spec, self.doc.project.theme)
        details.edited.connect(lambda attr, value, instant: self._set_spec(spec, attr, value, instant))
        details.finished.connect(self.finish_edit)
        expand = QPushButton(tr("调节参数"))
        expand.setCheckable(True)
        expand.setChecked(spec in self._expanded)
        details.setVisible(expand.isChecked())
        expand.toggled.connect(details.setVisible)
        expand.toggled.connect(lambda on: self._expand(spec, on))
        reset = QPushButton(tr("恢复默认"))
        reset.clicked.connect(lambda: self._replace(cue, i, EffectSpec.from_dict({"kind": spec.kind})))
        remove = QPushButton(tr("移除"))
        remove.setEnabled(len(cue.specs) > 1)
        remove.clicked.connect(lambda: self.remove_spec(spec))
        keys = QPushButton(tr("关键帧…"))
        keys.setEnabled(spec.kind in EFFECT_KINDS)
        keys.clicked.connect(lambda: self._keyframes(cue, i))
        f.addRow(_row(expand, keys, reset, remove))
        f.addRow(details)
        save = QPushButton(tr("保存特效预设…"))
        save.clicked.connect(lambda: self._save_preset(spec))
        load = QPushButton(tr("载入预设…"))
        load.clicked.connect(lambda: self._load_preset(cue, i))
        details.layout().addRow(_row(save, load))
        for widget in (box, *box.findChildren(QWidget)):
            widget.setProperty("specIndex", i)
            widget.installEventFilter(self)
        return box

    # ------------------------------------------------------------- 编辑
    def _expand(self, spec, expanded: bool) -> None:
        if expanded:
            self._expanded.add(spec)
        else:
            self._expanded.discard(spec)

    def _replace(self, cue, index, replacement):
        self.finish_edit()
        before = self.doc.effect_snapshot()
        if cue.specs[index] in self._expanded:
            self._expanded.add(replacement)
        cue.specs[index] = replacement
        self.doc.commit_external("修改特效参数", before)
        self.sync()
        self.changed.emit()

    def _keyframes(self, cue, index):
        self.finish_edit()
        self.loop_button.setChecked(False)
        self.editingAnimation.emit()
        dialog = KeyframeDialog(self.doc.project, cue, cue.specs[index], self)
        if dialog.exec() == QDialog.Accepted and dialog.spec.tracks != cue.specs[index].tracks:
            self._replace(cue, index, dialog.spec)
        dialog.deleteLater()

    def _save_preset(self, spec):
        path, _ = QFileDialog.getSaveFileName(self, tr("保存特效预设…"), tr(spec.label()) + ".rbarfx",
                                              "BeatBar-Studio (*.rbarfx)")
        if not path:
            return
        if not path.lower().endswith(".rbarfx"):
            path += ".rbarfx"
        try:
            write_json(path, {"app": "rbar-effect", "version": 1, "spec": spec.to_dict()})
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, tr("保存特效预设…"), str(exc))

    def _save_group(self):
        self.finish_edit()
        cue = self._cue()
        if cue is None:
            return
        if self.doc.state.extra_effects:
            cues = [EffectCue.from_dict(item) for item in copy_selected(self.doc)]
        else:
            cues = [cue]
        path, _ = QFileDialog.getSaveFileName(self, tr("保存组合…"), "", "BeatBar-Studio (*.rbarfx)")
        if path:
            try:
                save_group(path if path.lower().endswith(".rbarfx") else path + ".rbarfx", cues)
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, tr("保存组合…"), str(exc))

    def _load_preset(self, cue, index):
        path, _ = QFileDialog.getOpenFileName(self, tr("载入预设…"), "", "BeatBar-Studio (*.rbarfx)")
        if not path:
            return
        try:
            group = load_group(path)
        except (OSError, ValueError, TypeError, KeyError, OverflowError):
            QMessageBox.warning(self, tr("载入预设…"), tr("无效的特效预设"))
            return
        if len(group) != 1 or len(group[0].specs) != 1:
            QMessageBox.information(self, tr("载入预设…"), tr("请在「批量添加特效」中载入组合预设。"))
            return
        self._replace(cue, index, group[0].specs[0])

    def _set_duration(self, cue, spec, value):
        if spec.beats:
            self._begin_edit("修改特效时长")
            spec.beats = value
            spec.dur_ms = self.doc.project.effect_duration(cue, spec)
            self._live()
        else:
            self._set_spec(spec, "dur_ms", value)

    def _switch_unit(self, cue, spec, unit):
        self.finish_edit()
        before = self.doc.effect_snapshot()
        duration = self.doc.project.effect_duration(cue, spec)
        spec.beats = self.doc.project.effect_beats(cue.t, duration) if unit == "beats" else 0.0
        spec.dur_ms = duration
        self.doc.commit_external("修改特效时长", before)
        self.sync()
        self.changed.emit()

    def _apply_t(self, *_) -> None:
        if self._loading:
            return
        cue = self._cue()
        if cue is None:
            return
        self._begin_edit("移动特效点")
        cue.t = float(self.sp_t.value())
        self.doc.project.sort_effects()
        self.doc.state.selected_effect = self.doc.project.effects.index(cue)
        self.doc.state.extra_effects.clear()
        self._live()

    def _set_spec(self, spec, attr: str, value, one_shot: bool = False) -> None:
        if self._loading:
            return
        if one_shot:
            self.finish_edit()
            before = self.doc.effect_snapshot()
            setattr(spec, attr, value)
            self.doc.commit_external("修改特效参数", before)
            self.changed.emit()
            return
        self._begin_edit("编辑特效")
        setattr(spec, attr, value)
        self._live()

    def _change_kind(self, spec, kind: str) -> None:
        cue = self._cue()
        if self._loading or not cue or spec not in cue.specs or kind == spec.kind:
            return
        self.finish_edit()
        before = self.doc.effect_snapshot()
        spec.kind = kind
        spec.params = {}
        shared = COMMON.keys() & channels(kind).keys() if kind in EFFECT_KINDS else set()
        spec.tracks = {key: points for key, points in spec.tracks.items() if key in shared}
        spec.note_type = ""
        spec.particle_shape = "diamond"
        self.doc.commit_external("修改特效类型", before)
        self.sync()
        self.changed.emit()

    def add_spec(self) -> None:
        cue = self._cue()
        if cue is None:
            return
        kind = self.cb_kind.currentData() or "flash"
        spec = EffectSpec(kind, EFFECT_DEFAULT_DUR[kind])
        self.finish_edit()
        before = self.doc.effect_snapshot()
        cue.specs.append(spec)
        self.doc.state.select_effects([(self.doc.state.selected_effect, len(cue.specs) - 1)])
        self.doc.commit_external("添加特效", before)
        self.sync()
        self.specSelected.emit()
        self.changed.emit()

    def remove_spec(self, spec) -> None:
        cue = self._cue()
        if cue is None or len(cue.specs) <= 1:
            return
        self.finish_edit()
        before = self.doc.effect_snapshot()
        index = cue.specs.index(spec)
        cue.specs.remove(spec)
        self.doc.state.select_effects([(self.doc.state.selected_effect, min(index, len(cue.specs) - 1))])
        self.doc.commit_external("移除特效", before)
        self.sync()
        self.specSelected.emit()
        self.changed.emit()

    def delete_selected_spec(self) -> None:
        cue = self._cue()
        index = self.doc.state.selected_spec
        if cue is None or not 0 <= index < len(cue.specs):
            return
        if len(cue.specs) == 1:
            self.delete_current()
        else:
            self.remove_spec(cue.specs[index])

    def delete_current(self) -> None:
        cue = self._cue()
        if cue is None:
            return
        self.finish_edit()
        before = self.doc.effect_snapshot()
        self.doc.project.effects.remove(cue)
        self.doc.state.select_effects(())
        self.doc.commit_external("删除特效点", before)
        self.sync()
        self.changed.emit()

    def create(self, t_ms: float) -> int:
        """在 t_ms 处新建一个特效点（默认带一条「全屏闪白」）。"""
        cue = EffectCue(float(t_ms))
        self.cb_kind.setCurrentIndex(self.cb_kind.findData("flash"))

        self.finish_edit()
        before = self.doc.effect_snapshot()
        self.doc.clear_selection()
        self.doc.project.effects.append(cue)
        self.doc.project.sort_effects()
        self.doc.state.select_effects([(self.doc.project.effects.index(cue), 0)])
        self.doc.commit_external("新建特效点", before)
        self.sync()
        self.specSelected.emit()
        self.changed.emit()
        return int(self.doc.state.selected_effect)
