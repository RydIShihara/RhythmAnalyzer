"""Per-difficulty processing and edits. maidata.txt is always read-only."""
from dataclasses import fields
from functools import lru_cache
from hashlib import sha256
import json

from rhythm_parser.chart.timing import parse_timing_text, read_timing
from rhythm_parser.files import atomic_write, file_transaction
from rhythm_parser.runtime import check_cancelled
from . import simai
from .sweeps import mark_sweep_starts


def _timing(first, timeline, first_hit):
    # &first is in seconds. The original music, including its initial rest, starts at 0.
    lines = [f'measure_start={round(first*1000)}', f'note_start={round(first_hit)}', 'offset=0']
    last = None
    for clock, bpm in timeline.items():
        if bpm == last:
            continue
        # Timing rows support fractional milliseconds, unlike the integer origin fields.
        stamp = f'{float((first + clock)*1000):.6f}'.rstrip('0').rstrip('.')
        lines.append(f'timing({stamp},{float(bpm):.12g},4);')
        last = bpm
    return '\n'.join(lines) + '\n'


def _encode(group, first, chart):
    # Keep the original members, storing a separate onset only for staggered hits.
    notes = []
    for note in group['notes']:
        item = {f.name: value for f in fields(note) if (value := getattr(note, f.name))}
        if note.time_sec == float(group['time']):
            item.pop('time_sec', None)
        notes.append(item)
    event = dict(id=f"mai:{chart}:{group['beat']}", beat=str(group['beat']),
                 time=float((first + group['time'])*1000), notes=notes)
    if group['is_sweep_start']:
        event['sweep'] = True
    return event


def presses(event):
    return [n for n in event['notes'] if n['note_type'] != 'slide']


def ring(event):
    keys = presses(event)
    return (int(len(keys) > 1) | (4 if any(n.get('is_break') for n in keys) else 0)
            | (8 if keys and all(n.get('is_ex') or n['note_type'].startswith('touch') for n in keys) else 0)
            | (16 if event.get('sweep') else 0))


def _save(path, data):
    atomic_write(path, json.dumps(data, ensure_ascii=False, separators=(',', ':'), allow_nan=False))


def _source(data, chart):
    # Changing another difficulty must not invalidate this one.
    values = [data.get(k, '') for k in ('first', 'wholebpm', f'inote_{chart}')]
    return sha256(json.dumps(values, ensure_ascii=False).encode()).hexdigest()


def prepare(config):
    data = simai.fields(config.original_path.read_text(encoding='utf-8-sig'))
    first, timeline, groups = simai.parse(data, config.chart)
    check_cancelled()
    mark_sweep_starts(groups)
    events = [_encode(group, first, config.chart) for group in groups]
    timing = _timing(first, timeline, events[0]['time'])
    parse_timing_text(timing)
    path = config.timing_path
    replace_timing = not path.exists()
    if not replace_timing and config.processed_path.is_file():
        # Never discard a manually edited timing when only reprocessing the source.
        try:
            previous = json.loads(config.processed_path.read_text(encoding='utf-8'))
        except ValueError:
            previous = {}
        replace_timing = isinstance(previous, dict) and read_timing(path).text == previous.get('timing')
    check_cancelled()
    with file_transaction([config.processed_path, path]):
        _save(config.processed_path, dict(version=1, chart=config.chart, source=_source(data, config.chart),
                                         first=float(first),
                                         timing=timing, events=events))
        if replace_timing:
            atomic_write(path, timing)
    print(f'舞萌 {config.chart} · {len(events)} 个节奏点，{len(timeline)} 个速度位置')


@lru_cache(maxsize=8)
def _read(path, stamp):
    data = json.loads(path.read_text(encoding='utf-8'))
    if (not isinstance(data, dict) or data.get('version') != 1 or not data.get('events')
            or path.name != f"{data.get('chart')}p.mai"):
        raise ValueError('舞萌处理谱无效，请重新处理谱面')
    original = simai.fields(path.with_name('maidata.txt').read_text(encoding='utf-8-sig'))
    if _source(original, data['chart']) != data.get('source'):
        raise ValueError('舞萌原谱已更新，请从原谱重建')
    return data


def read(path):
    """Read-only snapshot. All writes use atomic replacement and copy on edit."""
    stamps = (p.stat() for p in (path, path.with_name('maidata.txt')))
    return _read(path, tuple((s.st_mtime_ns, s.st_size, s.st_ino) for s in stamps))


def candidates(path):
    return [dict(id=e['id'], time=e['time'], type='hidden' if e.get('hidden') else 'normal',
                 dashed=e.get('dashed', False), category='舞萌 · ' + '/'.join(
                     n['key'] for n in presses(e)))
            for e in read(path)['events']]


def edit(path, changes):
    data = read(path)
    events = []
    matched = set()
    for e in data['events']:
        key = e['id']
        if key in changes:
            e = {**e, **changes[key]}
            matched.add(key)
        events.append(e)
    if matched != changes.keys() or all(e.get('hidden') for e in events):
        raise ValueError('舞萌音符来源已改变或没有可见音符，请刷新预览')
    _save(path, {**data, 'events': events})


def playback(path, offset=0):
    """One existing click per physical onset. A slide path is not a second button."""
    return [(e['time']-offset, 'click') for e in read(path)['events']
            if not e.get('hidden') and presses(e)]
