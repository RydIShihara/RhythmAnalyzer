from dataclasses import dataclass
from pathlib import Path
from bisect import bisect_left, bisect_right
from collections import defaultdict
import re
from rhythm_parser.config import read, write
import os
import math
from fractions import Fraction
from functools import lru_cache, cached_property
from types import MappingProxyType
from rhythm_parser.files import atomic_write
from rhythm_parser.chart.timing import match_time

_TOKEN = re.compile(r'//[^\r\n]*|timinggroup\s*\(([^)]*)\)\s*\{|\}\s*;?'
                    r'|(?:arc|hold)\s*\([^;]*?\)(?:\s*\[[^;]*?\])?\s*;'
                    r'|\(\s*-?\d+\s*,\s*[+-]?(?:\d+(?:\.\d*)?|\.\d+)\s*\)\s*;')


@dataclass
class Object:
    start: int
    end: int
    text: str
    state: str
    group: int | None

    @property
    def fields(self):
        return list(self._parsed_fields)

    @cached_property
    def _parsed_fields(self):
        return tuple(value.strip() for value in self.text.split('(', 1)[1].split(')', 1)[0].split(','))

    @property
    def kind(self):
        return 'arc' if self.text.startswith('arc') else 'hold' if self.text.startswith('hold') else 'tap'

    @cached_property
    def arctap_times(self):
        return tuple(int(value) for value in re.findall(r'arctap\s*\(\s*(-?\d+)\s*\)', self.text))

    @cached_property
    def _times(self):
        values = []
        if self.kind != 'arc' or self._parsed_fields[9] == 'false':
            values.append(int(self._parsed_fields[0]))
        values.extend(self.arctap_times)
        return tuple(values)

    @property
    def times(self):
        return list(self._times)


@dataclass(frozen=True)
class AffSnapshot:
    path: Path
    text: str
    offset: int
    objects: tuple
    groups: object

    @cached_property
    def note_times(self):
        values = []
        for obj in self.objects:
            if obj.state != 'hidden':
                values.extend((time, obj.state == 'dashed') for time in obj.times)
        return tuple(sorted(values))

    @cached_property
    def hit_counts(self):
        counts = {}
        first = None
        for time, _ in self.note_times:
            if first is None or time-first > 5:
                first = time
                counts[first] = 0
            counts[first] += 1
        return MappingProxyType(counts)

    @cached_property
    def unique_note_times(self):
        return tuple(self.hit_counts)

    @cached_property
    def hidden_candidates(self):
        return tuple(MappingProxyType(dict(id=f'aff:{index}:{time}', time=float(time), type='arc',
                                           category='被忽略的音符'))
                     for index, obj in enumerate(self.objects) if obj.state == 'hidden'
                     for time in obj.times)

    @cached_property
    def audio_times(self):
        taps, arcs, dashed_hits = [], [], []
        for obj in self.objects:
            if obj.state == 'hidden':
                continue
            object_taps, object_arcs = [], []
            if obj.kind != 'arc':
                object_taps.append(int(obj._parsed_fields[0])+self.offset)
            else:
                fields = obj._parsed_fields
                if fields[9] == 'false':
                    object_arcs.append(int(fields[0])+self.offset)
                object_arcs.extend(value+self.offset for value in obj.arctap_times)
            if obj.state == 'dashed':
                dashed_hits.extend((time, 'tap') for time in object_taps)
                dashed_hits.extend((time, 'arc') for time in object_arcs)
            else:
                taps.extend(object_taps)
                arcs.extend(object_arcs)
        previous = None
        for time, kind in sorted(dashed_hits, key=lambda hit: (hit[0], hit[1] != 'tap')):
            if previous is None or time-previous > 3:
                (taps if kind == 'tap' else arcs).append(time)
                previous = time
        return tuple(sorted(taps)), tuple(sorted(arcs)), self.offset


