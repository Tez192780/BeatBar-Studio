"""Resource inventory, staged portable copies, and all-or-nothing media replacement."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime
import os
from pathlib import Path
import tempfile
import uuid

from ..model import PROJECT_EXT
from ..storage import write_json
from .media import MediaSession


def groups(project):
    result = defaultdict(list)
    for clip in project.clips:
        result[clip.path].append(clip)
    return result


def find_matches(folder, paths, *, is_cancelled):
    wanted = {os.path.basename(p).casefold() for p in paths}
    found = defaultdict(list)
    for root, _, names in os.walk(folder):
        if is_cancelled():
            return {}
        for name in names:
            if name.casefold() in wanted:
                found[name.casefold()].append(os.path.join(root, name))
    return {p: sorted(found[os.path.basename(p).casefold()]) for p in paths}


def validate(changes, ffmpeg, *, is_cancelled):
    """Group repeated slices by replacement file. No live Qt or project objects here."""
    result, short = {}, []
    for path, needs in changes.items():
        if is_cancelled():
            break
        samples, sr, info, film = MediaSession.decode(path, 'video' in needs, ffmpeg, 'audio' in needs,
                                                      is_cancelled=is_cancelled)
        lengths = {'audio': len(samples) * 1000 / sr if samples is not None else 0,
                   'video': info.duration_ms if film else 0}
        for kind, required in needs.items():
            if not lengths[kind]:
                raise ValueError(f'{path}: {kind}')
            if lengths[kind] + 50 < required:
                short.append(f'{Path(path).name} · {kind}: {lengths[kind]/1000:.2f} s < {required/1000:.2f} s')
        result[path] = samples, sr, info, film
    return result, short


def relink(doc, mapping):
    def change():
        for clip in doc.project.clips:
            if clip.path in mapping:
                clip.path = mapping[clip.path]
    doc.edit('重新关联素材', change, include_clips=True)


def _clip_lists(data):
    yield data['clips']
    for _, before, after in data.get('history', {}).get('entries', []):
        for state in (before, after):
            if 'clips' in state:
                yield state['clips']


def skin_images(theme):
    return [s.image for s in (*theme.styles.values(), theme.judge, *(seg.style for seg in theme.segments)) if s.image]


def bundle_data(project, history=False):
    # Theme serialization embeds skin images; applied presets already reside in the project.
    data = project.to_dict()
    data['export'].pop('output', None)
    if history:
        data['history'] = project.undo_stack.to_dict(lambda path: path)
    files = {}
    for clips in _clip_lists(data):
        for clip in clips:
            path = clip['path']
            if not path or not os.path.isfile(path):
                raise FileNotFoundError(path or clip['name'])
            source = Path(path).resolve()
            if source not in files:
                files[source] = f'media/{len(files) + 1:03d}_{source.name}'
            clip['path'] = files[source]
    for kind in ('video', 'audio'):
        data[kind + '_path'] = next((c['path'] for c in data['clips'] if c['kind'] == kind), '')
    for image in skin_images(project.theme):
        if not image.startswith('data:') and not os.path.isfile(image):
            raise FileNotFoundError(image)
    return data, files


def unique_name(project):
    stem = Path(project.path).stem or 'BeatBar'
    return f'{stem}_{datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:6]}'


def package(parent, name, data, files, *, is_cancelled, progress=None):
    """Publish a new sibling directory only after all copies and JSON succeed."""
    parent = Path(parent)
    destination = parent / name
    if destination.exists() or Path(name).name != name:
        raise FileExistsError(destination)
    size = sum(src.stat().st_size for src in files)
    copied = 0
    with tempfile.TemporaryDirectory(prefix='.beatbar-', dir=parent) as work:
        stage = Path(work) / 'project'
        (stage / 'media').mkdir(parents=True)
        for src, relative in files.items():
            with src.open('rb') as inp, (stage / relative).open('xb') as out:
                while block := inp.read(2 ** 20):
                    if is_cancelled():
                        return None
                    out.write(block)
                    copied += len(block)
                    if progress:
                        progress(round(100 * copied / max(1, size)), 100, 0.)
        if is_cancelled():
            return None
        write_json(stage / ('BeatBar' + PROJECT_EXT), data)
        if not is_cancelled():
            stage.rename(destination)
            return str(destination)
    return None
