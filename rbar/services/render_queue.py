"""One encoder at a time. Only explicit retries reuse a cancelled/failed snapshot."""
from __future__ import annotations

from dataclasses import dataclass
import os

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from ..composition import source_conflict
from ..model import Project
from .export import ExportJob, snapshot_project


def _key(path):
    return os.path.normcase(os.path.realpath(path))


def _stamp(path):
    try:
        info = os.stat(path)
        return info.st_size, info.st_mtime_ns, info.st_ino
    except FileNotFoundError:
        return None


@dataclass(eq=False)
class Entry:
    project: Project | None
    output: str
    ffmpeg: str
    duration: float
    composite: bool
    stamp: tuple | None
    label: str
    sequence: bool
    state: str = 'waiting'
    percent: int = 0
    eta: float = 0
    error: str = ''


class RenderQueue(QObject):
    changed = Signal()
    drained = Signal(int, int, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.entries = []
        self.current = self.job = None
        self.closed = False
        self.summary = [0, 0, 0]

    def pending(self):
        return any(e.state in ('waiting', 'running', 'stopping') for e in self.entries)

    def conflict(self, path):
        target = _key(path)
        return any(_key(e.output) == target and e.state in ('waiting', 'running', 'stopping') for e in self.entries)

    def add(self, project, settings, composite, ffmpeg, duration):
        output = os.path.abspath(settings.output)
        if self.conflict(output) or source_conflict(project, output):
            raise ValueError(output)
        snap = snapshot_project(project, settings)
        snap.export.output = output
        seq = not composite and settings.fmt == 'png_seq'
        label = f'{settings.width}×{settings.height} · {settings.fps} fps'
        entry = Entry(snap, output, ffmpeg, duration, composite, None if seq else _stamp(output), label, seq)
        self.entries.append(entry)
        self.changed.emit()
        self._advance()
        return entry

    def _advance(self):
        if self.closed or self.job:
            return
        entry = next((e for e in self.entries if e.state == 'waiting'), None)
        if entry is None:
            if sum(self.summary):
                self.drained.emit(*self.summary)
                self.summary = [0, 0, 0]
            return
        self.current = entry
        try:
            if not entry.sequence and _stamp(entry.output) != entry.stamp:
                self._finish('failed', '输出文件在排队期间已变化')
                return
            self.job = ExportJob(entry.project, entry.ffmpeg, entry.duration, self,
                                 composite=entry.composite, prepared=True)
            self.job.progress.connect(self._progress)
            self.job.done.connect(self._done)
            self.job.failed.connect(self._failed)
            entry.state = 'running'
            self.job.start()
        except Exception as exc:
            self._finish('failed', str(exc))
        self.changed.emit()

    @Slot(int, int, float)
    def _progress(self, done, total, eta):
        if self.current and self.sender() is self.job:
            self.current.percent = round(100 * done / max(1, total))
            self.current.eta = eta
            self.changed.emit()

    def _done(self, result):
        self._finish('cancelled' if result.cancelled else 'done')

    def _failed(self, error):
        self._finish('failed', error.partition('\n\nTraceback')[0])

    def _finish(self, state, error=''):
        entry = self.current
        entry.state, entry.error = state, error
        if state == 'done':
            entry.project = None
            entry.percent = 100
        self.summary[('done', 'failed', 'cancelled').index(state)] += 1
        self.job = self.current = None
        self.changed.emit()
        QTimer.singleShot(0, self._advance)

    def cancel(self, entry):
        if entry is self.current:
            entry.state = 'stopping'
            self.job.request_stop()
        elif entry.state == 'waiting':
            entry.state = 'cancelled'
            self.summary[2] += 1
        self.changed.emit()

    def retry(self, entry):
        if entry.state not in ('failed', 'cancelled') or self.conflict(entry.output):
            return False
        entry.state, entry.percent, entry.eta, entry.error = 'waiting', 0, 0., ''
        self.changed.emit()
        self._advance()
        return True

    def shutdown(self):
        self.closed = True
        if self.job:
            self.job.cancel()
            self.job.wait(5)
        self.entries.clear()
