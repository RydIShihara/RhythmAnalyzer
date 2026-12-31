"""Dispatch 15-second Canvas jobs and mux each video with one continuous audio track."""
import base64
from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from typing import Callable

from rhythm_parser.runtime import check_cancelled
from rhythm_parser.render.media import FPS, PREROLL
from rhythm_parser.render.segments import FFMPEG, SEGMENT, RenderProcesses, join_parts, render_parts, worker_count


@dataclass
class Render:
    data: dict
    frames: int
    output: Path
    audio: Path | None
    record: Callable[[], None]


def _scene(root, data, target):
    if 'material' in data:
        from rhythm_parser.render.topview.materials import texture_png
        material = data['material']
        material['urls'] = {key: 'data:image/png;base64,' + base64.b64encode(texture_png(root, name)).decode()
                            for key, name in material['assets'].items()}
    target.write_text(json.dumps(dict(data=data, fps=FPS, preroll=PREROLL),
                                 ensure_ascii=False, allow_nan=False), encoding='utf-8')


def _segment(processes, root, scene, part, start, count, options, threads, progress):
    size = f"{options['width']}x{options['height']}"
    command = FFMPEG + ['-filter_threads', '1', '-f', 'rawvideo', '-pix_fmt', 'rgba', '-s', size,
                        '-r', str(FPS), '-i', 'pipe:0', '-an', '-c:v', 'libx264', '-threads', str(threads),
                        '-pix_fmt', 'yuv420p', '-crf', '18', '-preset', 'veryfast',
                        '-video_track_timescale', str(FPS * 1000), str(part)]
    node = ['node', '--expose-gc', 'web/export.js', str(start), str(count)]
    with scene.open('rb') as stream, processes.start(
            node, cwd=root, stdin=stream, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as renderer:
        with processes.start(command, stdin=renderer.stdout) as encoder:
            renderer.stdout.close()
            received, errors = 0, []
            for line in renderer.stderr:
                if line.startswith(b'frame '):
                    current = int(line[6:])
                    progress(current - received)
                    received = current
                else:
                    errors.append(line.decode('utf-8', errors='replace'))
            code = renderer.wait()
            if code or received != count:
                raise RuntimeError(f'{part.name} 渲染失败（退出码 {code}，{received}/{count} 帧）' + ''.join(errors))
            if encoder.wait():
                raise RuntimeError(f'{part.name} 编码失败')


def _mux(processes, video, parts, temp):
    audio_input, audio_filter = [], ''
    if video.audio:
        audio_input = ['-i', str(video.audio)]
        audio_filter = f'adelay={PREROLL * 1000}:all=1,apad,atrim=end={video.frames / FPS}'
    join_parts(processes, parts, temp, name=video.output.name, audio_input=audio_input, audio_filter=audio_filter)


def encode(root, videos, workers=0):
    videos = [v for v in videos if v is not None]
    if not videos:
        return
    if not shutil.which('node') or not (root / 'node_modules/@napi-rs/canvas').is_dir():
        raise RuntimeError('视频导出需要 Node.js，请安装后在项目根目录运行 npm ci')
    cpus = os.cpu_count() or 1
    total = sum(v.frames for v in videos)
    chunks = sum((v.frames + SEGMENT - 1) // SEGMENT for v in videos)
    workers = worker_count(cpus, chunks, workers)
    threads = max(1, (cpus - workers) // workers)
    print(f'并行渲染：{chunks} 段，每段 15 秒，{workers} 路并发', flush=True)
    processes = RenderProcesses()
    with TemporaryDirectory(prefix='.render-', dir=videos[0].output.parent) as directory:
        folder = Path(directory).resolve()
        parts = [[] for _ in videos]
        for i, video in enumerate(videos):
            check_cancelled()
            _scene(root, video.data, folder / f'{i}.json')
        def jobs():
            # Interleave tracks so an available worker can take either one.
            for start in range(0, max(v.frames for v in videos), SEGMENT):
                for i, video in enumerate(videos):
                    count = min(SEGMENT, video.frames - start)
                    if count <= 0:
                        continue
                    part = folder / f'{i}-{start}.mp4'
                    parts[i].append(part)
                    yield root, folder / f'{i}.json', part, start, count, video.data['options'], threads

        render_parts(processes, jobs(), _segment, workers=workers, frames=total, label='渲染视频')
        for i, video in enumerate(videos):
            _mux(processes, video, parts[i], folder / f'{i}.mp4')
        check_cancelled()
        for i, video in enumerate(videos):
            (folder / f'{i}.mp4').replace(video.output)
            video.record()
