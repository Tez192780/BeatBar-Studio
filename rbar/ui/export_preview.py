"""Export is a preview-first operation. Work on a draft until the user confirms."""
from __future__ import annotations

import copy
from dataclasses import replace
import os
from pathlib import Path

from PySide6.QtCore import QElapsedTimer, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QLabel,
    QLineEdit, QMessageBox, QPushButton, QRadioButton, QSlider, QSpinBox, QVBoxLayout,
)

from ..composition import source_conflict, video_spans
from ..encoding import BAR_BITRATE, BAR_SUFFIXES, VIDEO_FORMATS, suffix
from ..exporter import check_output_writable, compute_range, layout_rect, render_layer
from ..i18n import tr, trf
from ..render import BarRenderer
from ..rendering.colors import paint_brush
from .encoding_panel import BAR_LABELS, EncodingPanel
from .preview import RefFrameWidget
from .timeline import fmt_time


def default_output(project, folder, composite=False):
    ex = project.export
    ext = suffix(ex, composite)
    if ex.output and not composite:
        if not ext or ex.output.lower().endswith(ext):
            return ex.output
        return os.path.splitext(ex.output)[0] + ext
    if ex.output:
        folder = ex.output if ex.fmt == 'png_seq' else os.path.dirname(ex.output)
    name = project.path or (project.video_clips[0].path if project.video_clips else 'BeatBar')
    return os.path.join(folder, Path(name).stem + ('_final' if composite else '_bar') + ext)


def _fit(area, w, h):
    k = min(area.width() / w, area.height() / h)
    rect = QRectF(0, 0, w * k, h * k)
    rect.moveCenter(area.center())
    return rect


class CompositionView(RefFrameWidget):
    moved = Signal(int, int)
    zoom = Signal(int)
    precise_height = 630
    precise_limit = 6

    def __init__(self, editor, project):
        super().__init__(editor.doc)
        self.project = project
        self.renderer = BarRenderer(project)
        self.setMinimumSize(360, 175)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.safe = self.reference = False
        self.locked = False
        self.drag = None
        self.hover = False
        self.checker = QPixmap(24, 24)
        self.checker.fill(QColor('#232932'))
        with QPainter(self.checker) as painter:
            for i in (0, 12):
                painter.fillRect(i, i, 12, 12, QColor('#303945'))
        self.set_clips([(c, editor.media.films.get(c.path)) for c in project.video_clips], editor.settings.ffmpeg)

    def _stream_fps(self, film):
        return self.project.export.fps if self.reference else 0

    def _want_precise(self):
        if self.reference:
            super()._want_precise()
        else:
            self._last_precise_key = None

    def canvas(self):
        ex = self.project.export
        return _fit(QRectF(self.rect()).adjusted(6, 6, -6, -6), ex.width, ex.height)

    def bar(self):
        ex = self.project.export
        canvas = self.canvas()
        k = canvas.width() / ex.width
        x, y, w, h = layout_rect(self.project, ex.width, ex.height)
        return QRectF(canvas.x() + x * k, canvas.y() + y * k, w * k, h * k)

    def paintEvent(self, event):  # noqa: N802
        ex = self.project.export
        area, bar = self.canvas(), self.bar()
        with QPainter(self) as p:
            p.fillRect(self.rect(), QColor('#0c0f13'))
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            p.setClipRect(area)
            if self.reference:
                p.fillRect(area, Qt.black)
                _, image = self.frame_image()
                if image and not image.isNull():
                    p.drawImage(_fit(area, image.width(), image.height()), image)
            elif ex.background == 'color':
                p.fillRect(area, paint_brush(ex.bg_color, area, self.t_ms))
            elif ex.background in ('black', 'white') or ex.fmt == 'mp4_black':
                p.fillRect(area, Qt.white if ex.background == 'white' else Qt.black)
            else:
                p.drawTiledPixmap(area, self.checker)
            # Render just the strip; no full-resolution video copy on mouse move.
            _, _, w, h = layout_rect(self.project, ex.width, ex.height)
            factor = min(1., max(1., bar.width() * 1.5) / w)
            layer = render_layer(self.renderer, max(1, round(w * factor)), max(1, round(h * factor)), self.t_ms)
            p.drawImage(bar, layer)
            if self.safe:
                p.setPen(QPen(QColor(240, 240, 240, 145), 1, Qt.DashLine))
                dx, dy = area.width() * .05, area.height() * .05
                p.drawRect(area.adjusted(dx, dy, -dx, -dy))
            if self.hover or self.drag is not None:
                p.setPen(QPen(QColor('#67d5fc'), 1, Qt.DashLine))
                p.drawRect(bar.adjusted(.5, .5, -.5, -.5))

    def mousePressEvent(self, event):  # noqa: N802
        if self.locked or event.button() != Qt.LeftButton or not self.bar().adjusted(-2, -6, 2, 6).contains(event.position()):
            return
        self.drag = event.position() - self.bar().topLeft()
        self.setCursor(Qt.ClosedHandCursor)
        self.update()

    def mouseMoveEvent(self, event):  # noqa: N802
        if self.drag is not None:
            self._move(event.position())
        else:
            hover = not self.locked and self.bar().adjusted(-2, -6, 2, 6).contains(event.position())
            if hover != self.hover:
                self.hover = hover
                self.setCursor(Qt.OpenHandCursor if hover else Qt.ArrowCursor)
                self.update()

    def _move(self, point: QPointF):
        canvas = self.canvas()
        pos = point - self.drag - canvas.topLeft()
        k = self.project.export.width / canvas.width()
        self.moved.emit(round(pos.x() * k), round(pos.y() * k))

    def mouseReleaseEvent(self, event):  # noqa: N802
        if self.drag is not None:
            self._move(event.position())
            self.drag = None
            self.setCursor(Qt.OpenHandCursor)
            self.update()

    def leaveEvent(self, event):  # noqa: N802
        self.hover = False
        self.update()

    def wheelEvent(self, event):  # noqa: N802
        if event.angleDelta().y():
            self.zoom.emit(2 if event.angleDelta().y() > 0 else -2)
        event.accept()


