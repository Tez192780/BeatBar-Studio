"""Reusable note and effect phrases. Only the boundary to Project uses milliseconds."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass
import json
import math
from pathlib import Path

from ..model import EFFECT_KINDS, EffectCue, EffectSpec, Note, Project
from ..storage import atomic_text
from ..timing import BpmSegment, TimeMap

MAX_EVENTS = 20000
MAX_BYTES = 8 * 1024 * 1024


@dataclass(frozen=True)
class Hit:
    beat: float
    key: str
    length: float = 0
    side: int = 0


@dataclass(frozen=True)
class Accent:
    beat: float
    length: float
    spec: EffectSpec


@dataclass
class Pattern:
    beats: float
    hits: list[Hit]
    accents: list[Accent]

    def keys(self):
        return list(dict.fromkeys([h.key for h in self.hits] +
                                  [a.spec.note_type for a in self.accents if a.spec.note_type]))


@dataclass
class Placement:
    start: float
    end: float
    notes: list[Note]
    cues: list[EffectCue]
    skipped: int


class PatternLimit(ValueError):
    pass


def _clock(project: Project) -> TimeMap:
    """Integrate local BPM across trims and clip boundaries without restarting beat zero."""
    base = project.chart.timemap
    if not project.audio_clips:
        return base
    points = {0., *(s.time_ms for s in base.segments)}
    for clip in project.audio_clips:
        points.update((clip.offset_ms, clip.end_ms()))
        points.update(clip.source_to_timeline(s.time_ms) for s in clip.timemap.segments
                      if clip.src_start_ms < s.time_ms < clip.source_end_ms())
    segments = []
    for t in sorted(points):
        # At a shared edge use the speed on the right, not that of the ending clip.
        tm, source = project.effect_clock(t + 1e-6)
        bpm = tm.bpm_at(source)
        if not segments or bpm != segments[-1].bpm:
            segments.append(BpmSegment(t, bpm))
    return TimeMap(segments, segments[0].time_ms)


def capture(project: Project, start: float, end: float) -> Pattern:
    """Include attacks in [start, end); tails may ring past the repeat boundary."""
    tm = _clock(project)
    origin = tm.beat(start)
    hits = [Hit(tm.beat(n.t) - origin, n.type, tm.beat(n.end) - tm.beat(n.t), n.side)
            for n in project.chart.in_range(start, end) if start <= n.t < end]
    accents = []
    for cue in project.effects:
        if start <= cue.t < end:
            beat = tm.beat(cue.t)
            for spec in cue.specs:
                duration = project.effect_duration(cue, spec)
                accents.append(Accent(beat - origin, tm.beat(cue.t + duration) - beat,
                                      EffectSpec.from_dict(spec.to_dict())))
    if len(hits) + len(accents) > MAX_EVENTS:
        raise PatternLimit()
    return Pattern(tm.beat(end) - origin, hits, accents)


def save(path, pattern: Pattern):
    data = {'app': 'rbar-pattern', 'version': 1, 'beats': pattern.beats,
            'notes': [asdict(h) for h in pattern.hits],
            'effects': [{'beat': a.beat, 'length': a.length, 'spec': a.spec.to_dict()}
                        for a in pattern.accents]}
    text = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)
    if len(text.encode()) > MAX_BYTES:
        raise PatternLimit()
    with atomic_text(path) as stream:
        stream.write(text)


def load(path) -> Pattern:
    with Path(path).open('rb') as stream:
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise PatternLimit()
    return read_pattern(json.loads(raw.decode('utf-8-sig')))


def read_pattern(data) -> Pattern:
    if not isinstance(data, dict) or data.get('app') != 'rbar-pattern' or data.get('version') != 1:
        raise ValueError('Invalid pattern format')
    beats = float(data['beats'])
    notes, effects = data['notes'], data['effects']
    if (not 0 < beats <= 1728000 or not isinstance(notes, list) or not isinstance(effects, list)
            or not 0 < len(notes) + len(effects) <= MAX_EVENTS):
        raise ValueError('Invalid pattern size')
    hits, accents = [], []
    for item in notes:
        hit = Hit(**item)
        if (not 0 <= hit.beat < beats or not 0 <= hit.length <= 1728000
                or not isinstance(hit.key, str) or not hit.key or hit.side not in (-1, 0, 1)):
            raise ValueError('Invalid note')
        hits.append(hit)
    for item in effects:
        beat, length, raw_spec = float(item['beat']), float(item['length']), item['spec']
        if not 0 <= beat < beats or not 0 < length <= 1728000 or raw_spec['kind'] not in EFFECT_KINDS:
            raise ValueError('Invalid effect')
        spec = EffectSpec.from_dict(raw_spec)
        if not 0 <= spec.intensity <= 3 or not 0 < spec.dur_ms <= 86400000:
            raise ValueError('Invalid parameters')
        accents.append(Accent(beat, length, spec))
    return Pattern(beats, hits, accents)


def presets(rows, lane=0):
    first, second = rows[lane % len(rows)], rows[(lane + 1) % len(rows)]

    def regular(divisor):
        return Pattern(4, [Hit(i / divisor, first) for i in range(4 * divisor)], [])

    ramp = [0, 1, 2, 2.5, 3, 3.25, 3.5, 3.75]
    return {
        '四分音符': regular(1), '八分音符': regular(2), '十六分音符': regular(4),
        '交替': Pattern(4, [Hit(i / 2, second if i % 2 else first) for i in range(8)], []),
        '三连音': regular(3),
        '渐快': Pattern(4, [Hit(b, first) for b in ramp], []),
        '渐慢': Pattern(4, [Hit(3.75 - b, first) for b in reversed(ramp)], []),
        '长按接连打': Pattern(4, [Hit(0, first, 2)] + [Hit(2 + i / 4, second) for i in range(8)], []),
        '双击停顿': Pattern(4, [Hit(b, first) for b in (0, .25, 2, 2.25)], []),
        '渐强收尾': Pattern(4, [Hit(b, first) for b in ramp],
                        [Accent(i, .5, EffectSpec('burst', 250, (i + 1) / 4, beats=.5)) for i in range(4)]),
    }


def place(project: Project, pattern: Pattern, start: float, *, repeats=1, speed=1., mirror=False,
          reverse=False, mapping=None) -> Placement:
    """Build an independent preview. Commit this exact result, not a second generation."""
    events = len(pattern.hits) + len(pattern.accents)
    if not 0 < events * repeats <= MAX_EVENTS or speed not in (.5, 1, 2):
        raise PatternLimit()
    tm = _clock(project)
    origin = tm.beat(start)
    end = tm.ms(origin + pattern.beats * repeats / speed)
    if not math.isfinite(end) or not 0 <= start < end <= 86400000:
        raise PatternLimit()
    rows = project.theme.active_rows()
    keys = pattern.keys()
    mapping = mapping or {}
    target = {k: mapping.get(k, k if k in rows else rows[i % len(rows)]) for i, k in enumerate(keys)}
    if mirror:
        target = dict(zip(keys, reversed(target.values())))
    # Reflect attacks together, so synchronized FX never separate from their notes.
    times = [h.beat for h in pattern.hits] + [a.beat for a in pattern.accents]
    axis = min(times) + max(times)
    notes, groups, seen = [], defaultdict(list), set()
    existing = {(round(c.t, 3), s.kind) for c in project.effects for s in c.specs}
    skipped = 0

    def position(event, index):
        offset = axis - event.beat if reverse else event.beat
        beat = origin + (index * pattern.beats + offset) / speed
        t = round(tm.ms(beat), 6)
        duration = round(tm.ms(beat + event.length / speed) - t, 6) if event.length else 0
        if t + duration > 86400000:
            raise PatternLimit()
        return t, duration

    for index in range(repeats):
        for hit in pattern.hits:
            t, duration = position(hit, index)
            clip = project.audio_clip_at(t)
            if clip and clip.end_ms() == t:
                clip = project.audio_clip_at(t + 1e-6) or clip
            key = target[hit.key]
            lane = rows.index(key)
            identity = round(t, 3), lane
            if ((project.audio_clips and not clip) or identity in seen
                    or project.chart.find_at(t, lane, .5) is not None):
                skipped += 1
                continue
            seen.add(identity)
            notes.append(Note(t, key, lane, max(0, duration), -hit.side if mirror else hit.side,
                              clip.id if clip else ''))
        for accent in pattern.accents:
            t, duration = position(accent, index)
            if (round(t, 3), accent.spec.kind) in existing:
                skipped += 1
                continue
            spec = EffectSpec.from_dict(accent.spec.to_dict())
            spec.note_type = target.get(spec.note_type, spec.note_type)
            spec.dur_ms = max(1., duration)
            # Beat-locked effects use one clip's clock; fall back to ms across incompatible clocks.
            if spec.beats:
                spec.beats = project.effect_beats(t, spec.dur_ms)
                if abs(project.effect_duration(EffectCue(t, [spec]), spec) - spec.dur_ms) > .01:
                    spec.beats = 0.
            groups[t].append(spec)
    notes.sort(key=lambda n: n.t)
    return Placement(start, end, notes, [EffectCue(t, groups[t]) for t in sorted(groups)], skipped)


def insert(doc, result: Placement):
    if not result.cues:
        if result.notes:
            doc.add_notes('插入节奏模式', result.notes)
            doc.set_selection(result.notes)
        return
    if not result.notes:
        from .effects import insert_cues
        insert_cues(doc, result.cues, '插入节奏模式')
        return

    def apply():
        doc.project.chart.notes.extend(result.notes)
        doc.project.effects.extend(result.cues)
        doc.project.sort_effects()
        doc.state.select_effects(())

    doc.edit('插入节奏模式', apply)
    doc.set_selection(result.notes)
