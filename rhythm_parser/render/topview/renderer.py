from rhythm_parser.render.topview.geometry import (
    arc_x, arc_y, fill_arc_gaps, compile_scroll,
    event_points, beatline_times, group_attributes, parse_control, compile_controls,
    compile_highlights, IGNORED, compile_mesh
)
from collections import defaultdict
from functools import lru_cache
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
from rhythm_parser.render.topview.materials import TRACKS
from rhythm_parser.render.media import FPS, topview_size

SIDES = ('light', 'dark', 'colorless')


BUILTIN_SKINS = tuple(f'arcaea:{name}' for name in TRACKS)


def skins(root):
    from rhythm_parser.render.topview.materials import catalogue
    return catalogue(root)


def options(payload):
    side = payload.get('side', 'dark')
    skin = payload.get('skin', 'arcaea:auto') or 'arcaea:auto'
    if side not in SIDES:
        raise ValueError('side 必须为光侧、暗侧或消色侧')
    if skin not in BUILTIN_SKINS:
        raise ValueError("Unknown track skin")
    bpm = float(payload.get('base_bpm') or 0)
    view_beats = float(payload.get('view_beats') or 4)
    if not math.isfinite(bpm) or bpm < 0:
        raise ValueError('Base BPM 必须为正数')
    if not math.isfinite(view_beats) or not 0 < view_beats <= 128:
        raise ValueError('视野拍数必须大于 0 且不超过 128')
    return dict(side=side, skin=skin, base_bpm=bpm, view_beats=view_beats, fps=FPS)


def read_aff(path, base_bpm=0):
    path = Path(path).resolve()
    stat = path.stat()
    stamp = (stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size, stat.st_ino)
    return _prepared_aff(str(path), stamp, float(base_bpm))


