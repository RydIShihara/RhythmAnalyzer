from rhythm_parser.workbench.jobs import Jobs, settings, selection
from rhythm_parser.files import resource_directory, atomic_write, chart_directory, file_transaction
import importlib.util
import base64
from contextlib import ExitStack
import json
import mimetypes
import os
import re
from pathlib import Path
import secrets
import shutil
import subprocess
from tempfile import TemporaryFile
from threading import Lock
import uuid
from zipfile import BadZipFile
from zlib import error as CompressionError
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse
from rhythm_parser.config import load_config, save_config, chart_config, clean_song_title, song_title
from rhythm_parser.chart.timing import (
    parse_timing_text, read_timing, chart_first_note_beat, format_fraction, normalize_timing_text,
    measure_line_preview
)
from rhythm_parser.workbench.preview import build_preview
from rhythm_parser.workbench.chart_import import MAX_ARCHIVE, import_arc, import_phi, search_phi

ROOT = Path(__file__).resolve().parents[2]
from rhythm_parser.workbench.artifacts import modification_time, output_status, completed_steps


STATIC = ROOT / 'web'


def preview_value_signature(directory, chart, source, text):
    from rhythm_parser.chart.rhythm import revision
    from rhythm_parser.config import read
    song = read(directory)
    paths = [f'{chart}p.phi'] if source == 'phi' else [f'{chart}p.aff', f'{chart}.aff']
    if text is None:
        paths.append(f'timing_{chart}.txt')
    stamps = []
    for name in paths:
        try:
            stat = (directory / name).stat()
            stamps.append((stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size, stat.st_ino))
        except FileNotFoundError:
            stamps.append(None)
    timing_path = directory / f'timing_{chart}.txt'
    timing_stamp = timing_path.stat().st_mtime_ns if timing_path.is_file() else None
    return (revision(directory / f'rhythm_{chart}.txt'), tuple(stamps),
            song.get(f'source_references_{chart}'), song.get(f'phi_fallback_{chart}', '128'),
            normalize_timing_text(text), timing_stamp)


def phi_timing_rhythm_plan(config, old_document, document):
    from rhythm_parser.workbench.preview import phi_timing_rhythm_plan as plan
    return plan(config, old_document, document)


