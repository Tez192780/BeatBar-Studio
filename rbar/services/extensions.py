"""Versioned resource extensions. JSON only; projects contain copies, never executable hooks."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import logging
import math
from pathlib import Path

from .. import stylepack
from ..core.effect_rules import read_group
from ..core.patterns import read_pattern
from ..settings import _config_dir
from ..storage import write_json

MAX_BYTES = 32 * 1024 * 1024
KINDS = {'rbar-style': 'style', 'rbar-pattern': 'pattern', 'rbar-effect': 'effects'}
ERRORS = (OSError, ValueError, TypeError, AttributeError, IndexError, KeyError, OverflowError, RecursionError)


@dataclass
class Pack:
    name: str
    author: str
    items: list
    enabled: bool = True

    def data(self):
        return {'app': 'beatbar-pack', 'version': 1, 'name': self.name, 'author': self.author,
                'items': self.items}

    @property
    def path(self):
        key = hashlib.blake2s(self.name.casefold().encode()).hexdigest()
        return Path(_config_dir(), 'extensions', key + '.rbarpack')

    def install(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        write_json(self.path, dict(self.data(), enabled=self.enabled), indent=None)

    def remove(self):
        self.path.unlink(missing_ok=True)


def _read(path):
    with Path(path).open('rb') as f:
        raw = f.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError('32 MiB')
    return json.loads(raw.decode('utf-8-sig'))


def _check(data, depth=0):
    if depth > 28:
        raise ValueError('Nested data')
    if isinstance(data, list):
        for item in data:
            _check(item, depth + 1)
    elif isinstance(data, dict):
        for key, value in data.items():
            if key.startswith('__') or key in ('script', 'command', 'shader', 'executable'):
                raise ValueError(key)
            if key == 'image' and value and not (isinstance(value, str) and value.startswith('data:image/')):
                raise ValueError('Embedded images only')
            _check(value, depth + 1)
    elif isinstance(data, (float, int)) and (not math.isfinite(data) or abs(data) > 1e10):
        raise ValueError('Invalid number')


def decode(item, target=None):
    data = item['data']
    kind = KINDS[data['app']]
    if kind == 'pattern':
        return read_pattern(data)
    if kind == 'effects':
        effects = read_group(data)
        if sum(len(cue.specs) for cue in effects) > 512:
            raise ValueError('Too many effects')
        return effects
    if data.get('version') != 1:
        raise ValueError('Unknown style version')
    theme, render, _ = stylepack.read_pack(data, target=target)
    if not (16 <= render.width <= 7680 and 16 <= render.height <= 4320 and len(theme.styles) <= 128):
        raise ValueError('Invalid style')
    return theme, render


def parse(data):
    if data.get('app') != 'beatbar-pack' or data.get('version') != 1:
        raise ValueError('Unsupported resource pack')
    _check(data)
    name, author, items = data['name'].strip(), data['author'].strip(), data['items']
    if not (0 < len(name) <= 100 and len(author) <= 100 and isinstance(items, list) and 1 <= len(items) <= 100):
        raise ValueError('Invalid resource manifest')
    seen = set()
    for item in items:
        key = item['name'].strip().casefold()
        if not 0 < len(key) <= 120 or key in seen:
            raise ValueError('Invalid or duplicate resource: ' + key)
        seen.add(key)
        decode(item)
    return Pack(name, author, items)


def load(path):
    return parse(_read(path))


def create(name, author, paths):
    if sum(Path(file).stat().st_size for file in paths) > MAX_BYTES:
        raise ValueError('32 MiB')
    items = [{'name': Path(file).name, 'data': _read(file)} for file in paths]
    pack = parse(Pack(name, author, items).data())
    if len(json.dumps(pack.data(), ensure_ascii=False).encode()) > MAX_BYTES - 128:
        raise ValueError('32 MiB')
    return pack


def installed():
    for path in sorted(Path(_config_dir(), 'extensions').glob('*.rbarpack')):
        try:
            data = _read(path)
            pack = parse(data)
            if pack.path != path:
                continue
            pack.enabled = data.get('enabled', True) is True
            yield pack
        except ERRORS as exc:
            logging.warning('忽略无效资源包 %s: %s', path, exc)


def library(kind):
    for pack in installed():
        if pack.enabled:
            for item in pack.items:
                if KINDS[item['data']['app']] == kind:
                    yield f'{pack.name} / {item["name"]}', decode(item)
