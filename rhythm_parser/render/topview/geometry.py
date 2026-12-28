from bisect import bisect_right, bisect_left
import math
import re
from rhythm_parser.games.arcaea.aff import connected_arc_pairs
from collections import OrderedDict, defaultdict
import heapq

def compile_scroll(points, base_bpm):
    points = sorted(dict(points).items())
    table, position = [], 0
    for index, (time, bpm) in enumerate(points):
        if index:
            previous_time, previous_bpm = points[index - 1]
            position += (time - previous_time) * previous_bpm / base_bpm
        table.append([time, bpm / base_bpm, position])
    return table


def position_at(table, time):
    if not table:
        return 0
    index = max(0, bisect_right(table, [time, float('inf'), float('inf')]) - 1)
    start, rate, position = table[index]
    return position + (time - start) * rate


def event_points(event, table):
    cuts = [event['time']]
    cuts.extend(point[0] for point in table if event['time'] < point[0] < event['end'])
    if event['end'] != event['time']:
        cuts.append(event['end'])
    return [[time, position_at(table, time)] for time in cuts]


def beatline_times(timings, end, begin=0, offset=0):
    """Arcade-plus CalculateBeatlineTimes: global timing, reset at each event."""
    timings = sorted(timings, key=lambda item: item[0])
    result = []
    for index, (time, bpm, beats) in enumerate(timings):
        if bpm == 0 or beats == 0:
            result.append(time)
            continue
        step = 60000 / abs(bpm) * beats
        if step <= 0:
            continue
        stop = timings[index + 1][0] if index + 1 < len(timings) else end
        count = max(0, math.ceil((stop - time) / step))
        result.extend(time + n * step for n in range(count) if time + n * step < stop)
    if timings and timings[0][1] and timings[0][2] > 0:
        step = 60000 / abs(timings[0][1]) * timings[0][2]
        n = 1
        while offset - n * step >= begin:
            result.append(offset - n * step)
            n += 1
    return sorted(result)


SUPPORTED = ('enwidencamera', 'enwidenlanes', 'hidegroup')


IGNORED = ('trackhide', 'trackshow', 'trackdisplay')


def group_attributes(group_id, attributes):
    group = dict(id=group_id, anglex=0, angley=0, noinput=False, attributes=attributes)
    for attribute in attributes.lower().split('_'):
        if attribute == 'noinput':
            group['noinput'] = True
        match = re.fullmatch(r'(anglex|angley)([-+]?\d+)', attribute)
        if match:
            group[match[1]] = int(match[2]) / 10
    ax, ay = math.radians(group['anglex']), math.radians(group['angley'])
    # +X, then -Y applied to (0,0,1), projected onto the ground X/Z plane.
    group['shear'] = math.cos(ax) * math.sin(ay)
    group['depth'] = math.cos(ax) * math.cos(ay)
    return group


def parse_control(fields, offset, group_id):
    name = fields[1].lower() if len(fields) > 1 else ''
    if name not in SUPPORTED:
        return None
    if len(fields) != 4:
        raise ValueError(f'{name} 需要时间、类型、时长和开关四个参数')
    time, duration, enable = float(fields[0]) + offset, float(fields[2]), int(fields[3])
    if not math.isfinite(time) or not math.isfinite(duration) or (duration < 0 and name != 'hidegroup'):
        raise ValueError(f'{name} 的时间参数无效')
    return dict(type=name, time=time, duration=0 if name == 'hidegroup' else duration,
                target=int(enable > 0), group=group_id)


def value_at(control, time):
    progress = min(1, max(0, (time - control['time']) / control['duration'])) if control['duration'] else 1
    return control['from'] + (control['target'] - control['from']) * progress


def compile_controls(controls):
    controls.sort(key=lambda item: item['time'])
    previous = {}
    for control in controls:
        kind = control['type']
        if kind == 'hidegroup':
            continue
        prior = previous.get(kind)
        control['from'] = value_at(prior, control['time']) if prior else 0
        previous[kind] = control
    return controls


def state_at(data, time):
    state = dict(camera=0, lanes=0, hidden=set())
    for control in data.get('scenecontrols', []):
        if control['time'] > time:
            break
        name = control['type']
        if name == 'hidegroup':
            if control['group'] != 0:
                (state['hidden'].add if control['target'] else state['hidden'].discard)(control['group'])
        else:
            state['camera' if name == 'enwidencamera' else 'lanes'] = value_at(control, time)
    return state