@lru_cache(maxsize=32)
def _snapshot_cached(path, mtime_ns, size):
    text = Path(path).read_text(encoding='utf-8-sig')
    match = re.search(r'AudioOffset:([-]?\d+)', text)
    objects, groups = parse(text)
    groups = MappingProxyType({key: tuple(value) for key, value in groups.items()})
    return AffSnapshot(Path(path), text, int(match[1]) if match else 0, tuple(objects), groups)


def snapshot(path):
    path = Path(path).resolve()
    stat = path.stat()
    return _snapshot_cached(str(path), stat.st_mtime_ns, stat.st_size)


def parse(text):
    objects, groups, stack = [], {}, []
    for token in _TOKEN.finditer(text):
        value = token.group()
        if value.startswith('//'):
            continue
        if token[1] is not None:
            attributes = set(filter(None, re.split(r'[_,\s]+', token[1].strip().lower())))
            inherited = groups[stack[-1]][2] if stack else 'active'
            state = ('hidden' if inherited == 'hidden' or 'noinput' in attributes else
                     'dashed' if 'noinoput' in attributes else inherited)
            managed = bool(attributes) and attributes <= {'noinput', 'noinoput'}
            groups[token.start()] = [token.start(), None, state, managed]
            stack.append(token.start())
        elif value.startswith('}'):
            if stack:
                groups[stack.pop()][1] = token.end()
        else:
            group = stack[-1] if stack else None
            state = groups[group][2] if group is not None else 'active'
            objects.append(Object(token.start(), token.end(), value, state, group))
    if stack:
        raise ValueError('AFF timinggroup 未闭合')
    return objects, groups


def without_noinput(text, parsed=None):
    """Discard complete source noinput scopes before any preprocessing."""
    _, groups = parse(text) if parsed is None else parsed
    spans = []
    for start, end, state, _ in groups.values():
        if state == 'hidden' and not any(left <= start < right for left, right in spans):
            spans.append((start, end))
    for start, end in reversed(spans):
        text = text[:start] + text[end:]
    return text


def _manual_bpm(path, text):
    value = read(Path(path).parent).get('base_bpm')
    if value is None:
        stem = Path(path).stem.removesuffix('p')
        if stem.isdigit() and (Path(path).parent / f'{stem}.aff').exists():
            value = chart_base_bpm(Path(path).parent, int(stem))
        else:
            match = re.search(r'\btiming\s*\([^,]+,([^,]+),', text)
            if match:
                value = match[1]
    bpm = format(validate_base_bpm(value), '.15g')
    return bpm + '.00' if '.' not in bpm and 'e' not in bpm.lower() else bpm


def _render(text, changes, *, base_bpm=None, parsed=None):
    objects, groups = parse(text) if parsed is None else parsed
    # Only our simple terminal groups are consolidated. Timinggroup timing and
    # transformation attributes elsewhere remain in their original scope.
    managed = {key for key, group in groups.items() if group[3] and group[1] is not None
               and not any(key < other < group[1] for other in groups)}
    edits = [(groups[key][0], groups[key][1], '') for key in managed]
    appended = {state: [] for state in ('active', 'hidden', 'dashed')}
    extra_timings = defaultdict(list)
    for key in sorted(managed):
        group = groups[key]
        for match in re.finditer(r'\btiming\s*\(\s*(-?\d+)\s*,[^;]*\)\s*;', text[group[0]:group[1]]):
            if int(match[1]) != 0 and match[0] not in extra_timings[group[2]]:
                extra_timings[group[2]].append(match[0])
    for obj in objects:
        change = changes.get(obj.start, (obj.text, obj.state))
        content, state = change[:2]
        if obj.group in managed:
            appended[state].append(content)
        elif state != obj.state:
            edits.append((obj.start, obj.end, ''))
            appended[state].append(content)
        elif content != obj.text:
            edits.append((obj.start, obj.end, content))
    for start, end, value in sorted(edits, reverse=True):
        text = text[:start] + value + text[end:]
    text = text.rstrip() + '\n'
    if appended['active']:
        text += '\n'.join(appended['active']) + '\n'
    for state, name in (('hidden', 'noinput'), ('dashed', 'noinoput')):
        if appended[state]:
            extra = extra_timings[state]
            timing = f'timing(0,{base_bpm},4.00);\n' + '\n'.join(extra) + ('\n' if extra else '')
            if base_bpm is None:
                raise ValueError('时间组缺少 Base BPM')
            text += f'timinggroup({name}){{\n' + timing + '\n'.join(appended[state]) + '\n};\n'
    return text


