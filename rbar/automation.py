"""Project-wide visual tracks, evaluated from the current timestamp without mutating the project."""
from dataclasses import dataclass, field, replace

from .effect_types import Parameter
from .keyframes import Keyframe, read_channels, sample


PARAMETERS = {
    'speed': Parameter('运动速度倍率', 1, .25, 4, .01, '×'),
    'size': Parameter('音符大小倍率', 1, .1, 3, .01, '×'),
    'plate': Parameter('底板不透明度', 30, 0, 100, .1, '%'),
    'judge': Parameter('判定点位置', 50, 5, 95, .1, '%'),
    'rotation': Parameter('整体旋转', 0, -180, 180, .1, '°'),
}


@dataclass
class Automation:
    duration: float = 1.
    tracks: dict[str, tuple[Keyframe, ...]] = field(default_factory=dict)
    disabled: list[str] = field(default_factory=list)

    @classmethod
    def read(cls, raw):
        if not isinstance(raw, dict):
            return cls()
        duration = raw.get('duration')
        if type(duration) not in (int, float) or not 1 <= duration <= 86400000:
            return cls()
        tracks = read_channels(PARAMETERS, raw.get('tracks'))
        disabled = raw.get('disabled')
        return cls(duration, tracks, [k for k in tracks if isinstance(disabled, list) and k in disabled])

    def extend(self, duration):
        # Extending the song must not shift existing transitions.
        if duration <= self.duration:
            return
        ratio = self.duration / duration
        self.tracks = {key: tuple(replace(point, time=point.time * ratio) for point in points)
                       for key, points in self.tracks.items()}
        self.duration = duration

    def values(self, ms):
        return {key: sample(track, ms / self.duration) for key, track in self.tracks.items()
                if track and key not in self.disabled}


def evaluate(project, ms):
    rs, theme = project.render, project.theme
    values = rs.automation.values(ms)
    if values:
        rs = replace(rs, approach_s=rs.approach_s / values.get('speed', 1.),
                     note_size=rs.note_size * values.get('size', 1.),
                     judge_ratio=values.get('judge', rs.judge_ratio * 100) / 100)
        if 'plate' in values:
            theme = replace(theme, plate=replace(theme.plate, alpha=values['plate'] / 100))
    return rs, theme, values.get('rotation', 0.)