def compile_highlights(events, groups):
    """Connect arcs globally; only timed, input-enabled arcs activate highlighting."""
    parents = list(range(len(events)))
    def root(index):
        while parents[index] != index:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index
    eligible = []
    for index, event in enumerate(events):
        if event['kind'] == 'hold' and not groups[event['group']]['noinput']:
            event.update(highlight_start=event['time'], highlight_end=event['end'])
        elif event['kind'] == 'arc':
            event['render_head'] = True
            eligible.append(index)
    # Renderer X spans the four ground lanes; AFF X spans the inner two.
    arcs = [dict(events[index], x=(events[index]['x'] - .25) * 2,
                 x2=(events[index]['x2'] - .25) * 2) for index in eligible]
    for tail, head in connected_arc_pairs(arcs):
        parents[root(eligible[head])] = root(eligible[tail])
        events[eligible[head]]['render_head'] = False
    chains = {}
    for index in eligible:
        chains.setdefault(root(index), []).append(index)
    for indices in chains.values():
        # Coincident zero-ms statements can form a cycle. Keep one visible head.
        if not any(events[index]['render_head'] for index in indices):
            first = min(indices, key=lambda index: (events[index]['time'], events[index]['id']))
            events[first]['render_head'] = True
    intervals = {}
    for index in eligible:
        key, event = root(index), events[index]
        if groups[event['group']]['noinput'] or event['end'] <= event['time']:
            continue
        start, end = intervals.get(key, (event['time'], event['end']))
        intervals[key] = (min(start, event['time']), max(end, event['end']))
    for index in eligible:
        if groups[events[index]['group']]['noinput'] or root(index) not in intervals:
            continue
        start, end = intervals[root(index)]
        events[index].update(highlight_start=start, highlight_end=end)


def highlighted(event, time):
    return event.get('highlight_start', float('inf')) <= time < event.get('highlight_end', -float('inf'))


def compile_mesh(event, sample_x, sample_height):
    start, end = event['time'], event['end']
    duration = end - start
    smoothness = max(1., event.get('smoothness', 1.))
    step = int(1000 / ((14 if duration < 1000 else 7) * smoothness)) if duration else 0
    count = math.ceil(duration / step) if step else 0
    if count == 0 and (event['x'] != event['x2'] or event['y'] != event['y2']):
        count = 1
    times = ([start + step * index for index in range(count)] + [end]) if count else [start]
    scroll = event['scroll_points']
    scroll_times = [point[0] for point in scroll]

    def position(t):
        index = min(len(scroll) - 2, max(0, bisect_right(scroll_times, t) - 1))
        if len(scroll) == 1:
            return scroll[0][1]
        a, b = scroll[index], scroll[index + 1]
        return a[1] + (b[1] - a[1]) * (t - a[0]) / (b[0] - a[0])

    event['mesh_segments'] = count
    event['mesh_times'] = times
    if duration == 0 and count:
        event['mesh_points'] = [[start, event['x'], event['y'], position(start)],
                                [end, event['x2'], event['y2'], position(end)]]
    else:
        event['mesh_points'] = [[t, sample_x(event, t), sample_height(event, t), position(t)] for t in times]
    # Raster timing follows the positions of the actual Arcade vertices. Merge
    # equal slopes only as an index; this never introduces a geometry vertex.
    runs = []
    for point in event['mesh_points']:
        value = [point[0], point[3]]
        if len(runs) >= 2 and value[0] != runs[-1][0] and runs[-1][0] != runs[-2][0]:
            before = (runs[-1][1] - runs[-2][1]) / (runs[-1][0] - runs[-2][0])
            after = (value[1] - runs[-1][1]) / (value[0] - runs[-1][0])
            if math.isclose(before, after, rel_tol=1e-10, abs_tol=1e-10):
                runs[-1] = value
                continue
        runs.append(value)
    event['render_scroll_points'] = runs


def mesh_point(event, time):
    points = event.get('mesh_points')
    if not points:
        return None
    if event['end'] == event['time']:
        return [time, (event['x'] + event['x2']) / 2, (event['y'] + event['y2']) / 2, points[0][3]]
    if len(points) == 1:
        return points[0]
    index = min(len(points) - 2, max(0, bisect_right(event['mesh_times'], time) - 1))
    a, b = points[index:index + 2]
    ratio = max(0, min(1, (time - a[0]) / (b[0] - a[0])))
    return [time] + [a[channel] + (b[channel] - a[channel]) * ratio for channel in (1, 2, 3)]


