from rhythm_parser.files import atomic_write
import ast
import hashlib
import json
from fractions import Fraction
from pathlib import Path
from functools import lru_cache

def note_markers(value):
    value = str(value).strip()
    dashed = value.endswith('!')
    value = value[:-1] if dashed else value
    before, after = value.startswith('@'), value.endswith('@')
    if value.count('@') != int(before) + int(after) or (before and after):
        raise ValueError('倚音标记只能出现在时值的一侧')
    base = value.strip('@')
    if '!' in base or (base == '-' and (before or after)):
        raise ValueError('结束标记不能作为倚音')
    return base, 'after' if before else 'before' if after else None, dashed


def normalize_value(value):
    base, grace, dashed = note_markers(value)
    return ('@' if grace == 'after' else '') + convert_dotted(base) + ('@' if grace == 'before' else '') + ('!' if dashed else '')


def duration(value):
    value, _, _ = note_markers(value)
    if value == '-':
        return Fraction(0)
    dotted = value.endswith('.')
    number = Fraction(value[:-1] if dotted else value)
    if number <= 0:
        raise ValueError('音符时值必须大于 0')
    return Fraction(6 if dotted else 4) / number


def validate_value(value):
    base, _, _ = note_markers(value)
    if base == '-':
        raise ValueError('不能把普通音符改为结束标记')
    duration(value)
    return normalize_value(value)


def grace_groups(entries):
    """Return display owners without changing onset intervals or source identity."""
    owners = list(range(len(entries)))
    kinds = [note_markers(e['value'])[1] for e in entries]
    for i, kind in enumerate(kinds):
        if not kind:
            continue
        if not entries[i].get('visible', True):
            raise ValueError('隐藏音符不能设置倚音')
        step = -1 if kind == 'after' else 1
        j = i + step
        while True:
            if j < 0 or j >= len(entries) or not entries[j].get('visible', True) or note_markers(entries[j]['value'])[0] == '-':
                raise ValueError('倚音不能跨越隐藏或结束标记，且必须依附主音符')
            interval = entries[j if step == -1 else j-step]['value']
            if duration(interval) > Fraction(1, 4):
                raise ValueError('相邻倚音连接间隔不能超过十六分音符')
            if kinds[j] is None:
                owners[i] = j
                break
            if kinds[j] != kind:
                raise ValueError('不同方向倚音之间必须有主音符')
            j += step
    return owners


def own_entries(entries):
    """Recover each onset's duration before hidden intervals were merged."""
    result = [dict(entry) for entry in entries]
    for entry in result:
        entry['value'] = entry.pop('base_value', entry['value'])
    return result


def merge_hidden(entries):
    """Persist the displayed interval on the preceding visible onset."""
    result = own_entries(entries)
    grace_groups(result)
    previous = None
    for index, entry in enumerate(result):
        if entry.get('sentinel'):
            continue
        if entry.get('visible', True):
            previous = index
        elif previous is not None and duration(entry['value']) > 0:
            target = result[previous]
            target.setdefault('base_value', target['value'])
            total = duration(target['value']) + duration(entry['value'])
            _, kind, dashed = note_markers(target['value'])
            target['value'] = ('@' if kind == 'after' else '') + normalize_value(str(Fraction(4) / total)) + ('@' if kind == 'before' else '') + ('!' if dashed else '')
    return result


def entries_from_values(data):
    """Build validated rhythm records from an already parsed value list."""
    if not isinstance(data, list) or not data:
        raise ValueError('rhythm 必须是非空音符列表')
    result = []
    for index, entry in enumerate(data):
        if not isinstance(entry, str):
            raise ValueError('rhythm 音符必须是时值字符串')
        record = {'value': entry}
        raw = normalize_value(record.get('value', ''))
        record['visible'] = True
        record['value'] = raw
        if raw.rstrip('!') == '-':
            if index != len(data) - 1:
                raise ValueError('结束标记只能放在列表末尾')
        else:
            duration(record['value'])
        result.append(record)
    if result[-1]['value'].rstrip('!') != '-':
        raise ValueError('rhythm 缺少末尾结束标记 -')
    grace_groups(result)
    return result


def parse_entries(text):
    return entries_from_values(ast.literal_eval(text))


def read_entries(path):
    return parse_entries(Path(path).read_text(encoding='utf-8-sig'))


