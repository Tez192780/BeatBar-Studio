"""每个窗口一个媒体会话；后台任务只接收文件路径、切片或缓存快照。"""
from __future__ import annotations

import logging
import os
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from PySide6.QtCore import QObject, QTimer, Signal

from ..audio import decode_audio, estimate_bpm, estimate_offset, find_ffprobe, mix_clips, spectrogram
from ..audio.analysis import clip_onsets
from ..model import MediaClip, Project
from ..video import Filmstrip, decode_frame, extract_filmstrip, probe_video
from . import film_cache
from .tasks import Task


PEAK_BUCKETS = 30000
# 参考画面/时间轴胶片条的采样率。以前只有 4fps，预览明显发顿；12fps 更顺，
# 3000 帧上限让 3 分钟视频仍保持 12fps，更长的视频自动降采样。
FILMSTRIP_FPS = 12.0
FILMSTRIP_MAX_FRAMES = 3000


class MediaSession(QObject):
    restored = Signal()
    filmsChanged = Signal()
    filmFailed = Signal(str)
    warning = Signal(str)
    missingDecoder = Signal()
    spectraReady = Signal(object)
    onsetsReady = Signal(object)
    onsetFailed = Signal(str)
    mixReady = Signal(object, object)
    bpmReady = Signal(object, object)
    failed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.sources = {}
        self.films = {}
        self.peaks = {}
        self._keys = {}
        self._spec_cache = {}
        self._onset_cache = {}
        self._generation = 0
        self._queue = []
        self._loading = 0
        self._film_queue = {}
        self.film_task = None
        self.restore_failures = []
        self.bpm_requests = {}
        self.restoring = False
        self.mix_task = self.spec_task = self.onset_task = None

    def reset(self):
        self._generation += 1
        for task in self.findChildren(Task):
            task.cancel()
        self._queue.clear()
        self._loading = 0
        self._film_queue.clear()
        self.film_task = None
        self.restore_failures.clear()
        self.restoring = False
        self.bpm_requests.clear()
        self._keys.clear()
        self.peaks.clear()
        self._spec_cache.clear()
        self._onset_cache.clear()
        self.sources.clear()
        self.films.clear()
        self.mix_task = self.spec_task = self.onset_task = None

    def remember(self, path, result, ffmpeg=''):
        samples, sr, info, film = result
        if samples is not None:
            self.sources[path] = (samples, sr)
        if info is not None and film is None:
            self.films.pop(path, None)
        if film is not None:
            self.films[path] = film
            if film.pending:
                self._film_queue[path] = (film, info, ffmpeg)
                self._next_film()

    def _next_film(self):
        # Limit heavy background decodes to one, and finish loading the audio first.
        if self.restoring or self.film_task or not self._film_queue:
            return
        path = next(iter(self._film_queue))
        poster, info, ffmpeg = self._film_queue.pop(path)

        def work(is_cancelled):
            entry = film_cache.key(path)
            film = extract_filmstrip(path, info, ffmpeg, target_fps=FILMSTRIP_FPS,
                                     thumb_h=72, max_frames=FILMSTRIP_MAX_FRAMES, is_cancelled=is_cancelled)
            film_cache.write(entry, info, film, is_cancelled)
            return film

        def ready(film):
            self.film_task = None
            if self.films.get(path) is poster:
                self.films[path] = film
                self.filmsChanged.emit()
            self._next_film()

        def failed(message):
            logging.warning('生成胶片失败 %s：%s', path, message)
            if self.films.get(path) is poster:
                poster.pending = False
                self.filmFailed.emit(os.path.basename(path))
            ready(poster)

        self.film_task = Task(work, parent=self, cancellable=True)
        self.film_task.done.connect(ready)
        self.film_task.failed.connect(failed)
        self.film_task.start()

    @staticmethod
    def decode(path, is_video, ffmpeg, has_audio, *, is_cancelled):
        """Return playable audio plus a cache hit or actual first frame, never a dummy track."""
        info = film = None
        if is_video:
            entry = film_cache.key(path)
            cached = film_cache.read(path, entry)
            if cached:
                info, film = cached
            else:
                info = probe_video(path, find_ffprobe(ffmpeg))
            if has_audio is None:
                has_audio = info.has_audio
        if is_cancelled():
            raise RuntimeError('已取消')
        with ThreadPoolExecutor(max_workers=1) as pool:
            audio = (pool.submit(decode_audio, path, ffmpeg=ffmpeg, is_cancelled=is_cancelled)
                     if has_audio else None)
            if is_video and film is None and info.width and info.height:
                try:
                    if info.duration_ms > 3000:
                        frame, _, _ = decode_frame(path, 0, info, 72, ffmpeg)
                        film = Filmstrip(path, np.zeros(1), frame[None], info.width, info.height, info.duration_ms)
                        film.pending = True
                    else:
                        film = extract_filmstrip(path, info, ffmpeg, target_fps=FILMSTRIP_FPS,
                                                 thumb_h=72, max_frames=FILMSTRIP_MAX_FRAMES,
                                                 is_cancelled=is_cancelled)
                        film_cache.write(entry, info, film, is_cancelled)
                except Exception as exc:
                    if not audio or is_cancelled():
                        raise
                    logging.warning('无法读取视频帧，保留可用音频 %s：%s', path, exc)
            try:
                samples, sr = audio.result() if audio else (None, 48000)
                if samples is not None and not samples.size:
                    raise ValueError('没有可用的音频数据')
            except Exception as exc:
                if not film or is_cancelled():
                    raise
                logging.warning('音轨解码失败，保留视频 %s：%s', path, exc)
                samples, sr = None, 48000
        if samples is None and film is None:
            raise ValueError('没有可用的音视频轨道。')
        return samples, sr, info, film

    def import_file(self, path, is_video, ffmpeg, done, failed):
        task = Task(self.decode, path, is_video, ffmpeg, None if is_video else True,
                    cancellable=True, parent=self)
        task.done.connect(done)
        task.failed.connect(failed)
        task.start()

    def restore(self, project: Project, audio_path: str, ffmpeg: str) -> int:
        """按源文件合并音视频需求；返回丢失的片段数。"""
        restore = [c for c in project.clips if c.path and os.path.isfile(c.path)]
        if audio_path and os.path.isfile(audio_path) and not any(c.path == audio_path for c in restore):
            clip = MediaClip(path=audio_path, kind="audio",
                             name=os.path.basename(audio_path), has_audio=True)
            project.clips.append(clip)      # 必须进工程数据，否则 _rebuild_media 看不到它
            project.audio_path = audio_path
            restore.append(clip)
        gone = len(project.clips) - len(restore)
        if restore:
            grouped = {}
            for clip in restore:
                grouped.setdefault(clip.path, []).append(clip)
            self._queue = list(reversed(grouped.items()))
            self.restoring = True
            generation = self._generation

            def begin():
                if generation == self._generation:
                    self._restore_next(project, ffmpeg)

            QTimer.singleShot(0, begin)
        return gone

    def _restore_next(self, project, ffmpeg):
        if not ffmpeg or not os.path.isfile(ffmpeg):
            self.restoring = False
            self.missingDecoder.emit()
            return
        while self._queue and self._loading < 2:
            path, group = self._queue.pop()
            self._loading += 1
            self._restore_one(project, ffmpeg, path, group)
        if not self._queue and not self._loading:
            self.restoring = False
            self.restored.emit()
            self._next_film()

    def _restore_one(self, project, ffmpeg, path, group):
        video = any(c.kind == 'video' for c in group)
        audio = any(c.kind == 'audio' and c.has_audio for c in group)

        def ready(result):
            self._loading -= 1
            self.remember(path, result, ffmpeg)
            self._fill_durations(project, path, result)
            if (video and result[3] is None) or (audio and result[0] is None):
                self.restore_failures.append(path)
            self._restore_next(project, ffmpeg)

        def failed(message):
            self._loading -= 1
            self.restore_failures.append(path)
            logging.warning('媒体恢复失败 %s：%s', path, message)
            self._restore_next(project, ffmpeg)

        task = Task(self.decode, path, video, ffmpeg, audio, parent=self, cancellable=True)
        task.done.connect(ready)
        task.failed.connect(failed)
        task.start()

    @staticmethod
    def _fill_durations(project, path, result):
        samples, sr, info, film = result
        for clip in project.clips:
            if clip.path != path or clip.duration_ms > 0:
                continue
            if clip.kind == "audio" and samples is not None:
                duration = len(samples) * 1000.0 / sr
            elif clip.kind == "video" and film is not None and film.count:
                duration = info.duration_ms or float(film.times[-1]) + film.step_ms
            else:
                continue
            clip.duration_ms = max(0.0, duration - clip.src_start_ms)
        project.invalidate_clips()

    def duration_ms(self, project: Project) -> float:
        """媒体总长度（取所有片段末端）。

        旧工程/异常片段的 duration_ms 可能是 0；这时用已解码的缓存长度兜底，
        否则整条时间轴会被压成 1 秒。
        """
        ends: list[float] = []
        for c in project.clips:
            dur = float(c.duration_ms)
            if dur <= 0:
                got = self.sources.get(c.path)
                if got is not None:
                    samples, sr = got
                    dur = samples.shape[0] * 1000.0 / max(1, sr)
            if dur > 0:
                ends.append(float(c.offset_ms) + dur)
        return max(ends) if ends else 0.0

    def _audio_slices(self, project):
        for clip in project.audio_clips:
            got = self.sources.get(clip.path)
            if not clip.has_audio or got is None:
                continue
            samples, sr = got
            start = max(0, round(clip.src_start_ms * sr / 1000))
            stop = round(clip.source_end_ms() * sr / 1000) if clip.duration_ms else len(samples)
            seg = samples[start:stop]
            if len(seg):
                key = (clip.path, id(samples), start, len(seg), sr)
                yield clip, key, seg, sr

    def analysis_inputs(self, project, start, end):
        """Freeze clip coordinates before a worker sees sample views. Pad selection edges."""
        from ..core.tempo import timeline_map
        inputs = []
        for clip, _, seg, sr in self._audio_slices(project):
            a, b = max(start, clip.offset_ms), min(end, clip.end_ms())
            if b <= a:
                continue
            lo = max(0, round((a - clip.offset_ms - 200) * sr / 1000))
            hi = round((b - clip.offset_ms + 200) * sr / 1000)
            if lo < len(seg):
                inputs.append((clip.id, seg[lo:hi], sr, clip.offset_ms + lo * 1000 / sr,
                               a, b, timeline_map(clip)))
        return inputs

    def cancel_onsets(self):
        if self.onset_task is not None:
            self.onset_task.cancel()
            self.onset_task = None

    def start_onsets(self, project: Project) -> bool:
        self.cancel_onsets()
        inputs = [(c.offset_ms, key, seg, sr) for c, key, seg, sr in self._audio_slices(project)]
        if not inputs:
            return False
        previous = self._onset_cache.copy()

        def work(is_cancelled):
            cache, times = {}, []
            for offset, key, seg, sr in inputs:
                if is_cancelled():
                    break
                if key not in cache:
                    cache[key] = previous[key] if key in previous else clip_onsets(seg, sr, is_cancelled=is_cancelled)
                times.extend(offset + t for t in cache[key])
            return cache, sorted(set(times))

        def ready(result):
            self.onset_task = None
            self._onset_cache, times = result
            self.onsetsReady.emit(times)

        def failed(message):
            self.onset_task = None
            self.onsetFailed.emit(message.splitlines()[0])

        self.onset_task = Task(work, parent=self, cancellable=True)
        self.onset_task.done.connect(ready)
        self.onset_task.failed.connect(failed)
        self.onset_task.start()
        return True

    def start_spectrogram(self, project: Project) -> bool:
        if self.spec_task is not None:
            return False
        inputs = [(c.id, key, seg, sr) for c, key, seg, sr in self._audio_slices(project)]
        if not inputs:
            return False
        previous = self._spec_cache.copy()

        def work(is_cancelled):
            def check(*_):
                if is_cancelled():
                    raise RuntimeError("已取消")

            cache = {}
            for _, key, seg, sr in inputs:
                check()
                if key not in cache:
                    cache[key] = previous[key] if key in previous else spectrogram(seg, sr, progress=check)
            return cache, {cid: cache[key] for cid, key, _, _ in inputs}

        def on_done(result):
            self.spec_task = None
            self._spec_cache, specs = result
            self.spectraReady.emit(specs)

        def on_fail(msg):
            self.spec_task = None
            logging.warning("频谱失败：%s", msg)
            self.warning.emit(msg.splitlines()[0])

        self.spec_task = Task(work, parent=self, cancellable=True)
        self.spec_task.done.connect(on_done)
        self.spec_task.failed.connect(on_fail)
        self.spec_task.start()
        return True

    def video_items(self, project):
        # Keep offline references in the project for relinking, not as empty UI tracks.
        return [(c, self.films[c.path]) for c in project.video_clips
                if c.path in self.films and self.films[c.path].count and c.duration_ms > 0]

    def clip_items(self, project):
        return self.video_items(project) + [(c, self.peaks.get(self._keys.get(c.id)))
                                            for c in project.audio_clips if c.id in self._keys]

    def prepare_mix(self, project: Project, sr: int) -> int:
        """先返回样本总数供界面排版，混音准备好后再发 mixReady。"""
        project.invalidate_clips()
        size = round(self.duration_ms(project) * sr / 1000)
        inputs, keys = [], {}
        for c, key, seg, rate in self._audio_slices(project):
            if rate != sr:
                raise ValueError("媒体解码采样率不一致")
            keys[c.id] = key
            pos = round(c.offset_ms * sr / 1000)
            inputs.append((key, pos, seg))
            size = max(size, pos + len(seg))
        if self.mix_task is not None:
            self.mix_task.cancel()
        if self.spec_task is not None:
            self.spec_task.cancel()
            self.spec_task = None
        self.cancel_onsets()
        self._keys = keys
        self.mix_task = None
        if not inputs:
            self._spec_cache.clear()
            self.peaks.clear()
            return size

        def ready(result):
            self.mix_task = None
            mix, peaks, self.peaks = result
            self.mixReady.emit(mix, peaks)

        def failed(message):
            self.mix_task = None
            self.failed.emit(message)

        self.mix_task = Task(mix_clips, inputs, size, self.peaks.copy(), PEAK_BUCKETS,
                             parent=self, cancellable=True)
        self.mix_task.done.connect(ready)
        self.mix_task.failed.connect(failed)
        self.mix_task.start()
        return size

    def analyze_bpm(self, project: Project, clip: MediaClip) -> None:
        got = self.sources.get(clip.path)
        if got is None:
            raise ValueError("这段音频还没有解码，等媒体加载完再试。")
        samples, sr = got
        s0 = int(clip.src_start_ms / 1000.0 * sr)
        take = clip.duration_ms or (samples.shape[0] / sr * 1000.0 - clip.src_start_ms)
        seg = samples[s0: s0 + int(take / 1000.0 * sr)]
        if seg.size == 0:
            raise ValueError("这段片段里没有可分析的音频。")
        request = object()
        self.bpm_requests[clip.id] = request
        source = (clip.path, clip.src_start_ms, clip.duration_ms)

        def work():
            bpm, conf = estimate_bpm(seg, sr)
            off = estimate_offset(seg, bpm, sr) if bpm else 0.0
            return bpm, conf, off

        def finish(result, failed=False):
            if self.bpm_requests.get(clip.id) is not request:
                return
            self.bpm_requests.pop(clip.id)
            target = project.clip_by_id(clip.id)
            if not target or (target.path, target.src_start_ms, target.duration_ms) != source:
                return
            if failed:
                self.failed.emit(result)
            else:
                self.bpmReady.emit(target, result)

        task = Task(work, parent=self)
        task.done.connect(finish)
        task.failed.connect(lambda msg: finish(msg, True))
        task.start()