def mesh_times(event, start, end):
    times = event.get('mesh_times')
    if times is None:
        count = max(1, min(4096, math.ceil((end - start) / 8)))
        return [start + (end - start) * index / count for index in range(count + 1)]
    return [start] + times[bisect_right(times, start):bisect_left(times, end)] + ([end] if end != start else [])


class VisibilityIndex:
    """Index event bounds in each group's signed scroll coordinates once."""
    def __init__(self, data):
        self.span = data['window_ms']
        self.buckets = defaultdict(lambda: defaultdict(list))
        self.broad = defaultdict(list)
        for event in data['events']:
            group = data['groups'][event['group']]
            values = [point[1] * group['depth'] for point in event['scroll_points']]
            first, last = math.floor(min(values) / self.span), math.floor(max(values) / self.span)
            if last - first > 256:
                self.broad[event['group']].append(event)
            else:
                for bucket in range(first, last + 1):
                    self.buckets[event['group']][bucket].append(event)

    def visible(self, data, now, hidden, origins):
        result, seen = [], set()
        for group_id, buckets in self.buckets.items():
            group = data['groups'][group_id]
            if group_id in hidden or abs(group['depth']) < 1e-8:
                continue
            origin = origins[group_id] * group['depth']
            first = math.floor((origin - self.span * .1) / self.span)
            last = math.floor((origin + self.span * 1.1) / self.span)
            for bucket in range(first, last + 1):
                for event in buckets.get(bucket, ()):
                    if event['end'] > now and event['id'] not in seen:
                        seen.add(event['id'])
                        result.append(event)
        for group_id, events in self.broad.items():
            if group_id not in hidden:
                result.extend(event for event in events if event['end'] > now and event['id'] not in seen)
        return result


