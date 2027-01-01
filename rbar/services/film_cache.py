"""Bounded per-user cache of timeline thumbnails. No source audio or project data."""
from __future__ import annotations

import hashlib
import logging
import math
import os
from pathlib import Path
import struct
import tempfile
import threading
import zlib

import numpy as np
from PySide6.QtCore import QStandardPaths

from ..video import Filmstrip, VideoInfo

LIMIT = 512 * 1024 ** 2
MAX_ENTRY = 144 * 1024 ** 2
_HEADER = struct.Struct('<4sIIIdddII?I')
_LOCK = threading.Lock()


def directory():
    override = os.environ.get('RBAR_CONFIG_DIR')
    if override:
        return Path(override) / 'film-cache'
    return Path(QStandardPaths.writableLocation(QStandardPaths.CacheLocation)) / 'film-cache'


def key(path):
    stat = os.stat(path)
    stamp = (os.path.normcase(os.path.realpath(path)), stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
    return directory() / (hashlib.blake2s(repr(stamp).encode()).hexdigest() + '.bbfilm')


def _prune(folder, budget):
    entries = []
    for path in folder.glob('*.bbfilm'):
        if len(path.stem) != 64 or not all(c in '0123456789abcdef' for c in path.stem) or path.is_symlink():
            continue
        try:
            stat = path.stat()
            entries.append((stat.st_mtime_ns, path, stat.st_size))
        except FileNotFoundError:
            continue
    used = 0
    for _, path, size in sorted(entries, reverse=True):
        if used + size <= budget:
            used += size
        else:
            path.unlink(missing_ok=True)


def clear():
    with _LOCK:
        _prune(directory(), 0)


def read(path, entry):
    try:
        with entry.open('rb') as f:
            header = f.read(_HEADER.size)
            magic, n, w, h, step, duration, fps, sw, sh, audio, checksum = _HEADER.unpack(header)
            size = n * w * h * 4
            if (magic != b'BBF1' or not 0 < n <= 3000 or h != 72 or not 2 <= w <= 1024
                    or not 1 <= sw <= 32768 or not 1 <= sh <= 32768 or size > MAX_ENTRY
                    or not 0 < step <= 86400000 or not 0 < duration <= 86400000 or not math.isfinite(fps)
                    or os.fstat(f.fileno()).st_size != _HEADER.size + size):
                return None
            frames = np.fromfile(f, dtype=np.uint8, count=size).reshape(n, h, w, 4)
            if zlib.crc32(frames) != checksum:
                return None
        os.utime(entry, None)
        info = VideoInfo(path, duration, sw, sh, fps, audio)
        return info, Filmstrip(path, np.arange(n, dtype=np.float32) * step, frames, sw, sh, step)
    except (OSError, ValueError, struct.error):
        return None


def write(entry, info, film, is_cancelled):
    if film.frames.nbytes > MAX_ENTRY or not info.duration_ms or is_cancelled():
        return
    try:
        entry.parent.mkdir(parents=True, exist_ok=True)
        out = tempfile.NamedTemporaryFile(dir=entry.parent, delete=False)
        tmp = Path(out.name)
        try:
            with out:
                out.write(_HEADER.pack(b'BBF1', film.count, film.thumb_w, film.thumb_h, film.step_ms,
                                       info.duration_ms, info.fps, info.width, info.height, info.has_audio,
                                       zlib.crc32(film.frames)))
                out.write(memoryview(film.frames))
            with _LOCK:
                if not is_cancelled() and key(info.path) == entry:
                    os.replace(tmp, entry)
                    _prune(entry.parent, LIMIT)
        finally:
            tmp.unlink(missing_ok=True)
    except (OSError, ValueError, struct.error) as exc:
        logging.warning('无法写入视频缩略图缓存：%s', exc)
