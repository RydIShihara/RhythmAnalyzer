from rhythm_parser.workbench.jobs import Jobs, settings, selection
from rhythm_parser.files import resource_directory, chart_directory
import importlib.util
import base64
import gzip
from contextlib import ExitStack
from dataclasses import replace
import json
import mimetypes
import os
import re
from pathlib import Path
import secrets
import shutil
import subprocess
from tempfile import TemporaryFile
from threading import RLock
import uuid
from zipfile import BadZipFile
from zlib import error as CompressionError
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse
from rhythm_parser.config import load_config, chart_config, clean_song_title, song_title, SOURCES
from rhythm_parser.chart.timing import (
    parse_timing_text, read_timing, chart_first_note_beat, format_fraction,
    measure_line_preview
)
from rhythm_parser.workbench.preview import live_preview, edited_preview, edit_inputs
from rhythm_parser.workbench.chart_import import MAX_ARCHIVE, import_arc, import_maimai, import_phi, search_phi
from rhythm_parser.workbench.timing_save import save_timing

ROOT = Path(__file__).resolve().parents[2]
from rhythm_parser.workbench.artifacts import modification_time, output_status, completed_steps


STATIC = ROOT / 'web'
FONT_ASSETS = {
    'Exo-VariableFont_wght.ttf': 'font/ttf',
    'Exo-Italic-VariableFont_wght.ttf': 'font/ttf',
    'Edwin-BdIta.otf': 'font/otf',
    'noto-sans-extracondensed.ttf': 'font/ttf',
}


def artifact_names(chart, directory):
    extension = 'mai' if (directory / 'maidata.txt').is_file() else 'phi'
    return (f'note_{chart}.ogg', f'output_{chart}.mp4', f'topview_{chart}.mp4',
            f'final_{chart}.mp4', f'preview_{chart}.mp4', f'rhythm_{chart}.txt',
            f'{chart}p.{extension}', 'cover_4_3.png', 'cover_16_9.png')


def event_data(document):
    return [dict(timestamp=e.position or str(e.timestamp_ms), resolved_ms=float(e.timestamp_ms), bpm=e.bpm, length=str(e.measure_beats),
                 denominator=str(e.note_value), speed=str(e.speed),
                 rules={key: [str(v) for v in values] for key, values in e.line_rules.items()})
            for e in (document.raw_events or document.events)]


def chart_source(values, default='arcaea'):
    source = values.get('source', default)
    if source not in SOURCES:
        raise ValueError('未知谱面类型')
    return source


def timing_document_fields(document):
    if document is None:
        return {'events': [], 'measure_start': None, 'note_start': None, 'offset': '0'}
    return {'events': event_data(document),
            'measure_start': document.measure_start_position,
            'note_start': document.note_start_position,
            'offset': document.offset_position}