class RibbonTiles:
    """Rasterize each visible Arc tile once at its output scale, then only crop/paste.

    Groups translate independently without invalidating these tiles. Ordinary
    camera transitions share a fixed raster scale; the frame applies the camera
    once after compositing. Sheared groups retain their projected raster scale.
    """
    def __init__(self, data, textures, budget=256 * 1024 * 1024):
        import numpy as np
        from PIL import ImageColor
        self.data, self.budget = data, budget
        self.images, self.bytes = OrderedDict(), 0
        self.visible_ids = set()
        self.textures = {key: np.asarray(textures[key]) for key in ('arc', 'arc_highlight')}
        material = data['material']
        self.colors = [(np.array(ImageColor.getrgb(a), dtype=np.float32), np.array(ImageColor.getrgb(b), dtype=np.float32))
                       for a, b in material['arc_colors']]
        trace = np.array(ImageColor.getrgb(material['trace_color']), dtype=np.float32)
        self.trace_colors = trace, trace
        self.sections = {}
        scale = data['options']['height'] * .97 / data['window_ms']
        for event in data['events']:
            if event['kind'] not in ('arc', 'trace') or event['end'] <= event['time'] or not event.get('mesh_segments', 1):
                continue
            depth = data['groups'][event['group']]['depth']
            sections = []
            points = event.get('render_scroll_points', event['scroll_points'])
            for first, last in zip(points, points[1:]):
                pixels = abs((last[1] - first[1]) * depth * scale)
                if pixels < 1e-8:
                    sections = []
                    break
                count = max(1, math.ceil(pixels / 256))
                for index in range(count):
                    a, b = index / count, (index + 1) / count
                    sections.append((first[0] + (last[0] - first[0]) * a,
                                     first[0] + (last[0] - first[0]) * b,
                                     first[1] + (last[1] - first[1]) * a,
                                     first[1] + (last[1] - first[1]) * b))
            if sections:
                max_width = data['options']['width']
                too_wide = any(abs((part[3] - part[2]) * data['groups'][event['group']]['shear'] * scale)
                               + abs(event['x2'] - event['x']) * max_width > max_width * 7
                               for part in sections)
                if not too_wide:
                    self.sections[event['id']] = (sections, [part[1] for part in sections])

    def begin_frame(self, events):
        self.visible_ids = {event['id'] for event in events}
        self.trim()

    def trim(self, extra=0):
        if self.bytes + extra <= self.budget:
            return
        for key in list(self.images):
            if key[0] in self.visible_ids:
                continue
            old = self.images.pop(key)
            self.bytes -= old[0].width * old[0].height * 4
            if self.bytes + extra <= self.budget:
                break

    def _tile(self, event, index, section, width, active, phase=0):
        import numpy as np
        from PIL import Image
        key = event['id'], index, width, active, phase
        if key in self.images:
            result = self.images.pop(key)
            self.images[key] = result
            return result
        start, end, p1, p2 = section
        group = self.data['groups'][event['group']]
        scale = self.data['options']['height'] * .97 / self.data['window_ms']
        origin = 0 if abs(group['shear']) < 1e-12 else event['scroll_points'][0][1]
        ya, yb = -(p1 - origin) * group['depth'] * scale, -(p2 - origin) * group['depth'] * scale
        top, bottom = round(min(ya, yb)), round(max(ya, yb))
        if bottom <= top:
            return None
        row_y = np.arange(top, bottom, dtype=np.float32) + .5
        times = start + (row_y - ya) / (yb - ya) * (end - start)
        points = np.asarray(event['mesh_points'], dtype=np.float64)
        xs = np.interp(times, points[:, 0], points[:, 1])
        heights = np.interp(times, points[:, 0], points[:, 2])
        positions = p1 + (times - start) / (end - start) * (p2 - p1)
        centers = xs * width - group['shear'] * (positions - origin) * scale + phase
        half = width * (.15 if event['kind'] == 'trace' else .9) / 17
        left, right = math.floor(float(centers.min()) - half - 1), math.ceil(float(centers.max()) + half + 1)
        if right - left > self.data['options']['width'] * 8:
            return None
        columns = np.arange(left, right, dtype=np.float32) + .5
        u = np.abs(columns[None, :] - centers[:, None]) / half
        texture = self.textures['arc_highlight' if active else 'arc']
        tx = np.floor(np.minimum(1, u) * (texture.shape[1] - 1)).astype(np.int32)
        slots = np.clip(np.searchsorted(points[:, 0], times, side='right') - 1, 0, len(points) - 2)
        progress = (times - points[slots, 0]) / (points[slots + 1, 0] - points[slots, 0])
        ty = np.floor((1 - np.clip(progress, 0, 1)) * (texture.shape[0] - 1)).astype(np.int32)
        rgba = texture[ty[:, None], tx].copy()
        low, high = (self.trace_colors if event['kind'] == 'trace' else self.colors[event['color'] if 0 <= event['color'] <= 2 else 3])
        tint = low + (high - low) * np.clip(np.abs(heights), 0, 1)[:, None]
        rgba[:, :, :3] = np.floor(rgba[:, :, :3] * tint[:, None, :] / 255 + .5).astype(np.uint8)
        opacity = self.data['material']['arc_opacity'][event['kind']]
        # One-pixel coverage at the two ribbon edges, with straight-alpha RGB.
        coverage = np.clip((1 - u) * half + .5, 0, 1)
        rgba[:, :, 3] = np.floor(rgba[:, :, 3] * coverage * opacity + .5).astype(np.uint8)
        image = Image.fromarray(rgba, 'RGBA')
        result = image, left, top
        size = image.width * image.height * 4
        self.trim(size)
        self.images[key] = result
        self.bytes += size
        return result

    def draw(self, image, event, start, end, width, left, bottom, origin_now, clip, active, placement=None, sampler=None):
        entry = self.sections.get(event['id'])
        if entry is None:
            return False
        sections, ends = entry
        group = self.data['groups'][event['group']]
        scale = bottom / self.data['window_ms']
        p0 = 0 if abs(group['shear']) < 1e-12 else event['scroll_points'][0][1]
        dx = left + group['shear'] * (origin_now - p0) * scale
        dy = bottom + group['depth'] * (origin_now - p0) * scale
        if abs(dy-round(dy)) < 1e-8:
            dy = round(dy)
        first = bisect_right(ends, start)
        for index in range(first, len(sections)):
            section = sections[index]
            if section[0] >= end:
                break
            a, b = max(start, section[0]), min(end, section[1])
            if a >= b:
                continue
            pa = section[2] + (a - section[0]) / (section[1] - section[0]) * (section[3] - section[2])
            pb = section[2] + (b - section[0]) / (section[1] - section[0]) * (section[3] - section[2])
            ya, yb = -(pa - p0) * group['depth'] * scale, -(pb - p0) * group['depth'] * scale
            # Cull before rasterization, including group-angle shifts in X.
            if max(ya, yb) + dy <= clip[1] or min(ya, yb) + dy >= clip[3]:
                continue
            phase = dx - math.floor(dx) if abs(group['shear']) < 1e-12 else 0
            result = self._tile(event, index, section, width, active, phase)
            if result is None:
                continue
            tile, x, y = result
            x, y = x + dx - phase, y + dy
            x0, x1 = max(x, clip[0]), min(x + tile.width, clip[2])
            # Match the cached tile's raster grid at shared section boundaries.
            # Clipping to the unrounded geometry would cut away a row at some joins.
            y0 = max(y, round(min(ya, yb)) + dy, clip[1])
            y1 = min(y + tile.height, round(max(ya, yb)) + dy, clip[3])
            if x0 < x1 and y0 < y1:
                from rhythm_parser.render.topview.materials import blit
                blit(image, tile, (x, y, x+tile.width, y+tile.height), (x0, y0, x1, y1),
                     placement=placement, sampler=sampler, cache=True)
        return True


