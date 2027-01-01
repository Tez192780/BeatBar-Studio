"""Commit explicitly accepted analysis results in one undo step."""
from collections import defaultdict

from ..model import Note
from ..timing import BpmSegment


def candidates(project, attacks, key):
    lane = project.theme.active_rows().index(key)
    return [Note(a.t, key, lane, clip_id=a.clip_id) for a in attacks
            if project.chart.find_at(a.t, lane, 25.) is None]


def commit(doc, notes, drifts):
    if not notes and not drifts:
        return
    if not drifts:
        doc.add_notes('辅助制谱', notes)
    else:
        by_clip = defaultdict(list)
        for drift in drifts:
            by_clip[drift.clip_id].append(drift)

        def apply():
            doc.project.chart.notes.extend(notes)
            for cid, changes in by_clip.items():
                clip = doc.project.clip_by_id(cid)
                tm = clip.timemap
                segments = {s.time_ms: s.bpm for s in tm.segments}
                for drift in sorted(changes, key=lambda item: item.start):
                    start = clip.timeline_to_source(drift.start)
                    end = clip.timeline_to_source(drift.end)
                    segments[start] = drift.suggested
                    segments.setdefault(end, tm.bpm_at(end))
                tm.set_segments([BpmSegment(t, bpm) for t, bpm in segments.items()])

        doc.edit('辅助制谱', apply, include_clips=True)
    if notes:
        doc.set_selection(notes)
