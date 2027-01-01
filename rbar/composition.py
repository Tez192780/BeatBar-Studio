"""Compile timeline video and audio into a finite FFmpeg graph for the live bar pipe."""
from __future__ import annotations

from math import ceil
import os

from .encoding import VIDEO_FORMATS


def source_conflict(project, output):
    path = os.path.normcase(os.path.realpath(output))
    return any(src and os.path.normcase(os.path.realpath(src)) == path
               for src in [project.path, *(clip.path for clip in project.clips)])


def video_spans(project, t0, total, fps):
    """Half-open frame ranges. The first active video wins, as in the preview."""
    def frame(ms):
        return max(0, min(total, ceil((ms - t0) * fps / 1000 - 1e-8)))

    cursor = 0
    for clip in project.video_clips:
        start = max(cursor, frame(clip.offset_ms))
        end = frame(clip.end_ms())
        if end <= start:
            continue
        if cursor < start:
            yield cursor, start, None
        yield start, end, clip
        cursor = end
    if cursor < total:
        yield cursor, total, None


def composite_inputs(project, w, h, fps, t0, total, rect):
    """Return extra inputs and maps. Input 0 is the transparent, tightly sized BeatBar."""
    x, y, _, _ = rect
    duration = total / fps
    t1 = t0 + duration * 1000
    inputs, filters, video, audio = [], [], [], []
    index = 0

    def source(clip, at, length, kind):
        nonlocal index
        if not os.path.isfile(clip.path):
            raise FileNotFoundError(f'找不到媒体文件：{clip.path}')
        seek = max(0., clip.timeline_to_source(at) / 1000)
        inputs.extend(['-ss', f'{seek:.9f}', '-t', f'{length:.9f}', '-threads', '2',
                       '-an' if kind == 'v' else '-vn', '-i', os.path.abspath(clip.path)])
        index += 1
        return f'[{index}:{kind}:0]'

    for first, end, clip in video_spans(project, t0, total, fps):
        count = end - first
        label = f'[v{len(video)}]'
        if clip is None:
            chain = f'color=black:s={w}x{h}:r={fps}'
        else:
            stream = source(clip, t0 + first * 1000 / fps, count / fps + .2, 'v')
            chain = (f'{stream}setpts=PTS-STARTPTS,fps={fps}:start_time=0,'
                     f'scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2,'
                     f'pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:black,tpad=stop_mode=clone:stop={count}')
        filters.append(f'{chain},trim=end_frame={count},format=yuv420p,setsar=1,setpts=N/({fps}*TB){label}')
        video.append(label)
    if not index:
        raise ValueError('导出区间内没有视频片段')
    filters.append(''.join(video) + f'concat=n={len(video)}:v=1:a=0,settb=1/{fps},setpts=N[base]')
    filters.append(f'[base][0:v]overlay=x={x}:y={y}:format=rgb:shortest=1,format=yuv420p[out]')

    ex = project.export
    for clip in (project.audio_clips if ex.audio_kbps else ()):
        start, end = max(t0, clip.offset_ms), min(t1, clip.end_ms())
        if not clip.has_audio or end <= start:
            continue
        stream = source(clip, start, (end - start) / 1000, 'a')
        delay = round((start - t0) * 48)
        label = f'[a{len(audio)}]'
        filters.append(f'{stream}aresample=48000,aformat=channel_layouts=stereo,asetpts=N/SR/TB,'
                       f'adelay={delay}S:all=1{label}')
        audio.append(label)
    maps = ['-map', '[out]']
    if audio:
        filters.append(''.join(audio) + f'amix=inputs={len(audio)}:normalize=0,apad=whole_len={round(duration * 48000)},'
                       f'atrim=end_sample={round(duration * 48000)},asetpts=N/SR/TB[mix]')
        maps.extend(['-map', '[mix]', '-c:a', VIDEO_FORMATS[ex.video_format].audio, '-b:a', f'{ex.audio_kbps}k'])
    else:
        maps.append('-an')
    return inputs + ['-filter_complex', ';'.join(filters)] + maps + ['-r', str(fps), '-t', f'{duration:.9f}']