def crossing_layers(commands, project, height, tap_radius, viewport):
    arcs, taps, segments = {}, {}, []
    for event, start, end in commands:
        if event['kind'] == 'arctap':
            taps[event['id']] = event
        if event['kind'] not in ('arc', 'trace'):
            continue
        arcs[event['id']] = event
        samples = mesh_times(event, start, end)
        if len(samples) == 1:
            samples.append(end)
        for a, b in zip(samples, samples[1:]):
            pa, pb = project(event, a), project(event, b)
            if (max(pa[1], pb[1]) < -32 or min(pa[1], pb[1]) > viewport[1] + 32
                    or max(pa[0], pb[0]) < -64 or min(pa[0], pb[0]) > viewport[0] + 64):
                continue
            segments.append((event, a, b, pa, pb))
    crossings, seen = [], set()

    def record(a, b, ta, tb):
        key = (a['id'], b['id'], round(ta, 3), round(tb, 3))
        if key not in seen:
            seen.add(key)
            crossings.append((a, b, ta, tb, height(a, ta), height(b, tb)))

    if segments:
        buckets = defaultdict(lambda: ([], []))
        checked = set()
        for index, (event, start, end, a, b) in enumerate(segments):
            horizontal = abs(b[1] - a[1]) < 1e-9
            for gx in range(math.floor(min(a[0], b[0]) / 32), math.floor(max(a[0], b[0]) / 32) + 1):
                for gy in range(math.floor(min(a[1], b[1]) / 32), math.floor(max(a[1], b[1]) / 32) + 1):
                    bucket = buckets[gx, gy]
                    for other in (bucket[1] if horizontal else bucket[0] + bucket[1]):
                        prior, t0, t1, c, d = segments[other]
                        if prior['id'] == event['id']:
                            continue
                        if (other, index) in checked:
                            continue
                        checked.add((other, index))
                        rx, ry, sx, sy = b[0] - a[0], b[1] - a[1], d[0] - c[0], d[1] - c[1]
                        denominator = rx * sy - ry * sx
                        qx, qy = c[0] - a[0], c[1] - a[1]
                        if abs(denominator) < 1e-10:
                            # Collinear ribbons can exchange height while sharing
                            # an X position. Keep their local height constraints,
                            # rather than sorting a whole long Arc by its start.
                            rr, ss = rx * rx + ry * ry, sx * sx + sy * sy
                            if rr > 1e-12 and ss > 1e-12 and abs(qx * ry - qy * rx) < 1e-7:
                                u0, u1 = (qx * rx + qy * ry) / rr, ((d[0] - a[0]) * rx + (d[1] - a[1]) * ry) / rr
                                low, high = max(0, min(u0, u1)), min(1, max(u0, u1))
                                if low < high:
                                    u = (low + high) / 2
                                    v = ((a[0] + rx * u - c[0]) * sx + (a[1] + ry * u - c[1]) * sy) / ss
                                    record(event, prior, start + (end - start) * u, t0 + (t1 - t0) * v)
                            continue
                        u, v = (qx * sy - qy * sx) / denominator, (qx * ry - qy * rx) / denominator
                        if -1e-9 <= u <= 1 + 1e-9 and -1e-9 <= v <= 1 + 1e-9:
                            record(event, prior, start + (end - start) * u, t0 + (t1 - t0) * v)
                    bucket[0 if horizontal else 1].append(index)
        radius_examples = {event['kind']: event for event in arcs.values()}
        for tap in taps.values():
            px, py = project(tap, tap['time'])
            radius = max((tap_radius(tap, event) for event in radius_examples.values()), default=0)
            candidates = set()
            for gx in range(math.floor((px - radius) / 32), math.floor((px + radius) / 32) + 1):
                for gy in range(math.floor((py - 1) / 32), math.floor((py + 1) / 32) + 1):
                    bucket = buckets.get((gx, gy))
                    if bucket:
                        candidates.update(bucket[0])
                        candidates.update(bucket[1])
            for index in sorted(candidates):
                event, start, end, a, b = segments[index]
                if abs(b[1] - a[1]) < 1e-9:
                    if abs(py - a[1]) > 1:
                        continue
                    u = max(0, min(1, (px - a[0]) / (b[0] - a[0]))) if b[0] != a[0] else 0
                else:
                    u = (py - a[1]) / (b[1] - a[1])
                if 0 <= u <= 1 and abs(a[0] + (b[0] - a[0]) * u - px) <= tap_radius(tap, event):
                    record(event, tap, start + (end - start) * u, tap['time'])

    times = defaultdict(set)
    for a, b, ta, tb, _, _ in crossings:
        times[a['id']].add(ta)
        times[b['id']].add(tb)
    cuts = {}
    for key, values in times.items():
        ordered = sorted(values)
        cuts[key] = [(a + b) / 2 for a, b in zip(ordered, ordered[1:]) if b - a > .001]
    nodes, by_id = [], defaultdict(list)
    for event, start, end in commands:
        points = [start] + [t for t in cuts.get(event['id'], []) if start < t < end] + ([end] if end != start else [])
        for a, b in (list(zip(points, points[1:])) if len(points) > 1 else [(start, end)]):
            by_id[event['id']].append(len(nodes))
            nodes.append((event, a, b))
    edges, degree = [set() for _ in nodes], [0] * len(nodes)

    for indices in by_id.values():
        indices.sort(key=lambda index: nodes[index][1])
    node_starts = {key: [nodes[index][1] for index in indices] for key, indices in by_id.items()}

    def node_at(event, time):
        indices = by_id[event['id']]
        slot = bisect_right(node_starts[event['id']], time + 1e-6) - 1
        if slot >= 0:
            index = indices[slot]
            if nodes[index][1] - 1e-6 <= time <= nodes[index][2] + 1e-6:
                return index
        return None

    for a, b, ta, tb, ha, hb in crossings:
        ia, ib = node_at(a, ta), node_at(b, tb)
        if ia is None or ib is None:
            continue
        if abs(ha - hb) < .01 - 1e-12:
            if a['kind'] == 'arctap':
                ia, ib = ib, ia
            elif b['kind'] != 'arctap' and a['id'] > b['id']:
                ia, ib = ib, ia  # Normal, stable alpha compositing at equal height.
        elif ha > hb:
            ia, ib = ib, ia
        if ib not in edges[ia]:
            edges[ia].add(ib)
            degree[ib] += 1
    ready = [index for index, count in enumerate(degree) if not count]
    heapq.heapify(ready)
    result, remaining = [], set(range(len(nodes)))
    while remaining:
        if not ready:
            heapq.heappush(ready, min(remaining))
        index = heapq.heappop(ready)
        if index not in remaining:
            continue
        remaining.remove(index)
        result.append(nodes[index])
        for other in edges[index]:
            degree[other] -= 1
            if not degree[other]:
                heapq.heappush(ready, other)
    return result


