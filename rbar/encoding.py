"""Supported output combinations. Container, encoder and audio always change together."""
from dataclasses import dataclass


@dataclass(frozen=True)
class VideoFormat:
    label: str
    suffix: str
    encoder: str
    audio: str = 'aac'


VIDEO_FORMATS = {
    'mp4_h264': VideoFormat('MP4 · H.264', '.mp4', 'libx264'),
    'mp4_hevc': VideoFormat('MP4 · H.265 / HEVC', '.mp4', 'libx265'),
    'mkv_h264': VideoFormat('MKV · H.264', '.mkv', 'libx264'),
    'mkv_hevc': VideoFormat('MKV · H.265 / HEVC', '.mkv', 'libx265'),
    'mov_h264': VideoFormat('MOV · H.264', '.mov', 'libx264'),
    'mov_hevc': VideoFormat('MOV · H.265 / HEVC', '.mov', 'libx265'),
    'webm_vp9': VideoFormat('WebM · VP9', '.webm', 'libvpx-vp9', 'libopus'),
}
BAR_SUFFIXES = {'mov_qtrle': '.mov', 'mov_prores': '.mov', 'webm_vp9': '.webm',
                'webm_vp8': '.webm', 'mp4_black': '.mp4', 'png_seq': ''}
BAR_BITRATE = {'webm_vp8', 'webm_vp9', 'mp4_black'}
AUDIO_RATES = (0, 64, 96, 128, 160, 192, 224, 256, 320)


def suffix(ex, composite):
    return VIDEO_FORMATS[ex.video_format].suffix if composite else BAR_SUFFIXES[ex.fmt]


def composite_options(ex):
    spec = VIDEO_FORMATS[ex.video_format]
    vp9 = spec.encoder == 'libvpx-vp9'
    hevc = spec.encoder == 'libx265'
    quality = {'fast': 0, 'balanced': 1, 'high': 2}.get(ex.quality, 1)
    args = ['-c:v', spec.encoder, '-pix_fmt', 'yuv420p']
    if vp9:
        args += ['-row-mt', '1', '-deadline', 'good', '-cpu-used', ('5', '3', '2')[quality]]
    else:
        args += ['-preset', ('veryfast', 'medium', 'slow')[quality]]
        if spec.suffix in ('.mp4', '.mov'):
            args += ['-movflags', '+faststart']
            if hevc:
                args += ['-tag:v', 'hvc1']
    if ex.rate_mode == 'bitrate':
        args += ['-b:v', f'{ex.video_kbps}k']
    else:
        defaults = {'libvpx-vp9': (36, 30, 24), 'libx265': (25, 22, 19), 'libx264': (20, 17, 14)}[spec.encoder]
        crf = ex.video_crf if ex.rate_mode == 'crf' else defaults[quality]
        args += ['-crf', str(crf)]
        if vp9:
            args += ['-b:v', '0']
    return args