class ExportPreview(QDialog):
    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor
        self.setWindowTitle(tr('成品预览'))
        self.setWindowFlag(Qt.WindowMaximizeButtonHint, True)
        available = editor.screen().availableGeometry()
        self.resize(min(1080, int(available.width() * .9)), min(800, int(available.height() * .9)))
        original = editor.doc.project
        self.project = copy.copy(original)
        self.ex = self.project.export = replace(original.export)
        if self.ex.fmt not in BAR_SUFFIXES:
            self.ex.fmt = "mov_qtrle"
        self.ex.fps = min(240, max(1, int(self.ex.fps)))
        self.origin = editor.position_ms
        self.view_start = editor.doc.state.view_t0
        self.start, self.end = compute_range(original, editor.engine.duration_ms)
        self.frames = max(1, round((self.end - self.start) * self.ex.fps / 1000))
        self.frame = 0
        self.clock = QElapsedTimer()
        self.timer = QTimer(self)
        self.timer.setInterval(16)
        self.timer.timeout.connect(self._tick)
        self.has_audio = False
        self.outputs = {mode: default_output(self.project, editor.settings.last_dir, mode) for mode in (False, True)}
        spans = video_spans(original, self.start, self.frames, self.ex.fps)
        clips = [c for _, _, c in spans if c is not None]
        film = editor.media.films.get(clips[0].path) if clips else None
        self.composite = bool(clips and all(c.path in editor.media.films for c in clips))
        if self.ex.bar_y is None:
            self.ex.bar_y = {'top': 0., 'bottom': 1.}.get(self.ex.bar_valign, .5)
            if self.composite and self.ex.height <= self.ex.width / 4:
                self.ex.bar_scale = .9
                if self.ex.bar_valign == 'center':
                    self.ex.bar_y = .92
        self.initial = (.5, .92, .9, 1.) if self.composite else (.5, .5, 1., 1.)
        self.tight = False
        self.full_layout = None
        self.crop_preference = True
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 14)
        root.setSpacing(10)
        header = QHBoxLayout()
        self.only = QRadioButton(tr('仅导出 BeatBar'))
        self.merge = QRadioButton(tr('合成视频'))
        self.merge.setEnabled(self.composite)
        if not self.composite:
            self.merge.setToolTip(tr('导出范围内需要有已加载的视频。'))
        self.merge.setChecked(self.composite)
        self.only.setChecked(not self.composite)
        header.addWidget(self.only)
        header.addWidget(self.merge)
        header.addStretch()
        self.size_box = QComboBox()
        sizes = []
        if film and film.src_w and film.src_h:
            sizes.append((film.src_w, film.src_h))
        original_size = (self.ex.width, self.ex.height)
        if not self.composite or self.ex.height > self.ex.width / 4:
            sizes.insert(0, original_size)
        sizes.extend([(1920, 1080), (1080, 1920), (1280, 720), (3840, 2160)])
        self.sizes = list(dict.fromkeys((max(2, w - w % 2), max(2, h - h % 2)) for w, h in sizes))
        for w, h in self.sizes:
            self.size_box.addItem(f'{w} × {h}')
        # A crop has its own output size and never changes the full-frame layout.
        self.strip_box = QComboBox()
        self.strip_box.hide()
        ratio = max(.2, original.render.width / max(1, original.render.height))
        width = original_size[0] if original_size[1] <= original_size[0] / 4 else original.render.width
        if original.render.vertical and not self.composite and original_size[1] <= original_size[0] / 4:
            self.size_box.setCurrentIndex(self.sizes.index((1080, 1920)))
        for w in dict.fromkeys((width, original.render.width, 1280, 1920, 2560, 3840)):
            w = max(2, int(w) // 2 * 2)
            h = max(2, round(w / ratio / 2) * 2)
            if h <= 4320:
                if original.render.vertical:
                    w, h = h, w
                self.strip_box.addItem(f'{w} × {h}', (w, h))
        self.strip_box.currentIndexChanged.connect(self._resize_canvas)
        self.crop = QCheckBox(tr('仅条带尺寸'))
        self.crop.setVisible(not self.composite)
        self.crop.setToolTip(tr('裁去画布留白，只导出条带本身。'))
        self.crop.toggled.connect(self._crop)
        header.addWidget(self.crop)
        header.addWidget(QLabel(tr('画布')))
        header.addWidget(self.size_box)
        header.addWidget(self.strip_box)
        self.safe = QCheckBox(tr('安全区'))
        self.safe.toggled.connect(self._safe)
        header.addWidget(self.safe)
        full = QPushButton(tr('全屏'))
        full.clicked.connect(self._fullscreen)
        header.addWidget(full)
        root.addLayout(header)
        self.view = CompositionView(editor, self.project)
        self.view.moved.connect(self._move)
        self.view.zoom.connect(self._zoom)
        root.addWidget(self.view, 1)
        self.view.setFocus()
        transport = QHBoxLayout()
        self.play = QPushButton('▶')
        self.play.clicked.connect(self._toggle)
        transport.addWidget(self.play)
        for text, step in [('‹', -1), ('›', 1)]:
            button = QPushButton(text)
            button.setFixedWidth(34)
            button.clicked.connect(lambda checked=False, n=step: self._scrub(self.frame + n))
            transport.addWidget(button)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, self.frames - 1)
        self.slider.sliderPressed.connect(self._pause)
        self.slider.valueChanged.connect(self._scrub)
        self.time = QLabel()
        transport.addWidget(self.slider, 1)
        transport.addWidget(self.time)
        root.addLayout(transport)
        layout = QHBoxLayout()
        self.xpos, self.ypos = QSpinBox(), QSpinBox()
        self.scale, self.opacity = QSpinBox(), QSpinBox()
        for label, field in [('X', self.xpos), ('Y', self.ypos), (tr('缩放比例'), self.scale),
                             (tr('不透明度'), self.opacity)]:
            layout.addWidget(QLabel(label))
            layout.addWidget(field)
            if field in (self.scale, self.opacity):
                field.setRange(10 if field is self.scale else 0, 100)
                field.setSuffix(' %')
            else:
                field.setSuffix(' px')
        reset = QPushButton(tr('恢复默认'))
        reset.clicked.connect(self._reset)
        layout.addWidget(reset)
        root.addLayout(layout)
        self.note = QLabel()
        self.note.setStyleSheet('color:#9fbed2;')
        self.note.setWordWrap(True)
        settings = QHBoxLayout()
        settings.addWidget(self.note, 1)
        self.more = QPushButton(tr('编码设置'))
        self.more.setCheckable(True)
        settings.addWidget(self.more)
        root.addLayout(settings)
        audio = any(c.has_audio and c.offset_ms < self.end and c.end_ms() > self.start for c in original.audio_clips)
        self.encoding = EncodingPanel(self.ex, self.composite, audio)
        self.encoding.hide()
        self.more.toggled.connect(self.encoding.setVisible)
        self.encoding.changed.connect(self._encoding_changed)
        root.addWidget(self.encoding)
        output = QHBoxLayout()
        output.addWidget(QLabel(tr('输出')))
        self.path = QLineEdit(self.outputs[self.composite])
        output.addWidget(self.path, 1)
        browse = QPushButton('…')
        browse.clicked.connect(self._browse)
        output.addWidget(browse)
        root.addLayout(output)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.queued = False
        self.enqueue = buttons.addButton(tr('加入渲染队列'), QDialogButtonBox.ActionRole)
        self.enqueue.clicked.connect(lambda: self._confirm(True))
        self.export = buttons.button(QDialogButtonBox.Ok)
        self.export.setText(tr('开始导出'))
        self.export.setDefault(True)
        buttons.button(QDialogButtonBox.Cancel).setText(tr('取消'))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self.size_box.currentIndexChanged.connect(self._resize_canvas)
        self.merge.toggled.connect(self._mode)
        self.xpos.valueChanged.connect(self._position)
        self.ypos.valueChanged.connect(self._position)
        self.scale.valueChanged.connect(self._scale)
        self.opacity.valueChanged.connect(self._opacity)
        self._resize_canvas()
        self.crop.setChecked(not self.composite)
        frame = round((self.origin - self.start) * self.ex.fps / 1000) if self.start <= self.origin < self.end else 0
        if self.composite and not any(c.offset_ms <= self.origin < c.end_ms() for c in clips):
            frame = next(i for i, _, c in video_spans(original, self.start, self.frames, self.ex.fps) if c)
        self._show_frame(frame)
        for button in self.findChildren(QPushButton):
            if button is not self.export:
                button.setAutoDefault(False)

    def _mode(self, composite):
        self.outputs[self.composite] = self.path.text()
        self._pause()
        if not self.composite:
            self.crop_preference = self.crop.isChecked()
        self.composite = composite
        self.encoding.set_mode(composite)
        self.crop.setChecked(not composite and self.crop_preference)
        self.crop.setVisible(not composite)
        self.path.setText(self.outputs[composite])
        self._sync()
        self.view.set_playhead(self.view.t_ms, self.timer.isActive())

    def _encoding_changed(self, old, new):
        self._pause()
        if old != new:
            path = self.path.text().strip()
            if path and old and new:
                path = os.path.splitext(path)[0] + new
            elif path and old:
                self._previous_file = path
                path = os.path.splitext(path)[0]
            elif path and new:
                previous = getattr(self, '_previous_file', '')
                if previous and os.path.splitext(previous)[0] == path:
                    path = os.path.splitext(previous)[0] + new
                else:
                    path = os.path.join(path, 'BeatBar' + new)
            self.path.setText(path)
        self.frames = max(1, round((self.end - self.start) * self.ex.fps / 1000))
        self.slider.blockSignals(True)
        self.slider.setRange(0, self.frames - 1)
        self.slider.blockSignals(False)
        self._show_frame(round((self.view.t_ms - self.start) * self.ex.fps / 1000))
        self._sync()

    def _crop(self, tight):
        self.tight = tight
        self.view.locked = tight
        self.size_box.setVisible(not tight)
        self.strip_box.setVisible(tight)
        for field in (self.xpos, self.ypos, self.scale):
            field.setEnabled(not tight)
        if tight:
            self.full_layout = self.ex.bar_x, self.ex.bar_y, self.ex.bar_scale
            self.ex.bar_x, self.ex.bar_y, self.ex.bar_scale = .5, .5, 1.
        else:
            self.ex.bar_x, self.ex.bar_y, self.ex.bar_scale = self.full_layout
        self._resize_canvas()

    def _resize_canvas(self):
        size = self.strip_box.currentData() if self.tight else self.sizes[self.size_box.currentIndex()]
        self.ex.width, self.ex.height = size
        self._sync()

    def _safe(self, on):
        self.view.safe = on
        self.view.update()

    def _fullscreen(self):
        self.showNormal() if self.isFullScreen() else self.showFullScreen()

    def _sync(self):
        ex = self.ex
        x, y, w, h = layout_rect(self.project, ex.width, ex.height)
        for field, value, maximum in ((self.xpos, x, ex.width - w), (self.ypos, y, ex.height - h),
                                      (self.scale, round(ex.bar_scale * 100), 100),
                                      (self.opacity, round(ex.bar_opacity * 100), 100)):
            field.blockSignals(True)
            field.setMaximum(maximum)
            field.setValue(value)
            field.blockSignals(False)
        self.view.reference = self.composite
        self.view.update()
        fmt = VIDEO_FORMATS[ex.video_format].label if self.composite else BAR_LABELS[ex.fmt]
        if self.composite and ex.rate_mode == 'crf':
            fmt += f' · CRF {ex.video_crf}'
        kbps = ex.video_kbps if self.composite and ex.rate_mode == 'bitrate' else 0
        if not self.composite and ex.fmt in BAR_BITRATE:
            kbps = ex.bar_kbps
        if kbps:
            audio = ex.audio_kbps if self.composite and self.encoding.has_audio else 0
            size = (kbps + audio) * (self.end - self.start) / 8 / 1048576
            fmt += f' · {kbps} kbps · ≈ {size:.1f} MiB'
        if self.composite and (not ex.audio_kbps or not self.encoding.has_audio):
            fmt += ' · ' + tr('无声')
        if self.tight:
            self.note.setText(f'{fmt} · {ex.width} × {ex.height} · {ex.fps} fps · ' + tr('裁去画布留白，只导出条带本身。'))
        else:
            self.note.setText(trf('{fmt} · {fps} fps · {frames} 帧 · 拖动条带定位，滚轮缩放。',
                                  fmt=fmt, fps=ex.fps, frames=self.frames))

    def _move(self, x, y):
        if self.tight:
            return
        self.xpos.setValue(x)
        self.ypos.setValue(y)

    def _position(self):
        if self.xpos.maximum():
            self.ex.bar_x = self.xpos.value() / self.xpos.maximum()
        if self.ypos.maximum():
            self.ex.bar_y = self.ypos.value() / self.ypos.maximum()
        self.view.update()

    def _scale(self, percent):
        self.ex.bar_scale = percent / 100
        self._sync()

    def _zoom(self, delta):
        if not self.tight:
            self.scale.setValue(self.scale.value() + delta)

    def _opacity(self, percent):
        self.ex.bar_opacity = percent / 100
        self.view.update()

    def _reset(self):
        if self.tight:
            self.strip_box.setCurrentIndex(0)
            self.opacity.setValue(100)
            return
        self.ex.bar_x, self.ex.bar_y, self.ex.bar_scale, self.ex.bar_opacity = self.initial
        self._sync()

    def _show_frame(self, index):
        self.frame = max(0, min(self.frames - 1, index))
        ms = self.start + self.frame * 1000 / self.ex.fps
        self.view.set_playhead(ms, self.timer.isActive())
        self.slider.blockSignals(True)
        self.slider.setValue(self.frame)
        self.slider.blockSignals(False)
        self.time.setText(f'{fmt_time(ms)} / {fmt_time(self.end)}')

    def _scrub(self, index):
        self._pause()
        self._show_frame(index)

    def _toggle(self):
        if self.timer.isActive():
            self._pause()
            return
        if self.frame == self.frames - 1:
            self._show_frame(0)
        self.play.setText('Ⅱ')
        self.base_ms = self.view.t_ms
        self.clock.start()
        engine = self.editor.engine
        self.has_audio = (engine.samples is not None and self.base_ms < engine.duration_ms
                          and (not self.composite or bool(self.ex.audio_kbps)))
        if self.has_audio:
            engine.set_metronome(False)
            engine.play(self.base_ms)
        self.timer.start()
        self._show_frame(self.frame)

    def _pause(self):
        if self.timer.isActive():
            self.timer.stop()
            self.play.setText('▶')
            self.editor.engine.pause()
            self._show_frame(self.frame)

    def _tick(self):
        engine = self.editor.engine
        if self.has_audio and engine.play_pending:
            self.clock.restart()
            return
        if self.has_audio and engine.playing:
            ms = engine.position_ms()
            self.base_ms = ms
            self.clock.restart()
        else:
            ms = self.base_ms + self.clock.elapsed() * engine.rate
        index = int((ms - self.start) * self.ex.fps / 1000)
        if index >= self.frames:
            self._pause()
            self._show_frame(self.frames - 1)
        elif index != self.frame:
            self._show_frame(index)

    def keyPressEvent(self, event):  # noqa: N802
        if event.key() == Qt.Key_F11 or (event.key() == Qt.Key_Escape and self.isFullScreen()):
            self._fullscreen()
        elif self.path.hasFocus():
            super().keyPressEvent(event)
        elif event.key() == Qt.Key_Space:
            self._toggle()
        elif event.key() in (Qt.Key_Left, Qt.Key_Right):
            self._scrub(self.frame + (1 if event.key() == Qt.Key_Right else -1))
        else:
            super().keyPressEvent(event)

    def _browse(self):
        self._pause()
        ext = suffix(self.ex, self.composite)
        if not ext:
            path = QFileDialog.getExistingDirectory(self, tr('选择 PNG 序列输出文件夹'), self.path.text())
        else:
            path, _ = QFileDialog.getSaveFileName(self, tr('导出为'), self.path.text(), '*' + ext,
                                                   options=QFileDialog.DontConfirmOverwrite)
        if path:
            self.path.setText(path)

    def accept(self):
        self._confirm(False)

    def _confirm(self, queued):
        self._pause()
        path = self.path.text().strip()
        ext = suffix(self.ex, self.composite)
        if not path:
            self._browse()
            return
        if ext and not path.lower().endswith(ext):
            base, old = os.path.splitext(path)
            path = (base if old.lower() in ('.mp4', '.webm', '.mkv', '.mov') else path) + ext
            self.path.setText(path)
        if self.editor.render_queue.conflict(path):
            QMessageBox.warning(self, tr('导出视频'), tr('队列中已有相同输出路径，请更换文件名。'))
            return
        if source_conflict(self.project, path):
            QMessageBox.warning(self, tr('导出视频'), tr('输出不能覆盖工程或源素材'))
            return
        problem = check_output_writable(path, sequence=not ext)
        if problem:
            QMessageBox.warning(self, tr('无法写入输出位置'), problem)
            return
        if ext and os.path.exists(path):
            answer = QMessageBox.question(self, tr('导出视频'), trf('确定替换已有文件？\n{path}', path=path),
                                          QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes:
                return
        self.queued = queued
        self.ex.output = path
        super().accept()

    def done(self, code):
        self._pause()
        self.view.stop_stream()
        self.view.set_clips([])
        self.editor.engine.set_metronome(self.editor.chk_meta.isChecked())
        self.editor.seek(self.origin)
        self.editor.doc.state.view_t0 = self.view_start
        self.editor.timeline.update()
        super().done(code)