def curve(a, b, t, kind):
    if kind == 'i':
        t = math.sin(math.pi * t / 2)
    elif kind == 'o':
        t = 1 - math.cos(math.pi * t / 2)
    elif kind == 'b':
        t = 3 * t * t - 2 * t * t * t
    return a + (b - a) * t


def arc_x(event, time):
    if event['end'] == event['time']:
        return (event['x'] + event['x2']) / 2
    t = max(0, min(1, (time - event['time']) / max(1, event['end'] - event['time'])))
    kind = event['curve']
    easing = 'i' if kind.startswith('si') else 'o' if kind.startswith('so') else kind
    return curve(event['x'], event['x2'], t, easing)


def arc_y(event, time):
    t = (max(0, min(1, (time - event['time']) / (event['end'] - event['time'])))
         if event['end'] != event['time'] else .5)
    shape = event['curve']
    easing = 'i' if len(shape) > 2 and shape.endswith('si') else 'o' if len(shape) > 2 and shape.endswith('so') else 'b' if shape == 'b' else 's'
    return curve(event['y'], event['y2'], t, easing)


def geometry(data, width, time):
    height = data['options']['height']
    state = state_at(data, time)
    ratio = state['camera']
    # Four-lane viewport H:W=5:3 stays centered in a six-lane H:W=4:3 video.
    viewport_width = width * (.8 + .2 * ratio) if data['has_six'] else width
    viewport_left = (width - viewport_width) / 2
    layout = data['material']['layout']
    border = layout['track_border_pixels']
    border_ratio = (border['left'] + border['right']) / layout['track_usable_width']
    four_width = (width * .8 if data['has_six'] else width) / (1 + border_ratio)
    six_width = width / (1.5 + border_ratio)
    normal_track_width = four_width + (six_width - four_width) * ratio
    extra_lane_width = normal_track_width / 4
    border_left_width = normal_track_width * border['left'] / layout['track_usable_width']
    border_right_width = normal_track_width * border['right'] / layout['track_usable_width']
    normal_left = (width - normal_track_width + border_left_width - border_right_width) / 2
    track_left = normal_left - extra_lane_width
    track_width = normal_track_width + 2 * extra_lane_width
    return dict(height=height, ratio=ratio, viewport_left=viewport_left, viewport_width=viewport_width,
                left=normal_left, width=normal_track_width, track_left=track_left, track_width=track_width,
                border_left_width=border_left_width, border_right_width=border_right_width,
                lane_ratio=state['lanes'], hidden=state['hidden'], top=0, bottom=height * .97)


