from rhythm_parser.render.topview.geometry import (
    arc_x, arc_y, geometry, fill_arc_gaps, render_order, prepare_layer_plan, compile_scroll,
    position_at, event_points, beatline_times, group_attributes, parse_control, compile_controls,
    compile_highlights, highlighted, IGNORED, compile_mesh, mesh_point, VisibilityIndex, RibbonTiles
)
from bisect import bisect_left, bisect_right
from collections import defaultdict, OrderedDict
from dataclasses import dataclass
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

SIDES = {
    'light': {'background': '#e7eaf3', 'track': '#59647e', 'line': '#c6e9ff', 'tap': '#e5f9ff', 'hold': '#89d7fa', 'trace': '#c0cad9'},
    'dark': {'background': '#141322', 'track': '#302941', 'line': '#baabdc', 'tap': '#c5a9ff', 'hold': '#8d64cb', 'trace': '#9a91b4'},
    'colorless': {'background': '#222426', 'track': '#45494c', 'line': '#eeeeee', 'tap': '#ffffff', 'hold': '#b7bec4', 'trace': '#929a9f'},
}


BUILTIN_SKINS = tuple(f'arcaea:{name}' for name in TRACKS)


def skins(root):
    from rhythm_parser.render.topview.materials import catalogue
    return catalogue(root)


def options(payload, root):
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
    return _read_aff(str(path), stamp, base_bpm)


@lru_cache(maxsize=12)
def _read_aff(path, stamp, base_bpm):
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
    totals = defaultdict(float)
    for index, (time, bpm) in enumerate(timings):
        if 50 <= bpm <= 500:
            end = min(timings[index + 1][0], chart_end - offset) if index + 1 < len(timings) else chart_end - offset
            totals[bpm] += max(0, end - time)
    if not base_bpm:
        if not totals:
            raise ValueError('无法识别 Base BPM，请手动填写')
        base_bpm = max(totals, key=totals.get)
    for group, points in zip(group_info, group_timings):
        group['scroll'] = compile_scroll(points, base_bpm)
    from rhythm_parser.games.arcaea.aff import is_various_sized_arctap
    for event in events:
        if event['kind'] == 'arc' and is_various_sized_arctap(event):
            event.update(kind='arctap', scale=abs(event['x2'] - event['x']) * 4,
                         x=(event['x'] + event['x2']) / 2)
        event['scroll_points'] = event_points(event, group_info[event['group']]['scroll'])
    compile_controls(controls)
    has_six = any(control['type'] == 'enwidenlanes' and control['target'] == 1 for control in controls)
    events.sort(key=lambda event: event['time'])
    for index, event in enumerate(events):
        event['id'] = index
    compile_highlights(events, group_info)
    return dict(events=events, base_bpm=base_bpm,
                window_ms=240000 / base_bpm, duration=max(0, chart_end) / 1000 + 1,
                offset=offset, warnings=sorted(warnings),
                controls=[control for control in controls if control['type'] == 'enwidencamera'],
                scenecontrols=controls, groups=group_info, has_six=has_six,
                beatlines=beatline_times(global_line_timings, chart_end + 1000,
                                        min(0, min(event['time'] for event in events)), offset))


