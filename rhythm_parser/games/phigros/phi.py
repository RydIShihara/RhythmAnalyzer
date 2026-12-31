from dataclasses import dataclass, replace
from fractions import Fraction
from functools import cached_property, lru_cache
from pathlib import Path
import json
import re
from decimal import Decimal, localcontext

@dataclass(frozen=True)
class NoteEvent:
    time_ms: Fraction
    kind: str
    marked: bool = False


@dataclass(frozen=True)
class Note:
    bpm: Fraction
    time: Fraction
    kind: str
    duration: Fraction = Fraction(0)
    state: str = 'active'

    @cached_property
    def coordinate(self):
        # Common exact clock across BPM groups; no milliseconds or rounding.
        return self.time / self.bpm


def processed_path(path):
    path = Path(path)
    return path.with_name(path.stem + 'p.phi') if path.suffix == '.json' else path


@lru_cache(maxsize=8192)
def native_number(value):
    value = Fraction(value)
    denominator = value.denominator
    for factor in (2, 5):
        while denominator % factor == 0:
            denominator //= factor
    if denominator != 1:
        return str(value)
    with localcontext() as context:
        context.prec = len(str(abs(value.numerator))) + len(str(value.denominator))*4 + 2
        text = format(Decimal(value.numerator)/Decimal(value.denominator), 'f')
    return text.rstrip('0').rstrip('.') if '.' in text else text


def read(path):
    path = processed_path(path)
    if not path.is_file():
        raise ValueError(f'请先处理 Phigros 谱面：缺少 {path.name}')
    cache = _chart_cache(path.resolve())
    stamp = path.stat()
    if cache.get('stamp') != (stamp.st_mtime_ns, stamp.st_size):
        cache.update(stamp=(stamp.st_mtime_ns, stamp.st_size), chart=_parse(path))
    main, notes = cache['chart']
    return main, list(notes)


@lru_cache(maxsize=8)
def _chart_cache(path):
    return {}


