import json
import math
import os
import subprocess
import wave
from fractions import Fraction
from functools import lru_cache
from pathlib import Path

WIDTH, HEIGHT, FPS = 1920, 1080, 60
PREROLL = 3
RHYTHM_HEIGHT = 192
# Direct renderer version, shared by video.py and the artifacts state query.
# Version 6 uses the shared CairoSVG palette and Pillow text runs.
RENDERER_VERSION = 9


def audio_duration(path):
    path = Path(path)
    stat = path.stat()
    stamp = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
    return _audio_duration(path, stamp)


def audio_source_signature(paths):
    """Return a lightweight, ordered signature of present and absent audio inputs."""
    signature = []
    for path in paths:
        path = Path(path)
        try:
            stat = path.stat()
            record = (path.name, stat.st_dev, stat.st_ino, stat.st_size,
                      stat.st_mtime_ns, stat.st_ctime_ns)
        except OSError:
            record = (path.name, None, None, None, None, None)
        signature.append(record)
    return json.dumps(signature, separators=(',', ':'))


@lru_cache(maxsize=128)
def _audio_duration(path, stamp):
    """Read WAV duration from its header, falling back to FFprobe metadata."""
    try:
        with wave.open(str(path), 'rb') as audio_file:
            sample_rate = audio_file.getframerate()
            if sample_rate:
                return audio_file.getnframes() / sample_rate
    except (wave.Error, EOFError):
        pass
    result = subprocess.run(
        ['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
         '-of', 'default=noprint_wrappers=1:nokey=1', str(path)],
        capture_output=True, text=True, encoding='utf-8', check=True,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
    return float(result.stdout.strip())


STRIP_CENTER = HEIGHT / 2 + 430


TOPVIEW_HEIGHT = int(STRIP_CENTER - RHYTHM_HEIGHT / 2)


def topview_size(has_six):
    # H.264 4:2:0 requires even dimensions; round proportional width to even.
    width = round((810 if has_six else 648) * TOPVIEW_HEIGHT / 1080 / 2) * 2
    return width, TOPVIEW_HEIGHT


def video_stamp(path):
    stat = path.stat()
    return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)


def probe(path):
    path = Path(path).resolve()
    try:
        stamp = video_stamp(path)
    except OSError as error:
        raise ValueError('无法读取视频信息，请确认视频有效并已安装 FFprobe') from error
    info = _probe(path, stamp)
    if video_stamp(path) != stamp:
        raise ValueError('视频文件已变化，请刷新后重试')
    return dict(info)


@lru_cache(maxsize=128)
def _probe(path, stamp):
    try:
        result = subprocess.run(['ffprobe', '-v', 'error', '-show_streams', '-show_format', '-of', 'json', str(path)],
                                capture_output=True, text=True, encoding='utf-8', check=True,
                                creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
    except (OSError, subprocess.CalledProcessError) as error:
        raise ValueError('无法读取视频信息，请确认视频有效并已安装 FFprobe') from error
    info = json.loads(result.stdout)
    video = next((item for item in info['streams'] if item['codec_type'] == 'video'), None)
    if not video:
        raise ValueError('所选文件不含视频轨道')
    rate = video.get('avg_frame_rate', '60/1')
    fps = float(Fraction(rate)) if rate != '0/0' else FPS
    nominal = video.get('r_frame_rate', '0/0')
    nominal_fps = float(Fraction(nominal)) if nominal != '0/0' else 0
    is_60fps = (math.isclose(fps, FPS, rel_tol=0, abs_tol=.001)
                and math.isclose(nominal_fps, FPS, rel_tol=0, abs_tol=.001))
    if math.isclose(fps, round(fps), rel_tol=0, abs_tol=.001):
        fps = round(fps)
    return dict(width=video['width'], height=video['height'], fps=fps or FPS, is_60fps=is_60fps,
                duration=float(info['format']['duration']))