def scene_options(root, directory, chart, payload):
    from rhythm_parser.config import side
    from rhythm_parser.games.arcaea.aff import chart_base_bpm
    return options({**payload, 'side': side(directory),
                    'base_bpm': chart_base_bpm(directory, chart)}, root)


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
    opts = dict(resolved_options) if resolved_options is not None else scene_options(root, directory, chart, payload)
    data = read_aff(directory / f'{chart}.aff', opts['base_bpm'])
    render_width, render_height = topview_size(data['has_six'])
    opts.update(width=render_width, height=render_height)
    music = scene_music(directory)
    material = specification(root, opts['side'], opts['skin'])
    border = material['layout']['track_border_pixels']
    track_path = asset_path(root, material['assets']['track'])
    background_color = average_track_color(track_path, border['left'], border['right'])
    from rhythm_parser.config import load_config
    result = {**data, 'volume': load_config(root / 'config.txt').volume, 'events': ([dict(event) for event in data['events']
                               if not (event['kind'] == 'trace' and event['time'] == event['end'])] if prepare_geometry else []),
              'window_ms': 60000 / data['base_bpm'] * opts['view_beats'],
              'options': opts, 'palette': SIDES[opts['side']], 'music': music, 'material': material,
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


@dataclass(frozen=True)
class RenderObject:
    event: dict
    partition: int
    layers: tuple


class Renderer:
    """One object queue for every note and scroll group; caches belong to objects."""
    def __init__(self, data, root):
        from PIL import Image
        self.Image = Image
        from rhythm_parser.render.topview.materials import TextureSampler
        self.sampler = TextureSampler()
        self.output_width = data['options']['width']
        self.canonical = all(abs(group['shear']) < 1e-12 for group in data['groups'])
        if self.canonical:
            border = data['material']['layout']['track_border_pixels']
            border_ratio = (border['left'] + border['right']) / data['material']['layout']['track_usable_width']
            self.canonical_track_width = self.output_width * (.8 if data['has_six'] else 1) / (1 + border_ratio)
            # Include the complete six-lane surface before camera scaling, so
            # content outside the four-lane viewport is never clipped too soon.
            canvas_width = (max(self.output_width, math.ceil(self.canonical_track_width * (1.5 + border_ratio)/2)*2 + 4)
                            if data['has_six'] else self.output_width)
            data = {**data, 'options': {**data['options'], 'width': canvas_width}}
        self.data, self.width = data, data['options']['width']
        self.height = data['options']['height']
        from rhythm_parser.render.topview.materials import load_texture
        self.textures = {key: load_texture(root, name) for key, name in data['material']['assets'].items()}
        self.root = root
        self.background_color = data['background_color']
        self.arc_cache = OrderedDict()
        self.arc_cache_bytes = 0
        self.head_cache = {}
        self.connector_cache = {}
        self.visibility = VisibilityIndex(data)
        self.ribbons = RibbonTiles(data, self.textures)
        self.sprite_cache = OrderedDict()
        self.sprite_cache_bytes = 0
        self.beatline_positions = sorted(position_at(data['groups'][0]['scroll'], math.trunc(timestamp))
                                         for timestamp in data['beatlines'])

        partitions = {}
        self.group_partition = {}
        self.partition_plans = {}
        self.objects = {}
        transforms = {}
        for event in self.data['events']:
            group_id = event['group']
            group = self.data['groups'][group_id]
            transform = (tuple(map(tuple, group['scroll'])), group['shear'], group['depth'])
            partition = transforms.setdefault(transform, len(transforms))
            self.group_partition[group_id] = partition
            partitions.setdefault(partition, []).append(event)
        for partition, events in partitions.items():
            plan = prepare_layer_plan({**self.data, 'events': events})
            self.partition_plans[partition] = plan
            for event in events:
                layers = tuple(plan[event['id']]) if plan is not None else ()
                self.objects[event['id']] = RenderObject(event, partition, layers)
        self.output_sprite_cache = OrderedDict()


    def frame_geometry(self, now):
        g = geometry(self.data, self.output_width, now)
        self.output_geometry = g
        if not self.canonical:
            return g
        width = self.canonical_track_width
        layout = self.data['material']['layout']
        border = layout['track_border_pixels']
        left_border = width * border['left'] / layout['track_usable_width']
        right_border = width * border['right'] / layout['track_usable_width']
        left = (self.width-width+left_border-right_border)/2
        return {**g, 'ratio': 0, 'width': width, 'left': left,
                'track_left': left-width/4, 'track_width': width*1.5,
                'border_left_width': left_border, 'border_right_width': right_border,
                'viewport_left': 0, 'viewport_width': self.width}


    def _commands(self, visible, now, g, origins):
        partitions = {self.group_partition[event['group']] for event in visible}
        if not partitions:
            return []
        if len(partitions)==1:
            partition = next(iter(partitions))
            if self.partition_plans[partition] is not None:
                commands = []
                for event in visible:
                    for rank, start, end in self.objects[event['id']].layers:
                        if event['kind'] in ('arc','trace') and event['end']>event['time']:
                            start = max(now, start)
                            if start>=end:
                                continue
                        commands.append((rank, event, start, end))
                commands.sort(key=lambda item:item[0])
                return [(event,start,end) for _,event,start,end in commands]
        # Only the ordering depends on relative group motion. Every object keeps
        # the same geometry, texture cache and drawing route in all cases.
        return render_order(self.data, now, None, visible, g, origins)


    def _draw_objects(self, image, g, commands, origins, states, clip, now=-float('inf')):
        from rhythm_parser.render.topview.materials import blit
        from rhythm_parser.render.topview.materials import arc_bounds
        from rhythm_parser.render.topview.materials import bake_arc
        from rhythm_parser.render.topview.materials import bake_arc_head
        from rhythm_parser.render.topview.materials import bake_arc_connector
        span = self.data['window_ms']
        groups = self.data['groups']
        x = lambda value: self.left + value * self.track_width
        for event, draw_start, draw_end in commands:
            group = groups[event['group']]
            if event['end'] <= now or event['group'] in g['hidden'] or abs(group['depth']) < 1e-8:
                continue
            current_position = origins[event['group']]
            y = lambda time: self.bottom - ((mesh_point(event, time)[3] if event['kind'] in ('arc', 'trace')
                                            else position_at(group['scroll'], time)) - current_position) / span * (self.bottom - self.top)
            projection = (None if abs(group['shear']) < 1e-12 and abs(group['depth'] - 1) < 1e-12
                          else (group['shear'], group['depth'], self.bottom))
            def note_blit(texture, box, cached=False, static=True):
                if cached and projection is None:
                    left = math.floor(box[0])
                    phase = (round(box[0]-left, 9), 0)
                    size = (round(box[2]-box[0], 9), round(box[3]-box[1], 9))
                    key = (event['id'], id(texture), size, phase)
                    sprite = self.sprite_cache.get(key)
                    if sprite is None:
                        sprite = self.Image.new('RGBA', (math.ceil(phase[0]+size[0]), math.ceil(phase[1]+size[1])))
                        blit(sprite, texture, (*phase, phase[0]+size[0], phase[1]+size[1]), (0, 0, *sprite.size))
                        self.sprite_cache[key] = sprite
                        self.sprite_cache_bytes += sprite.width*sprite.height*4
                        while self.sprite_cache_bytes > 32*1024*1024 and len(self.sprite_cache)>1:
                            _, old = self.sprite_cache.popitem(last=False)
                            self.sprite_cache_bytes -= old.width*old.height*4
                    blit(image, sprite, (left, box[1], left+sprite.width, box[1]+sprite.height), clip,
                         placement=self.placement, sampler=self.sampler, cache=True)
                    return
                blit(image, texture, box, clip, projection=projection, placement=self.placement,
                     sampler=self.sampler, cache=static)
            def timed_blit(texture, left, right):
                if event['end'] == event['time']:
                    cy = y(event['time'])
                    note_blit(texture, (left, cy - 2, right, cy + 2))
                    return
                points = event.get('render_scroll_points', event['scroll_points'])
                for first, last in zip(points, points[1:]):
                    start, end = max(now, first[0], draw_start), min(last[0], draw_end)
                    if start >= end:
                        continue
                    top, bottom = y(end), y(start)
                    duration = event['end'] - event['time']
                    source_top = (event['end'] - end) / duration * texture.height
                    source_bottom = (event['end'] - start) / duration * texture.height
                    strip = texture.crop((0, math.floor(source_top), texture.width, max(math.floor(source_top) + 1, math.ceil(source_bottom))))
                    if top > bottom:
                        strip = strip.transpose(self.Image.Transpose.FLIP_TOP_BOTTOM)
                        top, bottom = bottom, top
                    if bottom - top < 1:
                        top, bottom = top - .5, bottom + .5
                    note_blit(strip, (left, top, right, bottom), static=False)
            kind, pos = event['kind'], x(event['x'])
            if kind in ('arc', 'trace'):
                active = states.get(event['id'], False)
                key = (event['id'], active)
                tile_clip = (clip[0], clip[1], clip[2], clip[3])
                zero_connector = kind == 'arc' and event['time'] == event['end']
                if zero_connector:
                    if key not in self.connector_cache:
                        self.connector_cache[key] = bake_arc_connector(self.root, event, self.data['material'], highlight=active)
                    xa, xb = x(event['x']), x(event['x2'])
                    half = self.track_width * .15 / 17
                    edge = self.track_width * .9 / 17
                    cy = y(event['time'])
                    note_blit(self.connector_cache[key], (min(xa, xb) - edge, cy - half, max(xa, xb) + edge, cy + half))
                tiled = zero_connector or event.get('mesh_segments') == 0 or (g['ratio'] in (0, 1) and self.ribbons.draw(
                    image, event, draw_start, draw_end, self.track_width, self.left,
                    self.bottom, current_position, tile_clip, active, placement=self.placement, sampler=self.sampler))
                if not tiled:
                    if key not in self.arc_cache:
                        self.arc_cache[key] = bake_arc(self.root, event, self.data['material'], highlight=active)
                        self.arc_cache_bytes += self.arc_cache[key].width * self.arc_cache[key].height * 4
                    left, right = arc_bounds(event)
                    timed_blit(self.arc_cache[key], x(left), x(right))
                if (event.get('render_head') and now <= event['time']
                        and draw_start <= event['time'] + 1e-6 and draw_end >= event['time']):
                    head_key = (event.get('color'), event['y'], active)
                    if head_key not in self.head_cache:
                        if len(self.head_cache) >= 64:
                            self.head_cache.pop(next(iter(self.head_cache)))
                        self.head_cache[head_key] = bake_arc_head(self.root, event, self.data['material'], highlight=active)
                    half = self.track_width * .9 / 17
                    length = .9 * (self.bottom - self.top) / (span * .0265)
                    cy = y(event['time'])
                    note_blit(self.head_cache[head_key], (pos - half, cy, pos + half, cy + length), cached=True)
            elif kind == 'hold':
                half = self.track_width / 8 * self.data['material']['layout']['hold_lane_fraction']
                texture = self.textures['hold_highlight' if states.get(event['id'], False) else 'hold']
                top, bottom = y(event['end']), y(max(now, event['time']))
                if top > bottom:
                    texture = texture.transpose(self.Image.Transpose.FLIP_TOP_BOTTOM)
                    top, bottom = bottom, top
                if bottom > top:
                    note_blit(texture, (pos-half, top, pos+half, bottom))
            else:
                texture = self.textures[kind]
                half = (self.track_width * .13125 * event.get('scale', 1) if kind == 'arctap' else
                        self.track_width / 8 * self.data['material']['layout']['tap_lane_fraction'])
                cy = y(event['time'])
                rh = self.track_width * .6 / 17 * (1.2 if kind == 'tap' else 1)
                note_blit(texture, (pos - half, cy - 2 * rh, pos + half, cy), cached=True)

    def _sprite(self, image, texture, box, opacity=1):
        """Cache thin output-space dividers, rails and judgement-line sprites."""
        from rhythm_parser.render.topview.materials import blit
        if opacity <= 0:
            return
        left, top = math.floor(box[0]), math.floor(box[1])
        local = (box[0]-left, box[1]-top, box[2]-left, box[3]-top)
        key = id(texture), tuple(round(value, 9) for value in local)
        if key not in self.output_sprite_cache:
            sprite = self.Image.new('RGBA', (math.ceil(local[2]), math.ceil(local[3])))
            blit(sprite, texture, local, (0, 0, *sprite.size))
            self.output_sprite_cache[key] = sprite
            while len(self.output_sprite_cache) > 96:
                self.output_sprite_cache.popitem(last=False)
        sprite = self.output_sprite_cache[key]
        if opacity < 1:
            sprite = sprite.copy()
            sprite.putalpha(sprite.getchannel('A').point([round(v*opacity) for v in range(256)]))
        # blit takes the exact integer-copy path for these cached sprites.
        blit(image, sprite, (left, top, left+sprite.width, top+sprite.height),
             (0, 0, image.width, image.height))

    def _track_period(self, out):
        import numpy as np
        from collections import OrderedDict
        layout = self.data['material']['layout']
        period = layout['track_repeat_height']
        border = layout['track_border_pixels']
        texture = self.textures['track']
        if not hasattr(self, '_period_layers'):
            self._period_layers = OrderedDict()
            self._coverage_columns = np.arange(self.output_width, dtype=np.float64)
        if not hasattr(self, '_fixed_period'):
            body = texture.crop((border['left'], 0, texture.width-border['right'], texture.height))
            body.putalpha(255)
            self._fixed_period = body.resize((self.output_width, period), self.Image.Resampling.BICUBIC)
        key = tuple(out[field] for field in ('left', 'width', 'track_left', 'track_width',
                                            'lane_ratio', 'border_left_width', 'border_right_width'))
        if key in self._period_layers:
            self._period_layers.move_to_end(key)
            return self._period_layers[key]
        left, right = out['left'], out['left']+out['width']
        extra_left, extra_right = out['track_left'], out['track_left']+out['track_width']
        ratio, columns = out['lane_ratio'], self._coverage_columns
        def coverage(a, b):
            return np.maximum(0., np.minimum(columns+1., b)-np.maximum(columns, a))
        row = np.rint(255*np.minimum(1., coverage(left, right)+ratio*(
            coverage(extra_left, left)+coverage(right, extra_right)))).astype('uint8')
        stripe = self._fixed_period.copy()
        stripe.putalpha(self.Image.frombytes('L', (self.output_width, 1), row.tobytes()).resize(
            (self.output_width, period), self.Image.Resampling.NEAREST))
        if not hasattr(self, '_rail_textures'):
            self._rail_textures = (texture.crop((0, 0, border['left'], texture.height)) if border['left'] else None,
                                   texture.crop((texture.width-border['right'], 0, texture.width, texture.height)) if border['right'] else None)
        rail_left, rail_right = self._rail_textures
        for a, b, opacity in ((left, right, 1-ratio), (extra_left, extra_right, ratio)):
            if rail_left is not None:
                self._sprite(stripe, rail_left, (a-out['border_left_width'], 0, a, period), opacity)
            if rail_right is not None:
                self._sprite(stripe, rail_right, (b, 0, b+out['border_right_width'], period), opacity)
        self._period_layers[key] = stripe
        while len(self._period_layers) > 12:
            self._period_layers.popitem(last=False)
        return stripe

    def _background_output(self, now, fixed, out):
        from rhythm_parser.render.topview.materials import blit
        from bisect import bisect_left
        from bisect import bisect_right
        stripe = self._track_period(out)
        period = stripe.height
        ratio = out['lane_ratio']
        root = position_at(self.data['groups'][0]['scroll'], now)
        phase = root/self.data['window_ms']*self.bottom*.85 % period
        image = self.Image.new('RGBA', (self.output_width, self.height))
        for y in range(math.floor(phase)-period, self.height, period):
            image.paste(stripe, (0, y))
        layout = self.data['material']['layout']
        dw = out['width'] * self.textures['divider'].width / layout['track_usable_width']
        for index in range(1, 4):
            x = out['left'] + out['width']*index/4
            self._sprite(image, self.textures['divider'], (x-dw/2, 0, x+dw/2, self.height))
        for x in (out['left'], out['left']+out['width']):
            self._sprite(image, self.textures['divider'], (x-dw/2, 0, x+dw/2, self.height), ratio)
        start = bisect_left(self.beatline_positions, root)
        end = bisect_right(self.beatline_positions, root+self.data['window_ms'])
        line = self.Image.new('RGBA', (1, 1), (120, 120, 120, 70))
        for position in self.beatline_positions[start:end]:
            distance = position-root
            y = self.bottom-distance/self.data['window_ms']*self.bottom
            thickness = (20+distance*26.5/1000)*.01*self.bottom/(self.data['window_ms']*.0265)
            width = out['width']*(1+ratio*.5)
            center = out['left']+out['width']/2
            blit(image, line, (center-width/2, y-thickness/2, center+width/2, y+thickness/2),
                 (0, 0, self.output_width, math.floor(self.bottom)))
        line_height = max(2, out['width']*.025)
        y0, y1 = self.bottom-line_height/2, self.bottom+line_height/2
        self._sprite(image, self.textures['line'], (out['left'], y0, out['left']+out['width'], y1))
        self._sprite(image, self.textures['line'], (out['track_left'], y0, out['left'], y1), ratio)
        self._sprite(image, self.textures['line'],
                     (out['left']+out['width'], y0, out['track_left']+out['track_width'], y1), ratio)
        opacity = layout['track_opacity']
        if opacity != 1:
            image.putalpha(image.getchannel('A').point([round(v*opacity) for v in range(256)]))
        return image

    def frame(self, seconds):
        now = seconds*1000
        fixed = self.frame_geometry(now)
        self.left, self.track_width = fixed['left'], fixed['width']
        self.top, self.bottom = fixed['top'], fixed['bottom']
        out = self.output_geometry
        groups = self.data['groups']
        origins = [position_at(group['scroll'], now) for group in groups]
        visible = self.visibility.visible(self.data, now, fixed['hidden'], origins)
        commands = self._commands(visible, now, fixed, origins)
        background = self._background_output(now, fixed, out)
        if not commands:
            return self._flatten(background)
        self.ribbons.begin_frame(visible)
        zoom = out['width']/self.track_width
        offset = out['left']-self.left*zoom
        self.placement = (zoom, offset)
        left, right = (0, self.output_width) if out['lane_ratio']>0 else (
            math.ceil(out['viewport_left']), math.floor(out['viewport_left']+out['viewport_width']))
        clip = ((left-offset)/zoom, math.ceil(self.top),
                (right-offset)/zoom, math.floor(self.bottom))
        states = {event['id']: highlighted(event, now) for event in visible}
        self._draw_objects(background, fixed, commands, origins, states, clip, now=now)
        if self.arc_cache_bytes > 128*1024*1024:
            visible_ids = {event['id'] for event in visible}
            for key in list(self.arc_cache):
                if key[0] not in visible_ids:
                    old = self.arc_cache.pop(key)
                    self.arc_cache_bytes -= old.width*old.height*4
                    if self.arc_cache_bytes <= 128*1024*1024:
                        break
        return self._flatten(background)


    def _flatten(self, image):
        output = self.Image.new('RGB', image.size, self.background_color)
        output.paste(image, (0,0), image.getchannel('A'))
        return output



def render_video(root, directory, chart, payload):
    from rhythm_parser.render.media import PREROLL
    from rhythm_parser.render.composition import record_render
    from rhythm_parser.runtime import tqdm
    from rhythm_parser.runtime import should_generate
    from concurrent.futures import ThreadPoolExecutor
    import shutil
    import time
    if not shutil.which('ffmpeg'):
        raise ValueError('导出需要安装 FFmpeg 并加入 PATH')
    output = Path(directory) / f'topview_{chart}.mp4'
    if not should_generate(output, 'topview'):
        print(f'沿用已有俯视视频: {output}', flush=True)
        return output
    prepared_at = time.perf_counter()
    print('俯视视频：准备可复用的分段、图层和可见范围索引…', flush=True)
    data = scene(root, directory, chart, payload)
    renderer = Renderer(data, root)
    print(f'俯视准备完成：{time.perf_counter() - prepared_at:.1f} 秒；后续复用对象几何与贴图。', flush=True)
    fps = FPS
    music = Path(directory) / data['music'] if data['music'] else None
    mixed = Path(directory) / f'note_{chart}.wav'
    if os.environ.get('RHYTHM_WEB_JOB') and mixed.is_file():
        music = mixed
    duration = data['duration']
    if music and shutil.which('ffprobe'):
        probe = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'json', str(music)], capture_output=True, text=True, check=True,
                               creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
        duration = max(duration, float(json.loads(probe.stdout)['format']['duration']))
    frames = math.ceil((duration + PREROLL) * fps)
    temp = output.with_suffix('.tmp.mp4')
    command = ['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{renderer.output_width}x{renderer.height}', '-r', str(fps), '-i', '-']
    if music:
        command += ['-i', str(music), '-map', '0:v:0', '-map', '1:a:0', '-af', f'adelay={int(PREROLL * 1000)}:all=1,apad', '-c:a', 'aac', '-b:a', '192k']
    command += ['-c:v', 'libx264', '-preset', 'veryfast', '-crf', '18', '-pix_fmt', 'yuv420p', '-movflags', '+faststart']
    command += ['-t', str(frames / fps), str(temp)]
    process = subprocess.Popen(command, stdin=subprocess.PIPE, bufsize=4 * 1024 * 1024,
                               creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
    writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix='topview-encode')
    pending = None
    draw_seconds, wait_seconds = 0., 0.
    try:
        for frame in tqdm(range(frames), desc='俯视视频', unit='frame'):
            began = time.perf_counter()
            pixels = renderer.frame(frame / fps - PREROLL).tobytes()
            draw_seconds += time.perf_counter() - began
            began = time.perf_counter()
            if pending is not None:
                pending.result()
            wait_seconds += time.perf_counter() - began
            # At most one frame is in flight; drawing the next frame can overlap
            # a blocked pipe write without sharing mutable rendering caches.
            pending = writer.submit(process.stdin.write, pixels)
        finishing_at = time.perf_counter()
        if pending is not None:
            pending.result()
        process.stdin.close()
        if process.wait():
            raise RuntimeError('FFmpeg 导出失败')
        temp.replace(output)
        record_render(Path(directory), chart, 'topview',
                     options={key: value for key, value in data['options'].items() if key not in ('side', 'fps')})
        finish_seconds = time.perf_counter() - finishing_at
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait()
        writer.shutdown(wait=True, cancel_futures=True)
        temp.unlink(missing_ok=True)
    print(f'俯视绘帧累计 {draw_seconds:.1f} 秒，等待编码管道累计 {wait_seconds:.1f} 秒，编码收尾 {finish_seconds:.1f} 秒。', flush=True)
    print(f'已导出: {output}', flush=True)
    return output
