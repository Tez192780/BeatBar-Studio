"""Expand a rhythm rule into ordinary, independently editable effect cues."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import json
import math
from pathlib import Path

from ..model import EFFECT_KINDS, EffectCue, EffectSpec, Project
from ..storage import write_json


@dataclass(frozen=True)
class Rule:
    mode: str
    start: float
    end: float
    interval: float = 1
    offset: float = 0
    note_type: str = ''
    density: int = 5
    skip_duplicates: bool = True
    release: bool = False


class TooManyEffects(ValueError):
    pass


def _beat_times(project, rule):
    # Treat each source's beat zero as the anchor, including trimmed and shifted clips.
    for clip in project.audio_clips or [None]:
        start, end = rule.start, rule.end
        if clip:
            start = max(start, clip.offset_ms)
            end = min(end, clip.end_ms())
        if start >= end:
            continue
        tm = clip.timemap if clip else project.chart.timemap
        shift = clip.src_start_ms - clip.offset_ms if clip else 0
        first = math.ceil(tm.beat(start + shift) / rule.interval - 1e-9)
        last = math.ceil(tm.beat(end + shift) / rule.interval - 1e-9)
        for i in range(first, last):
            yield tm.ms(i * rule.interval) - shift


def _dense_ranges(times, threshold):
    """Merge overlapping one-second windows containing enough distinct attacks."""
    start = end = None
    for i in range(threshold - 1, len(times)):
        left = times[i - threshold + 1]
        if times[i] - left > 1000:
            continue
        if end is not None and left > end:
            yield start, end
            start = None
        if start is None:
            start = left
        end = times[i] + 150
    if start is not None:
        yield start, end


def triggers(project: Project, rule: Rule, selected=()):
    if rule.mode == 'once':
        yield rule.start, None, False
    elif rule.mode == 'range':
        yield rule.start, rule.end, False
    elif rule.mode == 'beat':
        for time in _beat_times(project, rule):
            yield time, None, False
    else:
        notes = project.chart.in_range(rule.start - project.chart.max_dur, rule.end)
        attacks = []
        for note in notes:
            if rule.note_type and note.type != rule.note_type:
                continue
            if rule.mode == 'selected' and note not in selected:
                continue
            if rule.mode == 'hold':
                if note.dur > 0 and note.end > rule.start and note.t < rule.end:
                    yield max(rule.start, note.t), min(rule.end, note.end), note.end <= rule.end
            elif rule.start <= note.t < rule.end and (not attacks or note.t != attacks[-1]):
                attacks.append(note.t)
        if rule.mode == 'dense':
            for start, end in _dense_ranges(attacks, rule.density):
                yield start, min(end, rule.end), False
        elif rule.mode in ('note', 'selected'):
            for time in attacks:
                yield time, None, False


def generate(project: Project, rule: Rule, template: list[EffectCue], selected=()) -> list[EffectCue]:
    """Group simultaneous outputs, never mutate the source or the template."""
    if rule.end <= rule.start or rule.interval <= 0 or rule.density < 2 or not template:
        return []
    existing = set()
    if rule.skip_duplicates:
        existing = {(round(cue.t, 3), spec.kind) for cue in project.effects for spec in cue.specs}
    groups = defaultdict(list)
    emitted = set()
    count = 0

    def add(t, spec):
        nonlocal count
        t = round(t, 3)
        if t < 0 or (t, spec.kind) in existing:
            return
        identity = (t, json.dumps(spec.to_dict(), sort_keys=True))
        if identity in emitted:
            return
        emitted.add(identity)
        count += 1
        if count > 20000:
            raise TooManyEffects()
        groups[t].append(spec)

    for anchor, stop, ends_hold in triggers(project, rule, selected):
        for cue in template:
            start = anchor + cue.t + rule.offset
            if rule.mode != 'once' and not round(rule.start, 3) <= round(start, 3) < round(rule.end, 3):
                continue
            for source in cue.specs:
                spec = EffectSpec.from_dict(source.to_dict())
                if stop is not None:
                    duration = min(rule.end, stop + rule.offset) - start
                    if duration < 1:
                        continue
                    spec.beats = 0
                    spec.dur_ms = duration
                add(start, spec)
        if rule.release and ends_hold and rule.start <= stop + rule.offset <= rule.end:
            add(stop + rule.offset, EffectSpec.from_dict({'kind': 'burst', 'color': template[0].specs[0].color}))
    return [EffectCue(t, groups[t]) for t in sorted(groups)]


def save_group(path, cues):
    start = min(cue.t for cue in cues)
    items = [dict(cue.to_dict(), t=round(cue.t - start, 3)) for cue in cues]
    write_json(path, {'app': 'rbar-effect', 'version': 2, 'cues': items})


def load_group(path):
    data = json.loads(Path(path).read_text('utf-8-sig'))
    return read_group(data)


def read_group(data):
    if not isinstance(data, dict) or data.get('app') != 'rbar-effect':
        raise ValueError('Invalid preset')
    if data.get('version') == 1:
        items = [{'t': 0, 'specs': [data['spec']]}]
    elif data.get('version') == 2:
        items = data['cues']
    else:
        raise ValueError('Unsupported preset version')
    if not isinstance(items, list) or not items:
        raise ValueError('Empty preset')
    cues = []
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get('specs'), list) or not item['specs']:
            raise ValueError('Invalid preset cue')
        if not all(isinstance(raw, dict) and raw.get('kind') in EFFECT_KINDS for raw in item['specs']):
            raise ValueError('Unknown effect')
        cue = EffectCue.from_dict(item)
        if not math.isfinite(cue.t) or cue.t < 0:
            raise ValueError('Invalid time')
        for spec in cue.specs:
            if not math.isfinite(spec.dur_ms) or spec.dur_ms <= 0 or not 0 <= spec.intensity <= 3:
                raise ValueError('Invalid parameters')
        cues.append(cue)
    return sorted(cues, key=lambda cue: cue.t)


def presets():
    """New objects each time so editing a preset never changes future insertions."""
    rainbow = 'bb1:{"kind":"rgb","stops":[[0,"#26e6ff"]],"seconds":1.5,"span":300}'
    return {
        '碎晶': [EffectCue(0, [EffectSpec('crystal', 560, 1.3, '#ffc36b'),
                              EffectSpec('echo', 420, .8, '#fff0cd'), EffectSpec('shake', 170, .22)])],
        '霓虹': [EffectCue(0, [EffectSpec('edge', 1200, 1, rainbow),
                              EffectSpec('wave', 720, .9, '#63ffd1'), EffectSpec('glow', 320, .6, '#b76aff')])],
        '超载': [EffectCue(0, [EffectSpec('split', 310), EffectSpec('glitch', 190, .6),
                              EffectSpec('impact', 360, .7)])],
        '重击': [EffectCue(0, [EffectSpec('charge', 500, 1, '#98eaff', params={'impact': 80})]),
                 EffectCue(400, [EffectSpec('shockwave', 460), EffectSpec('star', 200, 1.1, '#62dbff')])],
        '星河': [EffectCue(0, [EffectSpec('meteor', 2000, 1, '#a492ff'), EffectSpec('orbit', 2000, .8, '#56e6ff'),
                              EffectSpec('infuse', 2000, .55, '#8248db')])],
        '极简': [EffectCue(0, [EffectSpec('echo', 340, .68, params={'count': 1}),
                              EffectSpec('impact', 220, .25), EffectSpec('glow', 250, .25)])],
        '终章': [EffectCue(0, [EffectSpec('infuse', 850, 1, '#ffa342'), EffectSpec('shockwave', 900)]),
                 EffectCue(480, [EffectSpec('crystal', 600, 1.3, '#ff699a'), EffectSpec('dip', 1200)])],
    }