@lru_cache(maxsize=12)
def _parse_aff(path, stamp):
    """Tokenize complete statements, including minified AFF and nested groups."""
    text = Path(path).read_text(encoding='utf-8-sig')
    header, separator, body = text.partition('-\n')
    if not separator:
        header, separator, body = text.partition('-\r\n')
    if not separator:
        raise ValueError('AFF 缺少头部结束标记 -')
    match = re.search(r'AudioOffset\s*:\s*([-+]?\d+)', header)
    offset = int(match[1]) if match else 0
    body = re.sub(r'//[^\n]*', '', body)
    tokens = re.finditer(r'timinggroup\(([^)]*)\)\s*\{|[{}]|([A-Za-z]\w*)?\(([^()]*)\)', body)
    groups = []
    group_info = [group_attributes(0, '')]
    group_timings = [[]]
    events, timings, controls, warnings = [], [], [], set()
    global_line_timings = []
    current_arc = None
    for token in tokens:
        if token[1] is not None:
            group_id = len(group_info)
            group_info.append(group_attributes(group_id, token[1]))
            group_timings.append([])
            groups.append(group_id)
            continue
        if token[0] == '}':
            if groups:
                groups.pop()
            current_arc = None
            continue
        if token[0] == '{':
            groups.append(groups[-1] if groups else 0)
            continue
        group_id = groups[-1] if groups else 0
        kind, raw = token[2] or 'tap', token[3]
        if kind == 'scenecontrol':
            fields = [value.strip() for value in raw.split(',')]
            control = parse_control(fields, offset, group_id)
            if control:
                controls.append(control)
            elif len(fields) < 2 or fields[1].lower() not in IGNORED:
                warnings.add(f"未应用 scenecontrol：{fields[1] if len(fields) > 1 else 'unknown'}")
            continue
        if kind not in ('tap', 'hold', 'arc', 'arctap', 'timing'):
            continue
        fields = [value.strip() for value in raw.split(',')]
        if kind == 'timing':
            if len(fields) < 3:
                raise ValueError('timing 需要时间、BPM 和拍数三个参数')
            time, bpm = float(fields[0]), float(fields[1])
            if not math.isfinite(time) or not math.isfinite(bpm):
                raise ValueError('timing 时间与 BPM 必须为有限数字')
            group_timings[group_id].append((time + offset, bpm))
            if group_id == 0:
                timings.append((time, bpm))
                beats = float(fields[2])
                if not math.isfinite(beats):
                    raise ValueError('timing 的 BeatsPerLine 必须为有限数字')
                global_line_timings.append((time + offset, bpm, beats))
            continue
        try:
            time = float(fields[0]) + offset
            if kind == 'arctap':
                if current_arc is None:
                    raise ValueError('arctap 没有所属 Arc')
                scale = 1
                events.append(dict(kind='arctap', time=time, end=time, x=arc_x(current_arc, time), scale=scale,
                                   y=arc_y(current_arc, time), group=current_arc['group']))
                continue
            current_arc = None
            if kind in ('tap', 'hold'):
                lane = float(fields[1] if kind == 'tap' else fields[2])
                if not 0 <= lane <= 5:
                    raise ValueError('轨道编号必须在 0 到 5 之间')
                end = time if kind == 'tap' else float(fields[1]) + offset
                event = dict(kind=kind, time=time, end=end, x=(lane - .5) / 4)
            else:
                shape = fields[4]
                if shape not in ('s', 'b', 'si', 'so', 'sisi', 'siso', 'sosi', 'soso'):
                    raise ValueError(f'不支持的 Arc 曲线 {shape}')
                end = float(fields[1]) + offset
                event = dict(kind='trace' if fields[9].lower() == 'true' else 'arc', time=time, end=end,
                             x=.25 + .5 * float(fields[2]), x2=.25 + .5 * float(fields[3]),
                             y=float(fields[5]), y2=float(fields[6]), curve=shape, color=int(fields[7]))
                event['smoothness'] = float(fields[10]) if len(fields) > 10 else 1.
                if not math.isfinite(event['smoothness']):
                    raise ValueError('Arc 平滑度必须为有限数字')
                if event['kind'] == 'trace' and end < time:
                    # Render from early to late while preserving the original path.
                    time, end = end, time
                    event['time'], event['end'] = time, end
                    event['x'], event['x2'] = event['x2'], event['x']
                    event['y'], event['y2'] = event['y2'], event['y']
                    event['curve'] = shape.translate(str.maketrans('io', 'oi'))
                current_arc = event
            if end < time or not all(math.isfinite(float(value)) for value in (time, end, event['x'], event.get('x2', 0), event.get('y', 0), event.get('y2', 0))):
                raise ValueError('音符时间或坐标无效')
            event['group'] = group_id
            events.append(event)
        except (IndexError, ValueError) as error:
            raise ValueError(f'AFF 事件 {token[0]} 无效: {error}') from error
    if not events:
        raise ValueError('AFF 没有可渲染的音符')
    chart_end = max(event['end'] for event in events)
    timings = sorted(dict(timings).items())
    from rhythm_parser.games.arcaea.aff import is_various_sized_arctap
    for event in events:
        if event['kind'] == 'arc' and is_various_sized_arctap(event):
            event.update(kind='arctap', scale=abs(event['x2'] - event['x']) * 4,
                         x=(event['x'] + event['x2']) / 2)
    return dict(events=events, timings=timings, group_timings=group_timings,
                global_line_timings=global_line_timings, groups=group_info,
                controls=controls, chart_end=chart_end, offset=offset,
                warnings=sorted(warnings))