def _render_for(path, text, changes, parsed=None):
    return _render(text, changes, base_bpm=_manual_bpm(path, text), parsed=parsed)


def ensure_group_timings_text(text, base_bpm):
    """Return AFF text with exactly one leading zero timing per managed group."""
    _, groups = parse(text)
    targets = [group for group in groups.values() if group[2] in ('hidden', 'dashed')]
    if not targets:
        return text
    line = f'timing(0,{base_bpm},4.00);'
    changes = []
    for start, end, state, managed in targets:
        body = text.index('{', start)+1
        zeros = [match for match in re.finditer(r'\btiming\s*\(\s*0\s*,[^;]*\)\s*;', text[body:end])
                 if not any(body+match.start() > other and body+match.start() < group[1]
                            for other, group in groups.items() if start < other < end)]
        if zeros:
            changes.append((body+zeros[0].start(), body+zeros[0].end(), line))
            changes.extend((body+match.start(), body+match.end(), '') for match in zeros[1:])
        else:
            changes.append((body, body, '\n'+line))
    for start, end, value in sorted(changes, reverse=True):
        text = text[:start]+value+text[end:]
    return text


def _commit(path, text):
    path = Path(path)
    # Moving statements between groups must not leave their empty source rows.
    text = '\n'.join(line for line in text.splitlines() if line.strip()) + '\n'
    atomic_write(path, text)
    _snapshot_cached.cache_clear()


def set_visibility(path, visible_ms=(), hidden_ms=()):
    """Move objects in the requested +/-3ms windows, only during this edit.

    Existing noinput objects never supply additional hide windows: nearby
    playable objects remain playable until an explicit hide operation.
    """
    path = Path(path)
    data = snapshot(path)
    text, objects = data.text, data.objects
    changes = {}
    visible_ms, hidden_ms = sorted(visible_ms), sorted(hidden_ms)
    for obj in objects:
        if any(match_time(hidden_ms, time) is not None for time in obj.times):
            changes[obj.start] = (obj.text, 'hidden')
        elif obj.state == 'hidden' and any(match_time(visible_ms, time) is not None for time in obj.times):
            changes[obj.start] = (obj.text, 'active')
    if changes:
        _commit(path, _render_for(path, text, changes, (objects, data.groups)))


def set_dashed(path, time, dashed):
    path = Path(path)
    data = snapshot(path)
    text, objects = data.text, data.objects
    changes = {obj.start: (obj.text, 'dashed' if dashed else 'active') for obj in objects
               if obj.state != 'hidden' and any(abs(value-time) <= 3 for value in obj.times)}
    if changes:
        _commit(path, _render_for(path, text, changes, (objects, data.groups)))


def set_visibility_and_dashed(path, *, visible_ms=(), hidden_ms=(), dashed_ms=(), dashed=False):
    """Apply candidate visibility and solid/dashed state in one AFF rewrite."""
    path = Path(path)
    data = snapshot(path)
    text, objects = data.text, data.objects
    changes = {}
    visible_ms, hidden_ms = sorted(visible_ms), sorted(hidden_ms)
    for obj in objects:
        if any(match_time(hidden_ms, time) is not None for time in obj.times):
            changes[obj.start] = (obj.text, 'hidden')
        elif obj.state == 'hidden' and any(match_time(visible_ms, time) is not None for time in obj.times):
            changes[obj.start] = (obj.text, 'active')
    for obj in objects:
        state = changes.get(obj.start, (obj.text, obj.state))[1]
        if state != 'hidden' and any(abs(value-time) <= 3 for value in obj.times for time in dashed_ms):
            changes[obj.start] = (obj.text, 'dashed' if dashed else 'active')
    if changes:
        _commit(path, _render_for(path, text, changes, (objects, data.groups)))