def _parse(path):
    notes, stack = [], []
    bpm, state = None, 'active'
    main = None
    for number, line in enumerate(path.read_text(encoding='utf-8-sig').splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        group = re.fullmatch(r'timinggroup\s*\(\s*(noinput|noinoput)?\s*\)\s*\{', line)
        if group:
            stack.append((bpm, state))
            state = ('hidden' if state == 'hidden' or group[1] == 'noinput' else
                     'dashed' if group[1] == 'noinoput' else state)
            bpm = None
        elif line == '};':
            if not stack:
                raise ValueError(f'{path}:{number}: 多余的组结束符')
            bpm, state = stack.pop()
        elif match := re.fullmatch(r'bpm\(([^)]+)\);', line):
            bpm = Fraction(match[1])
            if bpm <= 0:
                raise ValueError(f'{path}:{number}: BPM 必须大于0')
            if main is None:
                main = bpm
        elif match := re.fullmatch(r'(tap|drag|hold|flick)\(([^)]+)\);', line):
            args = [Fraction(value.strip()) for value in match[2].split(',')]
            if bpm is None or len(args) != (2 if match[1] == 'hold' else 1):
                raise ValueError(f'{path}:{number}: 音符参数错误或未定义BPM')
            duration = args[1] if len(args) == 2 else Fraction(0)
            if duration < 0:
                raise ValueError(f'{path}:{number}: hold时长不能为负数')
            notes.append(Note(bpm, args[0], match[1], duration, state))
        else:
            raise ValueError(f'{path}:{number}: 无法识别的处理谱语句')
    if stack or main is None:
        raise ValueError(f'{path}: 时间组未闭合或缺少BPM')
    return main, tuple(notes)


def write(path, main, notes):
    path = processed_path(path)
    lines, ordered = [], []
    bpms = [main] + sorted({n.bpm for n in notes} - {main})
    for bpm in bpms:
        outer = bpm != main
        indent = '    ' if outer else ''
        if outer:
            lines.append('timinggroup(){')
        lines.append(f'{indent}bpm({native_number(bpm)});')
        for state, attr in [('active', None), ('dashed', 'noinoput'), ('hidden', 'noinput')]:
            selected = sorted((n for n in notes if n.bpm == bpm and n.state == state),
                              key=lambda n: (n.time, n.kind, n.duration))
            if not selected:
                continue
            prefix = indent
            if attr:
                lines += [f'{indent}timinggroup({attr}){{', f'{indent}    bpm({native_number(bpm)});']
                prefix += '    '
            ordered.extend(selected)
            for n in selected:
                args = f'{native_number(n.time)},{native_number(n.duration)}' if n.kind == 'hold' else native_number(n.time)
                lines.append(f'{prefix}{n.kind}({args});')
            if attr:
                lines.append(indent + '};')
        if outer:
            lines.append('};')
    text = '\n'.join(lines)+'\n'
    from rhythm_parser.files import atomic_write
    atomic_write(path, text)
    stamp = path.stat()
    _chart_cache(path.resolve()).update(stamp=(stamp.st_mtime_ns, stamp.st_size), chart=(main, tuple(ordered)))


def import_json(path):
    data = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    lines = data.get('judgeLineList', [])
    if not lines:
        raise ValueError('Phi JSON 没有 judgeLineList')
    notes = []
    kinds = {1: 'tap', 2: 'drag', 3: 'hold', 4: 'flick'}
    for line in lines:
        bpm = Fraction(str(line['bpm']))
        if bpm <= 0:
            raise ValueError('判定线 BPM 必须大于0')
        for side in ('notesAbove', 'notesBelow'):
            for value in line.get(side, []):
                kind = kinds[int(value['type'])]
                notes.append(Note(bpm, Fraction(str(value['time'])), kind,
                                  Fraction(str(value.get('holdTime', 0))) if kind == 'hold' else Fraction(0),
                                  'hidden' if kind == 'drag' else 'active'))
    return Fraction(str(lines[0]['bpm'])), notes


def prepare(config):
    original = config.chart_dir / f'{config.chart}.json'
    target = processed_path(original)
    main, notes = import_json(original)
    starts = sorted({float(note.coordinate*1875)-config.offset for note in notes
                     if note.state != 'hidden'})
    timing_path = config.timing_path
    timing_text = (timing_path.read_text(encoding='utf-8-sig') if timing_path.exists() else
                   f'timing(0,{float(main)},4);\n')
    if starts:
        from rhythm_parser.chart.timing import set_timing_metadata
        timing_text = set_timing_metadata(timing_text, {'measure_start': str(round(starts[0]))})
    from rhythm_parser.files import atomic_write, file_transaction
    from rhythm_parser.runtime import check_cancelled
    check_cancelled()
    with file_transaction([target, timing_path]):
        write(target, main, notes)
        if not timing_path.exists() or timing_text != timing_path.read_text(encoding='utf-8-sig'):
            atomic_write(timing_path, timing_text)
        check_cancelled()
        from rhythm_parser.config import write as settings_write
        settings_write(config.chart_dir, {f'source_references_{config.chart}': None})
    print(f'已生成处理谱: {target}', flush=True)
    return target


def candidates(path):
    return candidates_from_notes(read(path)[1])


def candidates_from_notes(notes):
    groups = {}
    for note in notes:
        groups.setdefault(note.coordinate, []).append(note)
    result = []
    for coordinate, group in sorted(groups.items()):
        enabled = [n for n in group if n.state != 'hidden']
        dashed = (all(n.state == 'dashed' for n in enabled) if enabled else
                  all(n.kind == 'drag' for n in group))
        result.append(dict(id=f'phi:{coordinate}', time=float(coordinate*1875),
                           type='normal' if enabled else 'hidden', dashed=dashed,
                           category='原谱面音符' if enabled else '隐藏音符'))
    return result


def update_note_states(notes, coordinate, *, visible=None, dashed=None):
    coordinate = Fraction(coordinate)
    if not any(n.coordinate == coordinate for n in notes):
        raise ValueError('找不到处理谱中的音符')
    def update(note):
        if note.coordinate != coordinate:
            return note
        state = note.state
        if visible is False:
            state = 'hidden'
        elif visible is True and state == 'hidden':
            state = 'dashed' if note.kind == 'drag' else 'active'
        if dashed is not None and visible is not False:
            state = 'dashed' if dashed else 'active'
        return replace(note, state=state)
    return tuple(update(note) for note in notes)


def edit(path, coordinate, *, visible=None, dashed=None):
    main, notes = read(path)
    write(path, main, update_note_states(notes, coordinate, visible=visible, dashed=dashed))


def playback(path, offset=0):
    _, notes = read(path)
    kinds = {'tap': 'click', 'hold': 'click', 'drag': 'drag', 'flick': 'flick'}
    ordinary = [(n.coordinate, kinds[n.kind]) for n in notes if n.state == 'active']
    dashed = {}
    for note in notes:
        if note.state == 'dashed':
            dashed.setdefault(note.coordinate, kinds[note.kind])
    return sorted((float(time*1875)-offset, kind) for time, kind in ordinary+list(dashed.items()))


@dataclass
class PhiChart:
    bpm: Fraction
    notes: list[NoteEvent]


_CHART_CACHE = {}


def read_phi(path, offset_ms=0):
    """Adapt native processed notes to the existing timing/output clock."""
    path = Path(path)
    if not path.is_file():
        raise ValueError(f'请先处理 Phigros 谱面：缺少 {path.name}')
    stat = path.stat()
    key = (str(path.resolve()), stat.st_mtime_ns, stat.st_size, offset_ms)
    cached = _CHART_CACHE.get(key)
    if cached is not None:
        return cached
    bpm, notes = read(path)
    result = [NoteEvent(n.coordinate*1875-offset_ms, n.kind, n.state == 'dashed')
              for n in notes if n.state != 'hidden']
    chart = PhiChart(bpm, sorted(result, key=lambda note: note.time_ms))
    _CHART_CACHE.clear()
    _CHART_CACHE[key] = chart
    return chart


def analysis_times(chart):
    return sorted({note.time_ms for note in chart.notes})