class Workbench(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != 'nt'

    def server_bind(self):
        if os.name == 'nt':
            import socket
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def __init__(self, address, root=ROOT):
        self.root = root
        self._jobs = {}
        self._jobs_lock = RLock()
        self._moving_folders = set()
        self.token = secrets.token_urlsafe(32)
        super().__init__(address, Handler)

    def chart_job(self, directory, chart):
        key = (os.path.normcase(str(directory)), chart)
        with self._jobs_lock:
            if key not in self._jobs:
                self._jobs[key] = Jobs(self.root)
            return self._jobs[key]

    def cancel_jobs(self):
        with self._jobs_lock:
            jobs = list(self._jobs.values())
        for job in jobs:
            job.cancel()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send_bytes(self, content, mime, status=200, *, compressed=False, cache_control='no-store'):
        self.send_response(status)
        if compressed:
            self.send_header('Content-Encoding', 'gzip')
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(content)))
        self.send_header('Cache-Control', cache_control)
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()
        self.wfile.write(content)

    def send_json(self, data, status=200):
        content = json.dumps(data, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        compressed = len(content) > 32768 and 'gzip' in self.headers.get('Accept-Encoding', '')
        if compressed:
            content = gzip.compress(content, compresslevel=1)
        self.send_bytes(content, 'application/json; charset=utf-8', status, compressed=compressed)

    def valid_host(self):
        return self.headers.get('Host') in (f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}')

    def query_params(self):
        return {key: values[0] for key, values in parse_qs(urlparse(self.path).query).items()}

    @staticmethod
    def _chart_summary(directory, config, *, detail):
        labels = {}
        if (directory / 'maidata.txt').is_file():
            from rhythm_parser.games.maimai.simai import summary
            labels = summary(directory)
            if not labels:
                return None
            variants = list(labels)
            sources = {str(n): 'maimai' for n in variants}
        else:
            variants = [n for n in (2, 3, 4) if any((directory / name).exists()
                        for name in (f'{n}.aff', f'{n}.json', f'timing_{n}.txt'))] or [2, 3, 4]
            sources = {str(n): ('phi' if (directory / f'{n}.json').exists() else 'arcaea') for n in variants}
        stat = directory.stat(follow_symlinks=False)
        item = {'folder': directory.name, 'charts': variants, 'modified': modification_time(directory),
                'identity': f'{stat.st_dev}:{stat.st_ino}', 'modified_ns': str(stat.st_mtime_ns),
                'sources': sources}
        if labels:
            item['labels'] = labels
        if detail:
            completed = {str(n): completed_steps(directory, n, sources[str(n)], config=config) for n in variants}
            item['completed_steps'] = completed
            item['default_chart'] = max(variants, key=lambda n: (len(completed[str(n)]), bool(labels) and n == 5, n))
        elif len(variants) == 1:
            item['default_chart'] = variants[0]
        return item

    def do_GET(self):
        if not self.valid_host():
            self.send_json({'error': 'Invalid local host'}, 403)
            return
        parsed = urlparse(self.path)
        query = self.query_params()
        try:
            if parsed.path == '/api/import/phi':
                self.send_json(search_phi(query.get('q', '')[:160]))
            elif parsed.path == '/api/state':
                config = load_config(self.server.root / 'config.txt')
                charts = []
                chart_root = self.server.root / 'charts'
                summary = query.get('summary') == '1' and 'folder' not in query
                directories = ([chart_directory(self.server.root, query['folder'])] if 'folder' in query else
                               sorted(chart_root.iterdir(), key=lambda path: (modification_time(path), path.name), reverse=True))
                for directory in directories:
                    if not directory.is_dir() or directory.resolve().parent != (self.server.root / 'charts').resolve():
                        continue
                    if item := self._chart_summary(directory, config, detail=not summary):
                        charts.append(item)
                cpu_count = os.cpu_count() or 1
                self.send_json(dict(token=self.server.token, charts=charts, cpu_count=cpu_count,
                    auto_render_workers=max(1, round(cpu_count * 0.75)),
                    config={key: (config.offset_position if key=='offset' else str(getattr(config, key)) if key == 'first_note_beat' else getattr(config, key))
                            for key in ('folder', 'chart', 'source', 'offset', 'volume', 'version', 'longchart', 'first_note_beat', 'show_multi', 'show_flick', 'show_break', 'show_ex', 'show_sweep', 'render_workers')},
                    dependencies={**{name: importlib.util.find_spec(name) is not None for name in
                                  ('pydub', 'tqdm', 'PIL', 'numpy', 'portalocker')},
                                  'Node.js': shutil.which('node') is not None,
                                  '@napi-rs/canvas': (self.server.root / 'node_modules/@napi-rs/canvas').is_dir()},
                    ffmpeg=shutil.which('ffmpeg') is not None))
            elif parsed.path == '/api/archives':
                config = load_config(self.server.root / 'config.txt')
                archive_path = self.server.root / 'completed'
                root = archive_path.resolve()
                if root != self.server.root.resolve() / 'completed':
                    raise ValueError('归档文件夹路径无效')
                items = ([self._chart_summary(path, config, detail=False)
                          for path in sorted(root.iterdir(), key=lambda path: (modification_time(path), path.name), reverse=True)
                          if path.is_dir() and not path.is_symlink() and path.resolve().parent == root]
                         if root.is_dir() else [])
                self.send_json({'charts': [item for item in items if item]})
            elif parsed.path == '/api/job':
                directory, chart = selection(self.server.root, query)
                cursor = int(query['log_cursor']) if 'log_cursor' in query else None
                self.send_json(self.server.chart_job(directory, chart).snapshot(cursor))
            elif parsed.path == '/api/video-cache':
                from rhythm_parser.workbench.cache import inventory
                self.send_json(inventory(self.server.root))
            elif parsed.path == '/api/song-config':
                from rhythm_parser.config import read
                directory, chart = selection(self.server.root, query)
                if (directory / f'{chart}.aff').is_file():
                    from rhythm_parser.games.arcaea.aff import chart_base_bpm
                    chart_base_bpm(directory, chart)
                self.send_json(read(directory))
            elif parsed.path == '/api/cover':
                from rhythm_parser.render.cover import metadata
                directory, chart = selection(self.server.root, query)
                source = chart_source(query)
                self.send_json(metadata(self.server.root, directory, chart, source))
            elif parsed.path == '/cover-background':
                from rhythm_parser.render.cover import LOCAL_BACKGROUND, background_path
                name = query.get('name', '')
                directory = selection(self.server.root, query)[0] if name == LOCAL_BACKGROUND else None
                path = background_path(self.server.root, name, directory)
                self.send_bytes(path.read_bytes(), mimetypes.guess_type(path.name)[0] or 'image/png')
            elif parsed.path == '/api/topview':
                from rhythm_parser.render.topview.renderer import scene, scene_options, scene_version
                directory, chart = selection(self.server.root, query)
                opts = scene_options(directory, chart, query)
                version = scene_version(self.server.root, directory, chart, opts)
                if query.get('version') == version:
                    self.send_json({'version': version})
                else:
                    data = scene(self.server.root, directory, chart, query, resolved_options=opts)
                    data['material']['urls'] = {key: f'{url}&v={version}' for key, url in data['material']['urls'].items()}
                    self.send_json({**data, 'version': version})
            elif parsed.path == '/api/topview-skins':
                from rhythm_parser.render.topview.renderer import skins
                self.send_json(skins(self.server.root))
            elif parsed.path == '/skin-texture':
                from rhythm_parser.render.topview.materials import texture_png
                self.send_bytes(texture_png(self.server.root, query.get('name', '')), 'image/png')
            elif parsed.path == '/api/timing':
                directory, chart = selection(self.server.root, query)
                path = directory / f'timing_{chart}.txt'
                text = path.read_text(encoding='utf-8-sig') if path.exists() else ''
                parse_error = ''
                try:
                    document = read_timing(path) if text else None
                except ValueError as error:
                    document = None
                    parse_error = str(error)
                config = replace(load_config(self.server.root / 'config.txt'), folder=directory.name,
                                 chart=chart, source=chart_source(query))
                first = chart_first_note_beat(config, document)
                self.send_json(dict(text=text, first_note_beat=format_fraction(first),
                                    error=parse_error, **timing_document_fields(document)))
            elif parsed.path == '/api/composition':
                from rhythm_parser.render.composition import metadata
                directory, chart = selection(self.server.root, query)
                source = chart_source(query)
                self.send_json(metadata(self.server.root, directory, chart, source,
                                        {key: query[key] for key in ('side', 'skin', 'view_beats') if key in query}))
            elif parsed.path == '/api/completed-steps':
                directory, chart = selection(self.server.root, query)
                source = chart_source(query)
                steps, files = output_status(directory, chart, source)
                self.send_json({'steps': steps, 'files': files} if query.get('detail') == '1'
                               else [step for step, status in steps.items() if status == 'current'])
            elif parsed.path == '/api/artifacts':
                directory, chart = selection(self.server.root, query)
                names = artifact_names(chart, directory)
                items = []
                for name in names:
                    path = directory / name
                    if not path.is_file() or path.is_symlink():
                        continue
                    stat = path.stat(follow_symlinks=False)
                    items.append(dict(name=name, size=stat.st_size, modified=str(stat.st_mtime_ns),
                                      identity=f'{stat.st_dev}:{stat.st_ino}',
                                      url=f'/artifact?folder={quote(directory.name)}&chart={chart}&name={quote(name)}'))
                self.send_json(items)
            elif parsed.path == '/artifact':
                directory, chart = selection(self.server.root, query)
                name = query.get('name', '')
                if name not in artifact_names(chart, directory) and name not in (
                        'base.ogg', 'base.mp3', 'base.wav', 'base.jpg', 'base.png', 'base.jpeg', 'cover-jacket.png'):
                    raise ValueError('无效的输出文件')
                path = (directory / name).resolve()
                if path.parent != directory:
                    raise ValueError('无效路径')
                # Stream video/audio rather than loading entire output into RAM.
                size = path.stat().st_size
                start, end = 0, size - 1
                partial = False
                requested = self.headers.get('Range', '')
                if requested:
                    match = re.fullmatch(r'bytes=(\d*)-(\d*)', requested)
                    if not match or not any(match.groups()):
                        raise ValueError('无效的媒体范围')
                    left, right = match.groups()
                    if left:
                        start = int(left)
                        end = min(int(right), end) if right else end
                    else:
                        start = max(0, size - int(right))
                    if start > end or start >= size:
                        self.send_response(416)
                        self.send_header('Content-Range', f'bytes */{size}')
                        self.end_headers()
                        return
                    partial = True
                self.send_response(206 if partial else 200)
                self.send_header('Content-Type', mimetypes.guess_type(name)[0] or 'application/octet-stream')
                self.send_header('Content-Length', str(end - start + 1))
                self.send_header('Accept-Ranges', 'bytes')
                if partial:
                    self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
                self.send_header('Content-Security-Policy', "default-src 'none'; sandbox")
                self.end_headers()
                with path.open('rb') as file:
                    file.seek(start)
                    remaining = end - start + 1
                    while remaining > 0:
                        block = file.read(min(remaining, 256 * 1024))
                        if not block:
                            break
                        self.wfile.write(block)
                        remaining -= len(block)
            elif parsed.path == '/sound':
                name = parse_qs(parsed.query).get('name', [''])[0]
                if name not in {'tap.wav', 'arc.wav', 'flick.ogg', 'click.ogg', 'drag.ogg'}:
                    self.send_json({'error': 'Not found'}, 404)
                    return
                path = resource_directory(self.server.root) / 'note_sounds' / name
                if not path.is_file():
                    self.send_json({'error': 'Not found'}, 404)
                    return
                self.send_bytes(path.read_bytes(), mimetypes.guess_type(name)[0] or 'application/octet-stream')
            elif parsed.path == '/note-glyphs.json':
                path = resource_directory(self.server.root) / 'note-glyphs.json'
                self.send_bytes(path.read_bytes(), 'application/json',
                                cache_control='private, max-age=31536000, immutable')
            elif re.fullmatch(r'/frame/(?:frame_[0-9]{2}|actual_bpm)\.png', parsed.path):
                path = resource_directory(self.server.root) / 'frame' / Path(parsed.path).name
                self.send_bytes(path.read_bytes(), 'image/png', cache_control='private, max-age=3600')
            elif parsed.path.startswith('/font/'):
                name = parsed.path.removeprefix('/font/')
                mime = FONT_ASSETS.get(name)
                if not mime:
                    self.send_json({'error': 'Not found'}, 404)
                    return
                path = ROOT / 'assets' / 'fonts' / name
                if not path.is_file():
                    self.send_json({'error': 'Not found'}, 404)
                    return
                self.send_bytes(path.read_bytes(), mime)
            else:
                name = {'/': 'index.html', **{'/'+name: name for name in ('app.js','jobs.js','preview.js','ui.js','timing.js','topview.js','note-edit.js','strip.js','player.js','composition.js','cover.js','import.js','style.css')}}.get(parsed.path)
                if not name:
                    self.send_json({'error': 'Not found'}, 404)
                    return
                self.send_bytes((STATIC / name).read_bytes(), (mimetypes.guess_type(name)[0] or 'text/plain') + '; charset=utf-8')
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except (ValueError, OSError) as error:
            self.send_json({'error': str(error)}, 400)

    def _edit_notes(self, payload):
        from rhythm_parser.chart.editing import edit_note, save_note_rows
        if 'grace' in payload or (self.path == '/api/note-index' and any(key in payload for key in ('value', 'move', 'solid'))):
            raise ValueError('普通音符编辑请使用 note-save')
        directory, chart = selection(self.server.root, payload)
        job = self.server.chart_job(directory, chart)
        with job.lock:
            if job.state['status'] == 'running':
                raise ValueError('请先等待任务完成，再编辑音符')
            source = chart_source(payload, 'phi')
            config = chart_config(load_config(self.server.root / 'config.txt'),
                                  folder=directory.name, chart=chart, source=source)
            if self.path == '/api/note-save':
                return {'ok': True, **save_note_rows(config, payload)}
            if self.path == '/api/note-display':
                from rhythm_parser.workbench.note_display import save as save_display
                items = payload.get('items', [])
                if not isinstance(items, list):
                    raise ValueError('音符显示设置格式无效')
                return save_display(config, items)
            changes = dict(payload)
            saved = edit_inputs(job, config, payload) if 'preview_id' in payload else None
            options = dict(settings(payload, self.server.root), source=source) if saved is not None else None
            result = edit_note(config, changes, candidate=self.path == '/api/note-state', saved=saved) or {}
            if saved:
                try:
                    result['preview'] = edited_preview(self.server.root, directory, chart, options,
                                                       payload, job, saved, result)
                except Exception as error:
                    result['refresh_error'] = str(error)
            return {'ok': True, **result}

    def _move_archive(self, payload):
        action = payload.get('action')
        if action not in ('archive', 'restore', 'delete'):
            raise ValueError('归档操作无效')
        folder = payload.get('folder')
        target_name = payload.get('target_folder') or folder
        if any(not isinstance(name, str) or not name or name in ('.', '..')
               or '/' in name or '\\' in name or ':' in name for name in (folder, target_name)):
            raise ValueError('文件夹名称无效')
        charts_root = (self.server.root / 'charts').resolve()
        completed_root = (self.server.root / 'completed').resolve()
        if action == 'delete':
            directory = completed_root / folder
            if (completed_root != self.server.root.resolve() / 'completed'
                    or directory.resolve() != directory or not directory.is_dir() or directory.is_symlink()):
                raise ValueError('归档谱面文件夹不存在或为链接')
            with self.server._jobs_lock:
                folder_key = os.path.normcase(str(directory))
                if folder_key in self.server._moving_folders:
                    raise ValueError('谱面正在移动，请稍后再试')
                self.server._moving_folders.add(folder_key)
                try:
                    matching = [(key, job) for key, job in self.server._jobs.items() if key[0] == folder_key]
                    with ExitStack() as locks:
                        for _, job in matching:
                            locks.enter_context(job.lock)
                        if any(job.state['status'] == 'running' or job.active_uploads for _, job in matching):
                            raise ValueError('该谱面正在执行任务或导入文件，暂时无法删除')
                        try:
                            stat = directory.stat(follow_symlinks=False)
                        except FileNotFoundError:
                            raise ValueError('归档谱面已变化，请刷新列表后重新确认删除') from None
                        identity = f'{stat.st_dev}:{stat.st_ino}'
                        if (payload.get('identity') != identity
                                or payload.get('modified_ns') != str(stat.st_mtime_ns)):
                            raise ValueError('归档谱面已变化，请刷新列表后重新确认删除')
                        shutil.rmtree(directory)
                finally:
                    self.server._moving_folders.remove(folder_key)
            return {'ok': True}
        if action == 'archive' and not (self.server.root / 'completed').exists():
            (self.server.root / 'completed').mkdir()
            completed_root = (self.server.root / 'completed').resolve()
        if completed_root != self.server.root.resolve() / 'completed':
            raise ValueError('归档文件夹路径无效')
        source_root, destination_root = ((charts_root, completed_root) if action == 'archive'
                                         else (completed_root, charts_root))
        source = (source_root / folder).resolve()
        destination = (destination_root / target_name).resolve()
        if source.parent != source_root or not source.is_dir():
            raise ValueError('谱面文件夹不存在')
        if destination.parent != destination_root:
            raise ValueError('目标文件夹名称无效')
        if destination.exists():
            raise ValueError('目标位置已有同名文件夹，请改名后移动')
        folder_key = os.path.normcase(str(source))
        with self.server._jobs_lock:
            if folder_key in self.server._moving_folders:
                raise ValueError('谱面正在移动，请稍后再试')
            self.server._moving_folders.add(folder_key)
            try:
                matching = [(key, job) for key, job in self.server._jobs.items() if key[0] == folder_key]
                with ExitStack() as locks:
                    for _, job in matching:
                        locks.enter_context(job.lock)
                    if any(job.state['status'] == 'running' or job.active_uploads for _, job in matching):
                        raise ValueError('该谱面正在执行任务或导入文件，暂时无法移动')
                    if destination.exists():
                        raise ValueError('目标位置已有同名文件夹，请改名后移动')
                    shutil.move(str(source), str(destination))
            finally:
                self.server._moving_folders.remove(folder_key)
        config = load_config(self.server.root / 'config.txt')
        return {'ok': True, 'folder': destination.name,
                'summary': self._chart_summary(destination, config, detail=False)}

    def do_POST(self):
        if not self.valid_host():
            self.send_json({'error': '请从本地工作台提交操作', 'code': 'invalid-host'}, 403)
            return
        if self.headers.get('X-Workbench-Token') != self.server.token:
            # The workbench token changes when the local server restarts; let
            # an open tab fetch the new token and retry instead of making the
            # user reload the whole page.
            self.send_json({'error': '工作台已重启，正在重新连接', 'code': 'stale-token'}, 403)
            return
        try:
            length = int(self.headers.get('Content-Length', 0))
            if self.path in ('/api/import/arc', '/api/import/maimai'):
                if not 0 < length <= MAX_ARCHIVE:
                    raise ValueError('请选择不超过 2 GiB 的谱面压缩包')
                with TemporaryFile(dir=self.server.root) as stream:
                    remaining = length
                    while remaining:
                        block = self.rfile.read(min(remaining, 1024**2))
                        if not block:
                            raise ValueError('压缩包导入中断')
                        stream.write(block)
                        remaining -= len(block)
                    stream.seek(0)
                    try:
                        importer = import_maimai if self.path == '/api/import/maimai' else import_arc
                        imported = importer(self.server.root, stream)
                    except (BadZipFile, CompressionError, RuntimeError) as error:
                        raise ValueError('无法读取压缩包内容，请检查文件是否损坏、加密或使用了特殊压缩算法') from error
                self.send_json({'imported': imported})
                return
            if urlparse(self.path).path == '/api/composition-source':
                from rhythm_parser.render.media import probe
                from rhythm_parser.render.composition import install_preview
                from rhythm_parser.render.composition import remember_preview
                query = self.query_params()
                directory, chart = selection(self.server.root, query)
                source = chart_source(query)
                suffix = Path(query.get('name', '')).suffix.lower()
                if suffix not in ('.mp4', '.mov', '.webm', '.mkv') or not 0 < length <= 20 * 1024**3:
                    raise ValueError('请选择有效的视频文件（MP4、MOV、WebM、MKV）')
                path = directory / f'preview_{chart}.mp4'
                temporary = directory / f'preview_{chart}_{uuid.uuid4().hex}.upload'
                job = self.server.chart_job(directory, chart)
                with job.lock:
                    if job.state['status'] == 'running' or job.active_uploads:
                        raise ValueError('请等待当前任务完成再替换谱面预览')
                    job.active_uploads += 1
                try:
                    with temporary.open('wb') as output:
                        remaining = length
                        while remaining:
                            block = self.rfile.read(min(1024*1024, remaining))
                            if not block:
                                raise ValueError('视频导入中断')
                            output.write(block)
                            remaining -= len(block)
                    info = probe(temporary)
                    with job.lock:
                        if job.state['status'] == 'running':
                            raise ValueError('请等待当前任务完成再替换谱面预览')
                        info = install_preview(temporary, path, suffix, info)
                        anchor = remember_preview(self.server.root, directory, chart, source)
                finally:
                    try:
                        temporary.unlink(missing_ok=True)
                    finally:
                        with job.lock:
                            job.active_uploads -= 1
                self.send_json(dict(name=path.name, **info, anchor=anchor, url=f'/artifact?folder={quote(directory.name)}&chart={chart}&name={path.name}'))
                return
            limit = 24_000_000 if self.path in ('/api/cover-background', '/api/cover-image') else 2_000_000
            if not 0 < length <= limit:
                raise ValueError('请求大小无效')
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, dict):
                raise ValueError('请求必须为 JSON 对象')
            if self.path == '/api/import/phi':
                self.send_json({'imported': import_phi(self.server.root, str(payload.get('id', '')), payload.get('difficulties'))})
                return
            if self.path == '/api/run':
                directory, chart = selection(self.server.root, payload)
                with self.server._jobs_lock:
                    if not directory.is_dir() or directory.resolve().parent != (self.server.root / 'charts').resolve():
                        raise ValueError('谱面已归档或移动，请刷新谱面库')
                    if os.path.normcase(str(directory.resolve())) in self.server._moving_folders:
                        raise ValueError('谱面正在归档或恢复，请稍后再试')
                    job = self.server.chart_job(directory, chart)
                    with job.lock:
                        if job.active_uploads:
                            raise ValueError('请等待视频导入或转换完成后再启动任务')
                        job.start(payload)
            elif self.path == '/api/render-workers':
                from rhythm_parser.config import write
                value = payload.get('value')
                if type(value) is not int or not 0 <= value <= (os.cpu_count() or 1):
                    raise ValueError('渲染并行数必须为 0 到 CPU 核数的整数')
                write(self.server.root, {'render_workers': value})
            elif self.path == '/api/ring-setting':
                from rhythm_parser.config import write
                key, value = payload.get('key'), payload.get('value')
                if key not in ('show_multi', 'show_flick', 'show_break', 'show_ex', 'show_sweep') or value not in (0, 1):
                    raise ValueError('无效的外圈显示设置')
                write(self.server.root, {key: int(value)})
            elif self.path == '/api/artifacts/open-folder':
                directory, _ = selection(self.server.root, payload)
                os.startfile(str(directory))
            elif self.path == '/api/artifacts/delete':
                directory, chart = selection(self.server.root, payload)
                name = payload.get('name')
                if name not in artifact_names(chart, directory):
                    raise ValueError('请选择列表中的输出文件')
                with self.server._jobs_lock, ExitStack() as locks:
                    for (folder, _), job in self.server._jobs.items():
                        if folder == os.path.normcase(str(directory)):
                            locks.enter_context(job.lock)
                            if job.state['status'] == 'running' or job.active_uploads:
                                raise ValueError('请等待当前谱面任务或导入完成后再删除')
                    path = directory / name
                    try:
                        stat = path.stat(follow_symlinks=False)
                    except FileNotFoundError:
                        raise ValueError('输出文件已变化，请刷新列表后重新确认删除') from None
                    if (path.is_symlink() or not path.is_file()
                            or payload.get('identity') != f'{stat.st_dev}:{stat.st_ino}'
                            or payload.get('modified') != str(stat.st_mtime_ns)
                            or payload.get('size') != stat.st_size):
                        raise ValueError('输出文件已变化，请刷新列表后重新确认删除')
                    path.unlink()
            elif self.path == '/api/archive':
                self.send_json(self._move_archive(payload))
                return
            elif self.path == '/api/composition-normalize':
                from rhythm_parser.render.composition import source_path
                from rhythm_parser.render.composition import install_preview
                from rhythm_parser.render.composition import remember_preview
                directory, chart = selection(self.server.root, payload)
                source = chart_source(payload)
                job = self.server.chart_job(directory, chart)
                with job.lock:
                    if job.state['status'] == 'running' or job.active_uploads:
                        raise ValueError('请等待当前任务或视频导入完成再转换预览')
                    job.active_uploads += 1
                try:
                    path = source_path(directory, chart)
                    info = install_preview(path, path, '.mp4')
                    anchor = remember_preview(self.server.root, directory, chart, source)
                finally:
                    with job.lock:
                        job.active_uploads -= 1
                self.send_json(dict(name=path.name, **info, anchor=anchor, url=f'/artifact?folder={quote(directory.name)}&chart={chart}&name={path.name}'))
                return
            elif self.path == '/api/video-cache/delete':
                from rhythm_parser.workbench.cache import category, delete, video_chart
                files = payload.get('files')
                if not isinstance(files, list) or not 0 < len(files) <= 10000:
                    raise ValueError('请选择要删除的视频文件')
                targets = set()
                for item in files:
                    if not isinstance(item, dict) or not isinstance(item.get('name'), str) or not category(item['name']):
                        raise ValueError('文件选择无效，请刷新缓存列表')
                    chart = video_chart(item['name'])
                    directory, _ = selection(self.server.root, {**item, 'chart': chart})
                    targets.add((directory, chart))
                with ExitStack() as locks:
                    for directory, chart in sorted(targets):
                        job = self.server.chart_job(directory, chart)
                        locks.enter_context(job.lock)
                        if job.state['status'] == 'running' or job.active_uploads:
                            raise ValueError(f'{directory.name} · {chart} 正在使用，暂时不能清理')
                    result = delete(self.server.root, files)
                self.send_json(result)
                return
            elif self.path == '/api/song-config':
                from rhythm_parser.config import write
                directory, chart = selection(self.server.root, payload)
                changes = {}
                if 'song_title' in payload:
                    changes['song_title'] = clean_song_title(payload['song_title']) or None
                if 'side' in payload:
                    side = payload['side']
                    if side not in ('light', 'dark', 'colorless'):
                        raise ValueError('请选择光侧、暗侧或消色侧')
                    changes['side'] = side
                if 'arc_fragment' in payload:
                    from rhythm_parser.games.arcaea.aff import fragment_mode
                    mode = fragment_mode(payload['arc_fragment'])
                    changes[f'arc_fragment_{chart}'] = None if mode == 'default' else mode
                if 'phi_fallback' in payload:
                    mode = str(payload['phi_fallback'])
                    if mode not in ('128', '96'):
                        raise ValueError('Phigros fallback must be 128 or 96')
                    changes[f'phi_fallback_{chart}'] = None if mode == '128' else mode
                if 'base_bpm' in payload:
                    from rhythm_parser.games.arcaea.aff import validate_base_bpm
                    changes['base_bpm'] = format(validate_base_bpm(payload['base_bpm']), '.15g')
                job = self.server.chart_job(directory, chart)
                with job.lock:
                    if job.state['status'] == 'running':
                        raise ValueError('请等待当前任务完成再修改曲目设置')
                    write(directory, changes)
                if 'song_title' in changes:
                    changes['resolved_title'] = song_title(directory)
                self.send_json(changes)
                return
            elif self.path == '/api/cover-settings':
                from rhythm_parser.render.cover import options
                from rhythm_parser.render.cover import save_settings
                directory, chart = selection(self.server.root, payload)
                values = options(payload)
                job = self.server.chart_job(directory, chart)
                with job.lock:
                    if job.state['status'] == 'running':
                        raise ValueError('请等待当前任务完成再修改封面设置')
                    save_settings(directory, values)
                self.send_json({'ok': True})
                return
            elif self.path == '/api/cover-background':
                from rhythm_parser.render.cover import import_background
                self.send_json(import_background(self.server.root, str(payload.get('name', '')), payload.get('data', '')))
                return
            elif self.path == '/api/cover-image':
                from rhythm_parser.render.cover import artifact_url, import_jacket, import_local_background
                directory, chart = selection(self.server.root, payload)
                kind = payload.get('kind')
                if kind not in ('jacket', 'background'):
                    raise ValueError('请选择导入为曲绘或背景')
                raw = base64.b64decode(payload.get('data', ''), validate=True)
                if not 0 < len(raw) <= 16 * 1024**2:
                    raise ValueError('请选择不超过 16 MiB 的图片')
                cover = self.server.chart_job(directory, 0)
                with cover.lock:
                    if kind == 'jacket':
                        name = import_jacket(directory, raw)
                        self.send_json({'name': name, 'url': artifact_url(directory, chart, name)})
                    else:
                        self.send_json(import_local_background(self.server.root, directory, raw))
                return
            elif self.path in ('/api/cover-preview', '/api/cover-render'):
                from rhythm_parser.render.cover import render
                directory, chart = selection(self.server.root, payload)
                job = self.server.chart_job(directory, chart)
                cover = self.server.chart_job(directory, 0)
                with job.lock, cover.lock:
                    if job.state['status'] == 'running':
                        raise ValueError('请等待当前任务完成再生成封面')
                    result = render(self.server.root, directory, chart, payload, save=self.path == '/api/cover-render')
                self.send_json(result)
                return
            elif self.path == '/api/composition-axis':
                from rhythm_parser.render.composition import save_alignment
                directory, chart = selection(self.server.root, payload)
                source = chart_source(payload)
                job = self.server.chart_job(directory, chart)
                with job.lock:
                    if job.state['status'] == 'running':
                        raise ValueError('请等待当前任务完成再保存对轴')
                    result = save_alignment(self.server.root, directory, chart, source, payload)
                self.send_json(result)
                return
            elif self.path == '/api/validate':
                document = parse_timing_text(payload['text'])
                config = replace(load_config(self.server.root / 'config.txt'), source=chart_source(payload))
                first = chart_first_note_beat(config, document)
                self.send_json({**timing_document_fields(document), 'first_note_beat': format_fraction(first)})
                return
            elif self.path == '/api/measure-start':
                from rhythm_parser.chart.timing import change_measure_start
                from rhythm_parser.chart.timing import convert_measure_start
                field = payload.get('field','measure_start')
                result = (convert_measure_start(payload['text'],payload['target'],field=field) if payload.get('target')
                          else change_measure_start(payload['text'], payload.get('value'),field=field))
                document = parse_timing_text(result['text'])
                result.update(timing_document_fields(document))
                self.send_json(result)
                return
            elif self.path == '/api/timing-position':
                from rhythm_parser.chart.timing import change_position
                from rhythm_parser.chart.timing import delete_position
                index = int(payload['index'])
                result = (delete_position(payload['text'],index) if payload.get('target') == 'delete'
                          else change_position(payload['text'],index,payload['target']))
                result['events'] = event_data(parse_timing_text(result['text']))
                self.send_json(result)
                return
            elif self.path == '/api/preview':
                document = parse_timing_text(payload['text'])
                self.send_json(measure_line_preview(document.display_events()[0]))
                return
            elif self.path == '/api/live-preview':
                directory, chart = selection(self.server.root, payload)
                options = settings(payload, self.server.root)
                options['source'] = chart_source(payload)
                job = self.server.chart_job(directory, chart)
                result = live_preview(self.server.root, directory, chart, options, payload, job)
                self.send_json(result)
                return
            elif self.path == '/api/cancel':
                directory, chart = selection(self.server.root, payload)
                self.server.chart_job(directory, chart).cancel()
            elif self.path == '/api/overwrite':
                directory, chart = selection(self.server.root, payload)
                job = self.server.chart_job(directory, chart)
                self.send_json({'accepted': job.answer_overwrite(payload.get('id'), payload.get('choice'))})
                return
            elif self.path == '/api/timing':
                directory, chart = selection(self.server.root, payload)
                job = self.server.chart_job(directory, chart)
                with job.lock:
                    self.send_json(save_timing(self.server.root, directory, chart, payload, job))
                return
            elif self.path in ('/api/note-index', '/api/note-state', '/api/note-save', '/api/note-display'):
                result = self._edit_notes(payload)
                self.send_json(result)
                return
            else:
                raise ValueError('未知操作')
            self.send_json({'ok': True})
        except (ValueError, TypeError, KeyError, OSError, ZeroDivisionError, SyntaxError, subprocess.TimeoutExpired) as error:
            self.send_json({'error': str(error)}, 400)