def hidden_candidates(path):
    return [dict(item) for item in snapshot(path).hidden_candidates]


DEFAULT_ARC_FRAGMENT_MS = 100


def validate_base_bpm(value):
    value = float(value)
    if not math.isfinite(value) or value <= 0:
        raise ValueError('Base BPM 必须为正数')
    return value


def chart_base_bpm(directory, chart):
    key = 'base_bpm'
    saved = read(directory).get(key)
    if saved is not None:
        return validate_base_bpm(saved)
    data = snapshot(directory / f'{chart}.aff')
    text = without_noinput(data.text, (data.objects, data.groups))
    match = re.search(r'\btiming\([^,]+,([^,]+),', text)
    if not match:
        raise ValueError('谱面没有 timing，无法确定 Base BPM')
    value = validate_base_bpm(match[1])
    write(directory, {key: format(value, '.15g')})
    return value


def fragment_mode(value):
    value = str(value)
    if value not in ('default', 'disable', '16', '12', '8'):
        raise ValueError('请选择默认、不过滤、16分、12分或8分')
    return value


def fragment_ms(mode, base_bpm):
    mode = fragment_mode(mode)
    if mode == 'default':
        return DEFAULT_ARC_FRAGMENT_MS
    if mode == 'disable':
        return 0
    return math.ceil(Fraction(240000, int(mode)) / Fraction(str(validate_base_bpm(base_bpm)))) + 1


def fragmented_heads(arcs, threshold):
    """Keep the original same-color, 4ms minimum rule; expose only its upper bound."""
    starts = defaultdict(list)
    for start, end, color, trace, *_ in arcs:
        if not trace and abs(end-start) > 3:
            starts[color].append(start)
    for times in starts.values():
        times.sort()
    return {index for index, (start, _, color, trace, *_) in enumerate(arcs)
            if not trace and threshold >= 4
            and bisect_left(starts[color], start-threshold) < bisect_right(starts[color], start-4)}


def filter_extracted_timings(lines, chart_end):
    """Discard visual tempo spikes when first extracting the analysis tempo map."""
    by_time = {}
    for line in lines:
        match = re.match(r'timing\(([-+]?\d+),([^,]+),', line)
        if match:
            by_time[int(match[1])] = (Fraction(match[2]), line)
    timings = sorted(by_time.items())
    spans = []
    totals = defaultdict(Fraction)
    for index, (time, (bpm, line)) in enumerate(timings):
        end = timings[index + 1][0] if index + 1 < len(timings) else chart_end
        duration = max(0, end - time)
        spans.append((time, bpm, duration, line))
        if 50 <= bpm <= 500:
            totals[bpm] += duration
    if not totals:
        raise ValueError('没有 BPM 在 50 到 500 之间的 timing，无法提取节奏时间轴')
    base_bpm = max(totals, key=totals.get)
    minimum = Fraction(15000, 1) / base_bpm
    retained = [(time, line) for time, bpm, duration, line in spans
                if 50 <= bpm <= 500 and duration >= minimum]
    if not retained:
        raise ValueError('过滤后没有持续时间达到 base BPM 十六分音符的 timing')
    # The first retained tempo also covers the discarded leading segments.
    retained[0] = (retained[0][0], re.sub(r'^(timing\()[-+]?\d+',
                                      lambda match: match[1] + str(timings[0][0]),
                                      retained[0][1]))
    print(f'Base BPM: {base_bpm}; minimum timing: {float(minimum):.3f} ms; '
          f'kept {len(retained)}/{len(timings)} timings')
    return [line for _, line in retained]