def fill_arc_gaps(events, groups):
    """Bridge positive gaps of connected solid arcs without editing AFF events."""
    from rhythm_parser.games.arcaea.aff import connected_arc_pairs
    arcs = [event for event in events if event['kind'] == 'arc']
    raw = [dict(event, x=(event['x'] - .25) * 2,
                x2=(event['x2'] - .25) * 2) for event in arcs]
    next_id = max((event['id'] for event in events), default=-1) + 1
    bridges = []
    for tail_index, head_index in connected_arc_pairs(raw):
        tail, head = arcs[tail_index], arcs[head_index]
        if not 0 < head['time'] - tail['end'] <= 3:
            continue
        bridge = dict(tail, id=next_id, time=tail['end'], end=head['time'],
                      x=tail['x2'], x2=head['x'], y=tail['y2'], y2=head['y'],
                      curve='s', smoothness=1., render_head=False)
        bridge['scroll_points'] = event_points(bridge, groups[bridge['group']]['scroll'])
        bridges.append(bridge)
        next_id += 1
    events.extend(bridges)
    events.sort(key=lambda event: (event['time'], event['id']))


def _local_render_order(data, now, events=None, g=None, origins=None):
    """Select visible timing sections; split for layering only at actual crossings."""
    commands = []
    span = data['window_ms']
    hidden = g['hidden'] if g is not None else state_at(data, now)['hidden']
    for event in (data['events'] if events is None else events):
        if event['end'] <= now:
            continue
        group = data['groups'][event['group']]
        if event['group'] in hidden or abs(group['depth']) < 1e-8:
            continue
        origin = origins[event['group']] if origins is not None else position_at(group['scroll'], now)
        distances = [(point[1] - origin) * group['depth'] for point in event['scroll_points']]
        if min(distances) > span * 1.1 or max(distances) < -span * .1:
            continue
        kind = event['kind']
        if kind in ('arc', 'trace') and event['end'] > event['time']:
            points = event.get('render_scroll_points', event['scroll_points'])
            for first, last in zip(points, points[1:]):
                start, end = max(now, first[0]), last[0]
                if start >= end:
                    continue
                da = (mesh_point(event, start)[3] - origin) * group['depth']
                db = (last[1] - origin) * group['depth']
                if da == db:
                    if not -span * .1 <= da <= span * 1.1:
                        continue
                else:
                    lo, hi = sorted(((-span * .1 - da) / (db - da), (span * 1.1 - da) / (db - da)))
                    lo, hi = max(0, lo), min(1, hi)
                    if lo >= hi:
                        continue
                    duration = end - start
                    start, end = start + duration * lo, start + duration * hi
                commands.append(((1, mesh_point(event, (start + end) / 2)[2], 0, event['id']), event, start, end))
        else:
            ground = kind in ('tap', 'hold')
            height = event.get('y', 0)
            commands.append(((0 if ground else 1, 0 if ground else height, int(kind == 'arctap'), event['id']),
                             event, event['time'], event['end']))
    commands.sort(key=lambda item: item[0])
    return [(event, start, end) for _, event, start, end in commands]