def revision(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def save_entries(path, entries):
    compact = [entry['value'] for entry in merge_hidden(entries)
               if entry.get('visible', True) and not entry.get('sentinel')]
    if not compact:
        raise ValueError('至少需要保留一个显示的音符')
    if entries[-1]['value'].rstrip('!') == '-' and not entries[-1].get('visible', True) and not entries[-1].get('sentinel'):
        compact[-1] = '-' + ('!' if compact[-1].endswith('!') else '')
    if compact[-1].rstrip('!') != '-':
        compact.append('-')
    entries_from_values(compact)
    text = json.dumps(compact, ensure_ascii=False)
    path = Path(path)
    atomic_write(path, text)


def stacked_beats(entries, start):
    current = Fraction(str(start))
    beats = []
    for entry in entries:
        beats.append(float(current))
        current += duration(entry.get('base_value', entry['value']))
    return beats


UNIT_PER_QUARTER = 16


UNIT_PER_WHOLE = 128


def tuplet_number(value):
    """Recognize odd tuplets only; powers of two are ordinary note values."""
    value = Fraction(str(value)) * 2
    if value.denominator != 1 or value <= 0:
        return 1
    number = value.numerator
    while number % 2 == 0:
        number //= 2
    return number


def convert_dotted(value):
    """Canonical note spelling: every positive even a/3 becomes (a/2)."""
    if not isinstance(value, str):
        return value
    if value.endswith('.'):
        equivalent = Fraction(value[:-1])*Fraction(2,3)
        return str(equivalent) if equivalent.denominator == 1 else value
    if '/' not in value:
        return value
    try:
        fraction = Fraction(value)
    except (ValueError, ZeroDivisionError):
        return value
    if fraction.denominator == 3 and fraction.numerator % 2 == 0:
        base = fraction.numerator // 2
        if base > 0:
            return f'{base}.'
    return value


def grid_note_values(beats, source):
    if beats is None or beats <= 0:
        return ()
    beats = Fraction(str(beats))
    return tuple((grid, convert_dotted(str(Fraction(grid, max(1, round(beats*grid/4))))))
                 for grid in ((48,128) if source == 'phi' else (192,)))


@lru_cache(maxsize=512)
def nearby_note_values(beats, milliseconds, source):
    """All values on automatic-analysis grids within 10 ms of the source gap."""
    if beats is None or milliseconds is None or beats <= 0 or milliseconds <= 0:
        return ()
    beats = Fraction(str(beats))
    whole = beats/4
    tolerance = whole*Fraction(10)/Fraction(str(milliseconds))
    if source == 'phi':
        # A single interval cannot establish a subdivided quintuplet/septuplet
        # phrase. Do not invent all multiples of 320/448 grids here.
        grids = {48,128}
    else:
        grids = {192}
    candidates = set()
    for value in (5,10,20,40,7,14,28,56):
        if abs(Fraction(1,value)-whole) <= tolerance:
            candidates.add(str(value))
    for grid in grids:
        grid = Fraction(grid)
        low = max(1, ((whole-tolerance)*grid).__ceil__())
        high = ((whole+tolerance)*grid).__floor__()
        for step in range(low, high+1):
            candidates.add(convert_dotted(str(grid/step)))
    if source == 'phi':
        for tick in (6,10):
            low = max(0, ((whole-tolerance)*128-tick).__floor__()//16)
            high = max(0, ((whole+tolerance)*128-tick).__floor__()//16)
            for extra in range(low,high+1):
                ticks = tick+16*extra
                if abs(Fraction(ticks,128)-whole) <= tolerance:
                    candidates.add(convert_dotted(str(Fraction(128,ticks))))
    return tuple(sorted(candidates,key=lambda v:(abs(duration(v)/4-whole), duration(v))))


def duration_metadata(timeline, start_ms, milliseconds, source, *, end_ms=None):
    if milliseconds is None:
        return {'duration_ms': None, 'duration_beats': None,
                'duration_grids': (), 'duration_choices': ()}
    end_ms = start_ms + milliseconds if end_ms is None else end_ms
    beats = timeline.beat_at_ms(end_ms)-timeline.beat_at_ms(start_ms)
    return {'duration_ms': milliseconds, 'duration_beats': float(beats),
            'duration_grids': grid_note_values(beats, source),
            'duration_choices': nearby_note_values(beats, milliseconds, source)}


def visible_source_duration(entries, index):
    """Measure to the next displayed onset, skipping hidden source notes."""
    entry = entries[index]
    start = entry.get('source_ms')
    fallback = entry.get('source_duration_ms')
    if start is None or not entry.get('visible', True):
        return fallback
    for following_index in range(index+1, len(entries)):
        following = entries[following_index]
        if following.get('visible', True) and following.get('source_ms') is not None:
            return max(0, following['source_ms']-start)
    return fallback


def visible_source_durations(entries):
    """Return visible-source durations with one reverse pass over entries."""
    result = [None] * len(entries)
    next_time = None
    for index in range(len(entries)-1, -1, -1):
        entry = entries[index]
        start = entry.get('source_ms')
        result[index] = entry.get('source_duration_ms')
        if start is None or not entry.get('visible', True) or entry.get('sentinel'):
            continue
        if next_time is not None:
            result[index] = max(0, next_time-start)
        next_time = start
    return result


def source_note_value(beats, source):
    """Use the actual source analyzer, including its quantization rules."""
    if beats is None or beats <= 0:
        return ''
    if source == 'arcaea':
        from rhythm_parser.games.arcaea.analysis import processed_fraction
        return display_value(processed_fraction(float(beats)/4))
    from rhythm_parser.games.phigros.analysis import analyze_segment
    ticks = (Fraction(str(beats))*32).limit_denominator(1000)
    return convert_dotted(analyze_segment([Fraction(0), ticks])[0])


def display_value(duration):
    """Use the same dotted notation in formal analysis and candidates."""
    return convert_dotted(str(duration))