def event_data(document):
    return [dict(timestamp=e.position or str(e.timestamp_ms), resolved_ms=float(e.timestamp_ms), bpm=e.bpm, length=str(e.measure_beats),
                 denominator=str(e.note_value), speed=str(e.speed),
                 rules={key: [str(v) for v in values] for key, values in e.line_rules.items()})
            for e in (document.raw_events or document.events)]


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
        (self.root / 'charts').mkdir(parents=True, exist_ok=True)
        self._jobs = {}
        self._jobs_lock = Lock()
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

    def send_bytes(self, content, mime, status=200):
        self.send_response(status)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(content)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()
        self.wfile.write(content)

    def send_json(self, data, status=200):
        self.send_bytes(json.dumps(data, ensure_ascii=False).encode('utf-8'), 'application/json; charset=utf-8', status)

    def valid_host(self):
        return self.headers.get('Host') in (f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}')

    def do_GET(self):
        if not self.valid_host():
            self.send_json({'error': 'Invalid local host'}, 403)
            return
        parsed = urlparse(self.path)
        query = {key: values[0] for key, values in parse_qs(parsed.query).items()}
        try:
            if parsed.path == '/api/import/phi':
                self.send_json(search_phi(query.get('q', '')[:160]))
            elif parsed.path == '/api/state':
                config = load_config(self.server.root / 'config.txt')
                charts = []
                chart_root = self.server.root / 'charts'
                directories = ([chart_directory(self.server.root, query['folder'])] if 'folder' in query else
                               sorted(chart_root.iterdir(), key=lambda path: (modification_time(path), path.name), reverse=True))
                for directory in directories:
                    if not directory.is_dir() or directory.resolve().parent != (self.server.root / 'charts').resolve():
                        continue
                    variants = []
                    for chart in (2, 3, 4):
                        if any((directory / f'{chart}{suffix}').exists() for suffix in ('.aff', '.json')) or (directory / f'timing_{chart}.txt').exists():
                            variants.append(chart)
                    variants = variants or [2, 3, 4]
                    sources = {str(n): ('phi' if (directory / f'{n}.json').exists() else 'arcaea') for n in variants}
                    completed = {str(n): completed_steps(directory, n, sources[str(n)], config=config) for n in variants}
                    charts.append({'folder': directory.name, 'charts': variants, 'modified': modification_time(directory),
                                   'sources': sources, 'completed_steps': completed,
                                   'default_chart': max(variants, key=lambda n: (len(completed[str(n)]), n))})
                self.send_json(dict(token=self.server.token, charts=charts,
                    config={key: (config.offset_position if key=='offset' else str(getattr(config, key)) if key == 'first_note_beat' else getattr(config, key))
                            for key in ('folder', 'chart', 'source', 'offset', 'volume', 'version', 'longchart', 'a192', 'first_note_beat')},
                    dependencies={name: importlib.util.find_spec(name) is not None for name in ('svgwrite', 'pydub', 'tqdm', 'PIL', 'cairosvg', 'numpy')},
                    ffmpeg=shutil.which('ffmpeg') is not None))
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
                source = query.get('source', 'arcaea')
                if source not in ('arcaea', 'phi'):
                    raise ValueError('未知谱面类型')
                self.send_json(metadata(self.server.root, directory, chart, source))
            elif parsed.path == '/cover-background':
                from rhythm_parser.render.cover import LOCAL_BACKGROUND, background_path
                name = query.get('name', '')
                directory = selection(self.server.root, query)[0] if name == LOCAL_BACKGROUND else None
                path = background_path(self.server.root, name, directory)
                self.send_bytes(path.read_bytes(), mimetypes.guess_type(path.name)[0] or 'image/png')
            elif parsed.path == '/api/topview':
                from rhythm_parser.render.topview.renderer import scene, scene_options, scene_version, skins
                directory, chart = selection(self.server.root, query)
                opts = scene_options(self.server.root, directory, chart, query)
                version = scene_version(self.server.root, directory, chart, opts)
                if query.get('version') == version:
                    self.send_json({'version': version})
                else:
                    data = scene(self.server.root, directory, chart, query, resolved_options=opts)
                    data['material']['urls'] = {key: f'{url}&v={version}' for key, url in data['material']['urls'].items()}
                    self.send_json({**data, 'version': version, 'skins': skins(self.server.root)})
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
                config = load_config(self.server.root / 'config.txt')
                first = chart_first_note_beat(config, document)
                self.send_json(dict(text=text, events=event_data(document) if document else [],
                                    first_note_beat=format_fraction(first), measure_start=document.measure_start_position if document else None, note_start=document.note_start_position if document else None, offset=document.offset_position if document else '0', error=parse_error))
            elif parsed.path == '/api/phi-dashed':
                from rhythm_parser.chart.editing import hydrate
                directory, chart = selection(self.server.root, query)
                kind = query.get('source', 'phi')
                if kind not in ('phi', 'arcaea'):
                    raise ValueError('未知谱面类型')
                config = chart_config(load_config(self.server.root/'config.txt'), folder=directory.name, chart=chart, source=kind)
                if not config.rhythm_path.exists() or not config.timing_path.exists():
                    self.send_json({'candidates': [], 'selected': []})
                    return
                entries, available = hydrate(config, read_timing(config.timing_path))
                self.send_json({'candidates': available, 'selected': [entry['source_id'] for entry in entries
                                if entry.get('source_id') and entry.get('visible', True)]})
            elif parsed.path == '/api/composition':
                from rhythm_parser.render.composition import metadata
                directory, chart = selection(self.server.root, query)
                source = query.get('source', 'arcaea')
                if source not in ('arcaea', 'phi'):
                    raise ValueError('未知谱面类型')
                self.send_json(metadata(self.server.root, directory, chart, source,
                                        {key: query[key] for key in ('side', 'skin', 'view_beats') if key in query}))
            elif parsed.path == '/api/completed-steps':
                directory, chart = selection(self.server.root, query)
                source = query.get('source', 'arcaea')
                if source not in ('arcaea', 'phi'):
                    raise ValueError('未知谱面类型')
                steps, files = output_status(directory, chart, source)
                self.send_json({'steps': steps, 'files': files} if query.get('detail') == '1'
                               else [step for step, status in steps.items() if status == 'current'])
            elif parsed.path == '/api/artifacts':
                directory, chart = selection(self.server.root, query)
                names = [f'rhythm_{chart}.svg', f'default_{chart}.svg', f'note_{chart}.wav',
                         f'output_{chart}.mp4', f'topview_{chart}.mp4', f'final_{chart}.mp4', f'preview_{chart}.mp4', f'rhythm_{chart}.txt',
                         f'{chart}p.phi', 'cover_4_3.png', 'cover_16_9.png']
                self.send_json([dict(name=name, size=(directory / name).stat().st_size,
                    url=f'/artifact?folder={quote(directory.name)}&chart={chart}&name={quote(name)}')
                    for name in names if (directory / name).is_file()])
            elif parsed.path == '/artifact':
                directory, chart = selection(self.server.root, query)
                name = query.get('name', '')
                if name not in (f'rhythm_{chart}.svg', f'default_{chart}.svg', f'note_{chart}.wav', f'output_{chart}.mp4', f'topview_{chart}.mp4', f'final_{chart}.mp4', f'preview_{chart}.mp4', f'rhythm_{chart}.txt', 'base.ogg', 'base.mp3', 'base.wav',
                                f'{chart}p.phi', 'base.jpg', 'base.png', 'base.jpeg', 'cover-jacket.png', 'cover_4_3.png', 'cover_16_9.png'):
                    raise ValueError('无效的输出文件')
                path = (directory / name).resolve()
                if path.parent != directory:
                    raise ValueError('无效路径')
                if query.get('tiles') == '1' and name.endswith('.svg'):
                    from rhythm_parser.render.svg import svg_tiles
                    import xml.etree.ElementTree as ET
                    svg_text = path.read_text(encoding='utf-8')
                    root = ET.fromstring(svg_text)
                    width = float(root.get('width', '0').removesuffix('px'))
                    self.send_json({'svg': svg_text} if width <= 8192 else {'tiles': svg_tiles(root)})
                    return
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
            else:
                name = {'/': 'index.html', **{'/'+name: name for name in ('app.js','jobs.js','preview.js','ui.js','timing.js','topview.js','player.js','composition.js','cover.js','import.js','style.css')}}.get(parsed.path)
                if not name:
                    self.send_json({'error': 'Not found'}, 404)
                    return
                self.send_bytes((STATIC / name).read_bytes(), (mimetypes.guess_type(name)[0] or 'text/plain') + '; charset=utf-8')
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except (ValueError, OSError) as error:
            self.send_json({'error': str(error)}, 400)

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
            if self.path == '/api/import/arc':
                if not 0 < length <= MAX_ARCHIVE:
                    raise ValueError('请选择不超过 2 GiB 的 Arcaea 压缩包')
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
                        imported = import_arc(self.server.root, stream)
                    except (BadZipFile, CompressionError, RuntimeError) as error:
                        raise ValueError('无法读取压缩包内容，请检查文件是否损坏、加密或使用了特殊压缩算法') from error
                self.send_json({'imported': imported})
                return
            if urlparse(self.path).path == '/api/composition-source':
                from rhythm_parser.render.media import probe
                from rhythm_parser.render.composition import install_preview
                from rhythm_parser.render.composition import remember_preview
                query = {key: values[0] for key, values in parse_qs(urlparse(self.path).query).items()}
                directory, chart = selection(self.server.root, query)
                source = query.get('source', 'arcaea')
                if source not in ('arcaea', 'phi'):
                    raise ValueError('未知谱面类型')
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
                        anchor = remember_preview(self.server.root, directory, chart, source, info)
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
                job = self.server.chart_job(directory, chart)
                with job.lock:
                    if job.active_uploads:
                        raise ValueError('请等待视频导入或转换完成后再启动任务')
                    job.start(payload)
            elif self.path == '/api/composition-normalize':
                from rhythm_parser.render.composition import source_path
                from rhythm_parser.render.composition import install_preview
                from rhythm_parser.render.composition import remember_preview
                directory, chart = selection(self.server.root, payload)
                source = payload.get('source', 'arcaea')
                if source not in ('arcaea', 'phi'):
                    raise ValueError('未知谱面类型')
                job = self.server.chart_job(directory, chart)
                with job.lock:
                    if job.state['status'] == 'running' or job.active_uploads:
                        raise ValueError('请等待当前任务或视频导入完成再转换预览')
                    job.active_uploads += 1
                try:
                    path = source_path(directory, chart)
                    info = install_preview(path, path, '.mp4')
                    anchor = remember_preview(self.server.root, directory, chart, source, info)
                finally:
                    with job.lock:
                        job.active_uploads -= 1
                self.send_json(dict(name=path.name, **info, anchor=anchor, url=f'/artifact?folder={quote(directory.name)}&chart={chart}&name={path.name}'))
                return
            elif self.path == '/api/video-cache/delete':
                from rhythm_parser.workbench.cache import category, delete
                files = payload.get('files')
                if not isinstance(files, list) or not 0 < len(files) <= 10000:
                    raise ValueError('请选择要删除的视频文件')
                targets = set()
                for item in files:
                    if not isinstance(item, dict) or not isinstance(item.get('name'), str) or not category(item['name']):
                        raise ValueError('文件选择无效，请刷新缓存列表')
                    chart = int(re.search(r'_[234]', item['name'])[0][1])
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
                source = payload.get('source', 'arcaea')
                if source not in ('arcaea', 'phi'):
                    raise ValueError('未知谱面类型')
                job = self.server.chart_job(directory, chart)
                with job.lock:
                    if job.state['status'] == 'running':
                        raise ValueError('请等待当前任务完成再保存对轴')
                    result = save_alignment(self.server.root, directory, chart, source, payload)
                self.send_json(result)
                return
            elif self.path == '/api/validate':
                document = parse_timing_text(payload['text'])
                first = chart_first_note_beat(load_config(self.server.root / 'config.txt'), document)
                self.send_json({'events': event_data(document), 'measure_start': document.measure_start_position, 'note_start': document.note_start_position, 'offset': document.offset_position, 'first_note_beat': format_fraction(first)})
                return
            elif self.path == '/api/measure-start':
                from rhythm_parser.chart.timing import change_measure_start
                from rhythm_parser.chart.timing import convert_measure_start
                field = payload.get('field','measure_start')
                result = (convert_measure_start(payload['text'],payload['target'],field=field) if payload.get('target')
                          else change_measure_start(payload['text'], payload.get('value'),field=field))
                document = parse_timing_text(result['text'])
                result['events'] = event_data(document)
                result['measure_start'] = document.measure_start_position
                result['note_start'] = document.note_start_position
                result['offset'] = document.offset_position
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
                source = payload.get('source', 'arcaea')
                if source not in ('arcaea', 'phi'):
                    raise ValueError('未知谱面类型')
                options['source'] = source
                job = self.server.chart_job(directory, chart)
                values_only = bool(payload.get('values_only'))
                text = payload.get('text')
                with job.lock:
                    if job.state['status'] == 'running':
                        raise ValueError('当前谱面正在处理，完成后可继续预览')
                    if values_only:
                        signature = preview_value_signature(directory, chart, source, text)
                    result = build_preview(self.server.root, directory, chart, options, text,
                                           interactive_notes=bool(payload.get('interactive_notes')),
                                           defer_values=bool(payload.get('defer_values')),
                                           values_only=values_only, snapshot_only=values_only,
                                           reuse_background=bool(payload.get('reuse_background')))
                if values_only:
                    result = result.calculate()
                    with job.lock:
                        if (job.state['status'] == 'running'
                                or signature != preview_value_signature(directory, chart, source, text)):
                            result = {'revision': None}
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
            elif self.path == '/api/config':
                directory, chart = selection(self.server.root, payload)
                changes = {'folder': directory.name, 'chart': chart}
                if 'source' in payload:
                    if payload['source'] not in ('arcaea', 'phi'):
                        raise ValueError('未知谱面类型')
                    changes['source'] = payload['source']
                if 'volume' in payload:
                    changes.update({key: value for key, value in settings(payload, self.server.root).items()
                                    if key not in ('first_note_beat','offset')})
                save_config(self.server.root / 'config.txt', changes)
            elif self.path == '/api/timing':
                directory, chart = selection(self.server.root, payload)
                job = self.server.chart_job(directory, chart)
                with job.lock:
                    if job.state['status'] == 'running':
                        raise ValueError('请先等待任务完成，再保存 timing')
                    path = directory / f'timing_{chart}.txt'
                    try:
                        old_document = read_timing(path) if path.is_file() else None
                    except ValueError:
                        old_document = None
                    text = normalize_timing_text(payload['text'])
                    document = parse_timing_text(text, path)
                    from rhythm_parser.chart.timing import canonical_note_start
                    text = canonical_note_start(document)
                    document = parse_timing_text(text, path)
                    source = payload.get('source', 'arcaea')
                    rhythm_path = directory / f'rhythm_{chart}.txt'
                    updates = 0
                    preserved = 0
                    unknown = 0
                    timing_notice = ''
                    from dataclasses import replace
                    config = replace(load_config(self.server.root / 'config.txt'),
                                     folder=directory.name, chart=chart, source=source,
                                     offset=document.offset, offset_position=document.offset_position)
                    entries = None
                    mapping_record_only = False
                    if source == 'phi' and old_document is None and rhythm_path.is_file():
                        timing_notice = 'Timing 已保存，旧 Timing 无法可靠解析，节奏未自动改写。可手动重新分析。'
                    if (source == 'phi' and old_document is not None and rhythm_path.is_file()
                            and config.phi_path.is_file()):
                        try:
                            entries, updates, preserved, unchanged, unknown = phi_timing_rhythm_plan(
                                config, old_document, document)
                            if not updates and entries is not None:
                                if unknown:
                                    timing_notice = (f'Timing 已保存，保留 {preserved} 个手动间隔，'
                                                     f'{unknown} 个来源无法确认。可手动重新分析。')
                                elif preserved:
                                    timing_notice = (f'Timing 已保存，保留 {preserved} 个手动间隔，'
                                                     '其余来源已确认并记录新 Timing 映射。')
                                else:
                                    timing_notice = 'Timing 已保存，自动时值在新 Timing 下保持不变。'
                                mapping_record_only = not unknown
                            elif preserved or unknown:
                                timing_notice = (f'Timing 已保存，自动更新 {updates} 个间隔，'
                                                 f'保留 {preserved} 个手动间隔，{unknown} 个来源无法确认。')
                        except (ValueError, TypeError, KeyError, OSError):
                            entries, updates, preserved = None, 0, 0
                            timing_notice = 'Timing 已保存，但现有节奏来源无法可靠匹配，未自动改写。可手动重新分析。'
                    value = chart_first_note_beat(load_config(self.server.root / 'config.txt'), document)
                    paths = [path]
                    if entries is not None and (updates or mapping_record_only):
                        paths.extend((rhythm_path, directory / 'config.txt'))
                    with file_transaction(paths):
                        atomic_write(path, text)
                        if entries is not None and updates:
                            from rhythm_parser.chart.rhythm import save_entries
                            save_entries(rhythm_path, entries)
                        if entries is not None and (updates or mapping_record_only):
                            from rhythm_parser.chart.editing import remember_sources
                            remember_sources(config, entries, record_timing=not unknown)
                    self.send_json({'ok': True, 'text': text, 'first_note_beat': format_fraction(value),
                                    'rhythm_updates': updates, 'rhythm_preserved': preserved,
                                    'timing_notice': timing_notice})
                    return
            elif self.path in ('/api/note-index', '/api/note-state', '/api/note-value', '/api/note-solidify'):
                from rhythm_parser.chart.editing import edit_note
                directory, chart = selection(self.server.root, payload)
                job = self.server.chart_job(directory, chart)
                with job.lock:
                    if job.state['status'] == 'running':
                        raise ValueError('请先等待任务完成，再编辑音符')
                    source = payload.get('source', 'phi')
                    if source not in ('phi', 'arcaea'):
                        raise ValueError('未知谱面类型')
                    config = chart_config(load_config(self.server.root / 'config.txt'),
                                     folder=directory.name, chart=chart, source=source)
                    changes = dict(payload)
                    if self.path == '/api/note-solidify':
                        changes.update(selected=True, solid=True)
                    result = edit_note(config, changes, candidate=self.path != '/api/note-index')
                    self.send_json({'ok': True, **(result or {})})
                    return
            else:
                raise ValueError('未知操作')
            self.send_json({'ok': True})
        except (ValueError, TypeError, KeyError, OSError, ZeroDivisionError, SyntaxError, subprocess.TimeoutExpired) as error:
            self.send_json({'error': str(error)}, 400)
