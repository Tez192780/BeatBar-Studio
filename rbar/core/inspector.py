"""Read-only chart review. Only exact copies are eligible for removal."""
from __future__ import annotations

from dataclasses import dataclass
from heapq import heappop, heappush

from .notes import snap
from ..model import Note, Project


@dataclass(frozen=True)
class Finding:
    at: float
    rule: str
    note: Note | None = None
    ms: float = 0


def _rgb(value):
    if not isinstance(value, str) or not value.startswith('#') or len(value) != 7:
        return None
    try:
        channels = tuple(bytes.fromhex(value[1:]))
        return channels if len(channels) == 3 else None
    except ValueError:
        return None


def _background(project):
    ex, plate = project.export, project.theme.plate
    background = _rgb({'black': '#000000', 'white': '#ffffff', 'color': ex.bg_color}.get(ex.background))
    if plate.mode == 'none' or plate.alpha <= 0:
        return background
    foreground = _rgb(plate.color)
    if not foreground or plate.alpha >= 1:
        return foreground
    if background:
        return tuple(a * plate.alpha + b * (1 - plate.alpha) for a, b in zip(foreground, background))
    return None


def _luma(rgb):
    def linear(c):
        c /= 255
        return c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4
    return sum(linear(c) * weight for c, weight in zip(rgb, (.2126, .7152, .0722)))


def inspect(project: Project, export_range, divisor=4., close_ms=60, gap_ms=4000, grid_ms=25):
    start, end = export_range
    background = _background(project)
    unknown = False
    findings = []
    seen, colors = set(), set()
    previous = None
    last_end = 0
    holds = {}
    for note in project.chart.notes:
        t = note.t
        if note.values() in seen:
            findings.append(Finding(t, 'duplicate', note))
            continue
        seen.add(note.values())
        if previous:
            distance = t - previous.t
            if 0 < distance < close_ms:
                findings.append(Finding(t, 'close', note, distance))
            if t - last_end >= gap_ms:
                findings.append(Finding(t, 'gap', note, t - last_end))
        if holds.get(note.type, -1) > t:
            findings.append(Finding(t, 'covered', note, holds[note.type] - t))
        elif previous and t == previous.t and note.type == previous.type:
            findings.append(Finding(t, 'overlap', note))
        holds[note.type] = max(note.end, holds.get(note.type, 0))
        last_end = max(last_end, note.end)
        previous = note
        clip = project.audio_clip_at(t)
        if (project.audio_clips and not clip) or (project.media_end_ms() and note.end > project.media_end_ms()):
            findings.append(Finding(t, 'outside', note))
        elif divisor > 0:
            delta = t - snap(project, t, divisor, clip)
            if abs(delta) > grid_ms:
                findings.append(Finding(t, 'grid', note, delta))
        if start <= t < end < note.end:
            findings.append(Finding(t, 'hold_cut', note, note.end - end))
        if note.type not in colors:
            colors.add(note.type)
            style = project.theme.styles.get(note.type)
            color = _rgb(style.color) if style and not style.image else None
            if not color or not background:
                unknown = True
            else:
                a, b = sorted((_luma(background), _luma(color)))
                if (b + .05) / (a + .05) < 1.5:
                    findings.append(Finding(t, 'contrast', note))

    active, flashes = [], []
    for cue in sorted(project.effects, key=lambda c: c.t):
        for heap in (active, flashes):
            while heap and heap[0] <= cue.t:
                heappop(heap)
        for spec in cue.specs:
            if not spec.enabled:
                continue
            tail = cue.t + project.effect_duration(cue, spec)
            if start <= cue.t < end < tail:
                findings.append(Finding(cue.t, 'fx_cut', ms=tail - end))
            heappush(active, tail)
            if len(active) == 6:
                findings.append(Finding(cue.t, 'stack'))
            if spec.kind == 'flash':
                heappush(flashes, tail)
                if len(flashes) == 2:
                    findings.append(Finding(cue.t, 'flash'))
    # Simultaneous FX with the same cutoff need only one row.
    return sorted(dict.fromkeys(findings), key=lambda f: f.at), unknown


def remove_duplicates(doc, checked):
    selected = {f.note for f in checked if f.rule == 'duplicate'}
    # Recheck the live chart: never remove the sole remaining copy after other edits.
    seen, remove = set(), []
    for note in doc.project.chart.notes:
        if note in selected and note.values() in seen:
            remove.append(note)
        seen.add(note.values())
    if remove:
        doc.remove_notes('清理重复音符', remove)
        doc.set_selection(doc.selection.difference(remove))
    return len(remove)
