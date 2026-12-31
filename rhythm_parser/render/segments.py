"""Shared scheduling and joining for segmented video exports."""
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
from contextlib import contextmanager
import os
import subprocess
from threading import Lock

from rhythm_parser.render.media import FPS
from rhythm_parser.runtime import check_cancelled, report_progress, tqdm

SEGMENT = 15 * FPS
FLAGS = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
FFMPEG = ['ffmpeg', '-nostdin', '-hide_banner', '-loglevel', 'error', '-y']


class RenderProcesses:
    """One batch owns all its subprocesses, including both ends of each pipe."""
    def __init__(self):
        self.lock = Lock()
        self.active = set()
        self.stopped = False

    @contextmanager
    def start(self, command, **kwargs):
        with self.lock:
            if self.stopped:
                raise RuntimeError('渲染已停止')
            process = subprocess.Popen(command, creationflags=FLAGS, **kwargs)
            self.active.add(process)
        try:
            with process:
                try:
                    yield process
                finally:
                    if process.poll() is None:
                        process.kill()
        finally:
            with self.lock:
                self.active.remove(process)

    def stop(self):
        with self.lock:
            self.stopped = True
            for process in self.active:
                if process.poll() is None:
                    process.kill()


def worker_count(cpus, jobs, configured):
    return min(jobs, configured or max(1, round(cpus * 0.75)))


def render_parts(processes, jobs, render, *, workers, frames, label):
    with tqdm(total=frames, desc=label, unit='帧') as bar, ThreadPoolExecutor(workers) as pool:
        lock = Lock()

        def advance(delta):
            with lock:
                bar.update(delta)

        pending = set()
        try:
            for args in jobs:
                check_cancelled()
                pending.add(pool.submit(render, processes, *args, advance))
            while pending:
                check_cancelled()
                done, pending = wait(pending, timeout=.2, return_when=FIRST_EXCEPTION)
                for task in done:
                    task.result()
        except BaseException:
            for task in pending:
                task.cancel()
            processes.stop()
            raise


def join_parts(processes, parts, output, *, name, audio_input=(), audio_filter=''):
    check_cancelled()
    report_progress(dict(phase='拼接视频中', file=name))
    print(f'拼接视频：{name}', flush=True)
    listing = output.with_suffix('.txt')
    listing.write_text(''.join(f"file '{part.name}'\n" for part in parts), encoding='ascii')
    command = [*FFMPEG, '-f', 'concat', '-i', str(listing), *audio_input, '-map', '0:v:0']
    if audio_input:
        command += ['-map', '1:a:0', '-af', audio_filter, '-c:a', 'aac', '-b:a', '192k']
    command += ['-c:v', 'copy', '-movflags', '+faststart', str(output)]
    with processes.start(command) as process:
        while process.poll() is None:
            check_cancelled()
            try:
                process.wait(timeout=.2)
            except subprocess.TimeoutExpired:
                pass
        if process.returncode:
            raise RuntimeError(f'{name} 拼接失败，请查看 FFmpeg 日志')
