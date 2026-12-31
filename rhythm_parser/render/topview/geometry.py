from bisect import bisect_left, bisect_right
import math
import re
from rhythm_parser.games.arcaea.aff import connected_arc_pairs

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
    start, end = event['time'], event['end']
    points = [[start, position_at(table, start)]]
    if start == end:
        return points
    lo = bisect_right(table, [start, float('inf'), float('inf')])
    hi = bisect_left(table, [end])
    points.extend([table[index][0], table[index][2]] for index in range(lo, hi))
    points.append([end, position_at(table, end)])
    return points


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


def fill_arc_gaps(events, groups):
    """Bridge positive gaps of connected solid arcs without editing AFF events."""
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