def refilter_fragments(config):
    """Filter current visible Arc heads without rebuilding existing groups."""
    path = config.aff_path
    text = path.read_text(encoding='utf-8-sig')
    objects, groups = parse(text)
    arcs = [obj for obj in objects if obj.kind == 'arc' and obj.state != 'hidden']
    values = [[int(obj.fields[0]), int(obj.fields[1]), int(obj.fields[7]), obj.fields[9] == 'true'] for obj in arcs]
    base_bpm = chart_base_bpm(config.chart_dir, config.chart)
    threshold = fragment_ms(read(config.chart_dir).get(f'arc_fragment_{config.chart}', 'default'), base_bpm)
    ignored = [arcs[index] for index in sorted(fragmented_heads(values, threshold))]
    if not ignored:
        print(f'重新过滤碎蛇：阈值 {threshold} ms，没有新增忽略对象。')
        return path
    # Existing noinput scopes remain byte-for-byte unchanged. Only newly
    # filtered objects are removed and appended in a separate noinput scope.
    for obj in reversed(ignored):
        text = text[:obj.start]+text[obj.end:]
    bpm = _manual_bpm(path, text)
    text = text.rstrip()+f'\ntiminggroup(noinput){{\ntiming(0,{bpm},4.00);\n'+'\n'.join(obj.text for obj in ignored)+'\n};\n'
    from rhythm_parser.runtime import check_cancelled
    check_cancelled()
    _commit(path, text)
    print(f'重新过滤碎蛇：阈值 {threshold} ms，新增忽略 {len(ignored)} 条 Arc。')
    return path


def prepare(config, *, mode=None):
    """Preprocess the selected chart into its own <chart>p.aff."""
    chart = config.chart
    input_aff_path = config.chart_dir / f'{chart}.aff'

    output_aff_path = config.aff_path
    timing_file_path = config.timing_path

    mode = mode or os.environ.get('RHYTHM_PREPARE_MODE', 'reset')
    if mode not in ('reset', 'refilter'):
        raise ValueError('请选择从原谱重新处理或只重新过滤碎蛇')
    if mode == 'refilter':
        if not output_aff_path.is_file():
            raise ValueError('重新过滤碎蛇需要已有处理谱面')
        return refilter_fragments(config)

    arc_pattern = re.compile(r"arc\((\d+),(\d+),([^,]+),([^,]+),[^,]+,([^,]+),([^,]+),(\d),.*?,(true|false)(?:,.*?)?\);")
    source_snapshot = snapshot(input_aff_path)
    lines = without_noinput(source_snapshot.text,
                            (source_snapshot.objects, source_snapshot.groups)).splitlines(keepends=True)

    arc_lines = []
    timing_lines = []
    processed_lines = []
    modified_count = 0
    base_bpm = chart_base_bpm(config.chart_dir, chart)
    threshold = fragment_ms(read(config.chart_dir).get(f'arc_fragment_{chart}', 'default'), base_bpm)
    inside_timing_group = False
    for line in lines:
        line = line.strip(' ')
        if line.startswith('timinggroup('):
            inside_timing_group = True
        elif line.startswith('}') and inside_timing_group:
            inside_timing_group = False
        elif line.startswith('timing(') and not inside_timing_group:
            timing_lines.append(line)

        arc_match = arc_pattern.search(line)
        if arc_match:
            start_time, end_time, x, x2, y, y2, color, trace = arc_match.groups()
            start_time, end_time, color = int(start_time), int(end_time), int(color)
            trace = trace == 'true'
            processed_lines.append(len(arc_lines))
            arc_lines.append([start_time, end_time, color, trace, line,
                              dict(time=start_time, end=end_time, color=color,
                                   x=float(x), x2=float(x2), y=float(y), y2=float(y2))])
        else:
            processed_lines.append(line)

    solid_indices = [index for index, arc in enumerate(arc_lines) if not arc[3]]
    connected_heads = {
        solid_indices[head]
        for tail, head in connected_arc_pairs([arc_lines[index][5] for index in solid_indices])
    }
    processed_arcs = []
    ignored_arcs = []
    fragments = fragmented_heads(arc_lines, threshold)
    for index, (start_time, end_time, color, trace, line, _) in enumerate(arc_lines):
        if trace:
            processed_arcs.append(line)
        else:
            modify_trace = index in connected_heads or index in fragments
            if modify_trace:
                processed_arcs.append('')
                ignored_arcs.append(line.rstrip())
                modified_count += 1
            else:
                processed_arcs.append(line)

    # Keep arcs in their original timinggroup instead of moving them after its braces.
    processed_lines = [processed_arcs[line] if isinstance(line, int) else line
                       for line in processed_lines]

    if not timing_file_path.exists():
        times, _ = note_times(input_aff_path)
        ends = [int(match[2]) for line in lines
                for match in re.finditer(r'(?:hold|arc)\((\d+),(\d+),', line)]
        chart_end = max([time for time, _ in times] + ends, default=0)
        timing_text = ''.join(filter_extracted_timings(timing_lines, chart_end))
    else:
        timing_text = timing_file_path.read_text(encoding='utf-8-sig')

    output_text = '\n'.join(line for line in ''.join(processed_lines).splitlines()
                             if line.strip()) + '\n'
    if ignored_arcs:
        output_text += 'timinggroup(noinput){\n' + '\n'.join(ignored_arcs) + '\n};\n'
    output_text = ensure_group_timings_text(output_text, _manual_bpm(output_aff_path, output_text))
    output_text = '\n'.join(line for line in output_text.splitlines() if line.strip()) + '\n'
    objects, _ = parse(output_text)
    times = sorted(time for obj in objects if obj.state != 'hidden' for time in obj.times)
    if times:
        from rhythm_parser.chart.timing import set_timing_metadata
        timing_text = set_timing_metadata(timing_text, {'measure_start': str(int(times[0]))})
    from rhythm_parser.files import file_transaction
    from rhythm_parser.runtime import check_cancelled
    check_cancelled()
    with file_transaction([output_aff_path, timing_file_path]):
        atomic_write(output_aff_path, output_text)
        if not timing_file_path.exists() or timing_text != timing_file_path.read_text(encoding='utf-8-sig'):
            atomic_write(timing_file_path, timing_text)
    _snapshot_cached.cache_clear()

    count = sum(line.count('false') for line in lines)
    print(f'Total arc lines with trace false: {count}')
    print(f'Total arcs moved to noinput: {modified_count}')
    print(f'碎蛇过滤阈值: {threshold} ms；命中 {len(fragments)} 条，连接规则单独生效。')
    return output_aff_path