def prepare_layer_plan(data):
    """Resolve static note-layer relationships once when all groups share a transform."""
    events = data['events']
    if not events:
        return None
    group_ids = {event['group'] for event in events}
    reference = data['groups'][next(iter(group_ids))]
    # Relative projected positions are invariant across frames when these maps match.
    # hidegroup only changes visibility, so it can still be applied during playback.
    if any(data['groups'][group_id]['scroll'] != reference['scroll']
           or abs(data['groups'][group_id]['shear'] - reference['shear']) > 1e-10
           or abs(data['groups'][group_id]['depth'] - reference['depth']) > 1e-10
           for group_id in group_ids):
        return None

    width = data['options']['width']
    g = geometry(data, width, 0)
    table = reference['scroll']
    positions = [point[1] for event in events for point in event['scroll_points']]
    origin = min(positions, default=0)
    scale_y = g['bottom'] / data['window_ms']

    def project(event, time):
        point = mesh_point(event, time) if event['kind'] in ('arc', 'trace') else None
        x_value = point[1] if point is not None else event['x']
        # Common group scroll/shear contributes only a shared translation at a
        # crossing, so omit it and keep the invariant chart-space coordinates.
        return g['left'] + x_value * g['width'], ((point[3] if point is not None else position_at(table, time)) - origin) * scale_y

    commands = []
    for event in events:
        if event['kind'] in ('arc', 'trace') and event['end'] > event['time']:
            points = event.get('render_scroll_points', event['scroll_points'])
            commands.extend((event, first[0], last[0]) for first, last in zip(points, points[1:]))
        else:
            commands.append((event, event['time'], event['end']))
    commands.sort(key=lambda command: (int(command[0]['kind'] not in ('tap', 'hold')),
                                      command[0].get('y', 0), int(command[0]['kind'] == 'arctap'), command[0]['id']))

    chart_height = max(64, (max(positions, default=origin) - origin) * scale_y + 64)
    ordered = crossing_layers(
        commands, project, lambda event, time: mesh_point(event, time)[2] if event['kind'] in ('arc', 'trace') else event.get('y', 0),
        lambda tap, arc: g['width'] * (.13125 * tap.get('scale', 1) + (.15 if arc['kind'] == 'trace' else .9) / 17),
        (width * 4, chart_height))
    by_id = defaultdict(list)
    for rank, (event, start, end) in enumerate(ordered):
        by_id[event['id']].append((rank, start, end))
    return by_id


def render_order(data, now, layer_plan=None, events=None, g=None, origins=None):
    commands = _local_render_order(data, now, events, g, origins)
    if layer_plan is not None:
        visible = defaultdict(list)
        events = {}
        for event, start, end in commands:
            key = event['id']
            events[key] = event
            visible[key].append((start, end))
        for key, ranges in visible.items():
            ranges.sort()
            merged = []
            for start, end in ranges:
                if merged and start <= merged[-1][1] + 1e-6:
                    merged[-1] = (merged[-1][0], max(merged[-1][1], end))
                else:
                    merged.append((start, end))
            visible[key] = merged
        ready = []
        for key, ranges in visible.items():
            for rank, start, end in layer_plan.get(key, ()):
                for low, high in ranges:
                    a, b = max(start, low), min(end, high)
                    if a <= b and (start != end or low - 1e-6 <= start <= high + 1e-6):
                        ready.append((rank, events[key], a, b))
        ready.sort(key=lambda item: item[0])
        return [(event, start, end) for _, event, start, end in ready]
    commands = [(event, max(now, start) if event['kind'] in ('arc', 'trace') else start, end)
                for event, start, end in commands]
    g = g if g is not None else geometry(data, data['options']['width'], now)
    origins = origins if origins is not None else [position_at(group['scroll'], now) for group in data['groups']]
    def project(event, time):
        group = data['groups'][event['group']]
        point = mesh_point(event, time) if event['kind'] in ('arc', 'trace') else None
        distance = ((point[3] if point is not None else position_at(group['scroll'], time)) - origins[event['group']]) / data['window_ms'] * g['bottom']
        x = point[1] if point is not None else (arc_x(event, time) if event['kind'] in ('arc', 'trace') else event['x'])
        return (g['left'] + x * g['width'] - group['shear'] * distance,
                g['bottom'] - group['depth'] * distance)
    def height(event, time):
        return mesh_point(event, time)[2] if event['kind'] in ('arc', 'trace') else event.get('y', 0)
    return crossing_layers(commands, project, height,
                           lambda tap, arc: g['width'] * (.13125 * tap.get('scale', 1) + (.15 if arc['kind'] == 'trace' else .9) / 17),
                           (data['options']['width'], g['bottom']))