def _prepare_scene(raw, base_bpm):
    timings, chart_end = raw['timings'], raw['chart_end']
    totals = defaultdict(float)
    for index, (time, bpm) in enumerate(timings):
        if 50 <= bpm <= 500:
            end = min(timings[index + 1][0], chart_end - raw['offset']) if index + 1 < len(timings) else chart_end - raw['offset']
            totals[bpm] += max(0, end - time)
    if not base_bpm:
        if not totals:
            raise ValueError('无法识别 Base BPM，请手动填写')
        base_bpm = max(totals, key=totals.get)
    groups = [dict(group) for group in raw['groups']]
    for group, points in zip(groups, raw['group_timings']):
        group['scroll'] = compile_scroll(points, base_bpm)
    events = [dict(event) for event in raw['events']]
    controls = [dict(control) for control in raw['controls']]
    for event in events:
        event['scroll_points'] = event_points(event, groups[event['group']]['scroll'])
    compile_controls(controls)
    has_six = any(control['type'] == 'enwidenlanes' and control['target'] == 1 for control in controls)
    events.sort(key=lambda event: event['time'])
    for index, event in enumerate(events):
        event['id'] = index
    compile_highlights(events, groups)
    return dict(events=events, base_bpm=base_bpm, window_ms=240000 / base_bpm,
                duration=max(0, chart_end) / 1000 + 1, offset=raw['offset'],
                warnings=raw['warnings'], controls=[control for control in controls if control['type'] == 'enwidencamera'],
                scenecontrols=controls, groups=groups, has_six=has_six,
                beatlines=beatline_times(raw['global_line_timings'], chart_end + 1000,
                                         min(0, min(event['time'] for event in events)), raw['offset']))


@lru_cache(maxsize=12)
def _prepared_aff(path, stamp, base_bpm):
    return _prepare_scene(_parse_aff(path, stamp), base_bpm)


def scene_options(directory, chart, payload):
    from rhythm_parser.config import side
    from rhythm_parser.games.arcaea.aff import chart_base_bpm
    return options({**payload, 'side': side(directory),
                    'base_bpm': chart_base_bpm(directory, chart)})


def scene_music(directory):
    return next((name for name in ('base.ogg', 'base.mp3', 'base.wav') if (directory / name).is_file()), None)


def scene_version(root, directory, chart, opts):
    from rhythm_parser.config import load_config
    from rhythm_parser.files import resource_directory
    skin = resource_directory(root) / 'skin'
    paths = [directory / f'{chart}.aff', skin / 'Arcade-editor-skin.json', skin / 'topview-layout.json']
    paths.extend(sorted(path for part in ('track', 'notes') for path in (skin / part).glob('*.png')))
    stamps = []
    for path in paths:
        try:
            stat = path.stat()
            stamps.append((path.name, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size, stat.st_ino))
        except FileNotFoundError:
            stamps.append((path.name, None))
    inputs = (opts, stamps, scene_music(directory), load_config(root / 'config.txt').volume)
    return hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()