def note_times(path):
    """Read tap/hold/arc/arctap times the way 2.py always did."""
    data = snapshot(path)
    return [[time, marked] for time, marked in data.note_times], data.offset


def unique_note_times(path):
    return snapshot(path).unique_note_times


def audio_times(path):
    """Tap/hold and arc/arctap times used by the original hit-sound mixer."""
    data = snapshot(path)
    taps, arcs, offset = data.audio_times
    return list(taps), list(arcs), offset


def is_various_sized_arctap(arc):
    """Arcade-plus's gray, solid, zero-duration ArcTap special case."""
    return (arc['color'] == 3 and arc['time'] == arc['end']
            and arc['y'] == arc['y2'] and not arc.get('trace', False))


def connected_arc_pairs(arcs):
    """Yield (tail index, head index) for same-color solid arcs.

    Callers decide which arcs participate (for example, noinput highlighting).
    X uses raw AFF coordinates, not the normalized renderer coordinates.
    """
    heads = defaultdict(list)
    for index, arc in enumerate(arcs):
        if is_various_sized_arctap(arc):
            continue
        heads[(arc['color'], arc['y'])].append((arc['time'], index))
    for entries in heads.values():
        entries.sort()
    for index, arc in enumerate(arcs):
        if is_various_sized_arctap(arc):
            continue
        entries = heads.get((arc['color'], arc['y2']), [])
        lower = bisect_left(entries, (arc['end'] - 3, -1))
        upper = bisect_right(entries, (arc['end'] + 3, len(arcs)))
        for _, other in entries[lower:upper]:
            if other == index:
                continue
            distance = abs(arc['x2'] - arcs[other]['x'])
            if distance <= .1 or math.isclose(distance, .1, rel_tol=0, abs_tol=1e-12):
                yield index, other