def scene(root, directory, chart, payload, *, prepare_geometry=True, resolved_options=None):
    from rhythm_parser.render.topview.materials import specification
    from rhythm_parser.render.topview.materials import asset_path
    from rhythm_parser.render.topview.materials import average_track_color
    directory = Path(directory)
    opts = dict(resolved_options) if resolved_options is not None else scene_options(directory, chart, payload)
    if prepare_geometry:
        data = read_aff(directory / f'{chart}.aff', opts['base_bpm'])
    else:
        path = (directory / f'{chart}.aff').resolve()
        stat = path.stat()
        stamp = (stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size, stat.st_ino)
        raw = _parse_aff(str(path), stamp)
        controls = [dict(control) for control in raw['controls']]
        compile_controls(controls)
        data = dict(events=[], base_bpm=opts['base_bpm'], duration=max(0, raw['chart_end']) / 1000 + 1,
                    offset=raw['offset'], warnings=raw['warnings'], controls=[c for c in controls if c['type']=='enwidencamera'],
                    scenecontrols=controls, groups=[dict(group) for group in raw['groups']],
                    has_six=any(c['type']=='enwidenlanes' and c['target']==1 for c in controls))
    render_width, render_height = topview_size(data['has_six'])
    opts.update(width=render_width, height=render_height)
    music = scene_music(directory)
    material = specification(root, opts['side'], opts['skin'])
    border = material['layout']['track_border_pixels']
    track_path = asset_path(root, material['assets']['track'])
    background_color = average_track_color(track_path, border['left'], border['right'])
    result = {**data, 'events': ([dict(event) for event in data['events']
                               if not (event['kind'] == 'trace' and event['time'] == event['end'])] if prepare_geometry else []),
              'window_ms': 60000 / data['base_bpm'] * opts['view_beats'],
              'options': opts, 'music': music, 'material': material,
              'background_color': background_color}
    if not prepare_geometry:
        return result
    fill_arc_gaps(result['events'], result['groups'])
    # Preserve texel density, but never allocate full ribbons far beyond the canvas.
    # Include both camera extrema and the timinggroup shear across the visible height.
    border = material['layout']['track_border_pixels']
    usable = material['layout']['track_usable_width']
    border_ratio = (border['left'] + border['right']) / usable
    widths = [(opts['width'] * (.8 if data['has_six'] else 1)) / (1 + border_ratio)]
    if data['has_six']:
        widths.append(opts['width'] / (1.5 + border_ratio))
    # Keep the vertical texture period independent of camera/lane width so
    # changing width cannot turn accumulated scroll distance into extra motion.
    from PIL import Image
    from rhythm_parser.render.topview.materials import TRACK_VERTICAL_COMPRESSION
    with Image.open(track_path) as track_image:
        material['layout']['track_repeat_height'] = max(1, math.floor(
            opts['width'] * track_image.height / usable * TRACK_VERTICAL_COMPRESSION + .5))
    for event in result['events']:
        if event['kind'] not in ('arc', 'trace'):
            continue
        compile_mesh(event, arc_x, arc_y)
        group = data['groups'][event['group']]
        if abs(group['depth']) < 1e-8:
            continue
        shift = group['shear'] / group['depth'] * opts['height'] * .97
        limits = []
        for width in widths:
            left = (opts['width'] - width + width * (border['left'] - border['right']) / usable) / 2
            limits.append(((-left + min(0, shift) - 4) / width,
                           (opts['width'] - left + max(0, shift) + 4) / width))
        half = (.15 if event['kind'] == 'trace' else .9) / 17
        low = max(min(event['x'], event['x2']) - half, min(a for a, _ in limits))
        high = min(max(event['x'], event['x2']) + half, max(b for _, b in limits))
        event['render_bounds'] = [low, max(low + 1e-6, high)]
    return result


def prepare_video(root, directory, chart, payload):
    from rhythm_parser.render.media import PREROLL
    from rhythm_parser.render.composition import record_render
    from rhythm_parser.runtime import should_generate
    import shutil
    import time
    if not shutil.which('ffmpeg'):
        raise ValueError('导出需要安装 FFmpeg 并加入 PATH')
    output = Path(directory) / f'topview_{chart}.mp4'
    if not should_generate(output, 'topview'):
        print(f'沿用已有俯视视频: {output}', flush=True)
        return None
    prepared_at = time.perf_counter()
    print('俯视视频：准备可复用的分段、图层和可见范围索引…', flush=True)
    data = scene(root, directory, chart, payload)
    from rhythm_parser.render import canvas
    print(f'俯视准备完成：{time.perf_counter() - prepared_at:.1f} 秒；后续复用对象几何与贴图。', flush=True)
    fps = FPS
    music = Path(directory) / data['music'] if data['music'] else None
    mixed = Path(directory) / f'note_{chart}.ogg'
    if os.environ.get('RHYTHM_WEB_JOB') and mixed.is_file():
        music = mixed
    duration = data['duration']
    if music and shutil.which('ffprobe'):
        probe = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'json', str(music)], capture_output=True, text=True, check=True,
                               creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
        duration = max(duration, float(json.loads(probe.stdout)['format']['duration']))
    frames = math.ceil((duration + PREROLL) * fps)

    def record():
        record_render(Path(directory), chart, 'topview',
                      options={key: value for key, value in data['options'].items() if key not in ('side', 'fps')})

    return canvas.Render(data, frames, output, music, record)


def render_video(root, directory, chart, payload):
    from rhythm_parser.render import canvas
    from rhythm_parser.config import load_config
    video = prepare_video(root, directory, chart, payload)
    canvas.encode(root, [video], load_config(root / 'config.txt').render_workers)
    return Path(directory) / f'topview_{chart}.mp4'
