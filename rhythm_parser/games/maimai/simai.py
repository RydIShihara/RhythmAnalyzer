"""Simai fields and note timing. Beats are quarters and time is relative to &first."""
from dataclasses import dataclass
from fractions import Fraction
from functools import lru_cache
from pathlib import Path
import re


LEVELS = {1: 'EASY', 2: 'BASIC', 3: 'ADVANCED', 4: 'EXPERT', 5: 'MASTER',
          6: 'Re:MASTER', 7: 'UTAGE'}
_FIELDS = re.compile(r'^[ \t]*&(\w+)[ \t]*=', re.M)
_TOKEN = re.compile(r'\(([^()]*)\)|\{([^{}]*)\}|,|[^\s,(){}]+')
_HEAD = re.compile(r'(?P<key>[1-8]|C[12]?|[ABDE][1-8])(?P<flags>[hxfb$@?!]*)'
                   r'(?:\[(?P<hold>[^]]+)\](?P<tail>[bxf]*))?')
_SEGMENT = re.compile(r'(?P<path>V[1-8]{2}|(?:pp|qq|[-<>^pqszvw])[1-8])'
                      r'(?P<before>b?)(?:\[(?P<length>[^]]+)\](?P<after>b?))?')


def fields(content):
    """Keep newlines in inote, including when it is the last field in the file."""
    content = content.lstrip('\ufeff')
    matches = list(_FIELDS.finditer(content))
    result = {}
    for i, match in enumerate(matches):
        end = matches[i+1].start() if i+1 < len(matches) else len(content)
        name = match[1].lower()
        value = content[match.end():end].strip()
        if name.startswith('inote_'):
            value = re.sub(r'\|\|[^\n]*', '', value).strip()
        else:
            value = value.partition('\n')[0].strip()
        result[name] = value
    return result


def slots(data):
    # Editors may emit empty difficulties with only a tempo, rests and the E terminator.
    charts = []
    for n in LEVELS:
        notes = re.sub(r'\([^()]*\)|\{[^{}]*\}', '', data.get(f'inote_{n}', ''))
        if re.search(r'[1-8C]', notes):
            charts.append(n)
    return charts


def kind(data, folder=''):
    if data.get('genreid') == '107' or data.get('genre') == '宴会場' or '[宴]' in folder:
        return '宴'
    code = data.get('shortid', '')
    if code.isdecimal() and len(code) <= 6 and 0 < int(code) < 20000:
        return 'DX' if int(code) >= 10000 else 'SD'
    if '[dx]' in (folder + data.get('title', '')).lower():
        return 'DX'
    return 'DX' if any(re.search(r'[ABDCE][1-8]|C|[1-8]b?x', data[f'inote_{n}'])
                       for n in slots(data)) else 'SD'


def label(n, charts, mode):
    if mode == '宴':
        if n in (5, 6) and 5 in charts and 6 in charts:
            return '左侧' if n == 5 else '右侧'
        return '宴谱'
    return LEVELS[n]


@lru_cache(maxsize=4096)
def _summary(path, stamp):
    data = fields(path.read_text(encoding='utf-8-sig'))
    charts = slots(data)
    mode = kind(data, path.parent.name)
    return {n: (label(n, charts, mode) + '  ' + data.get(f'lv_{n}', '')).strip()
            for n in charts}


def summary(directory):
    path = Path(directory) / 'maidata.txt'
    try:
        stat = path.stat()
        return _summary(path, (stat.st_mtime_ns, stat.st_size))
    except (OSError, UnicodeError):
        return {}


def number(raw):
    raw = str(raw).strip()
    if not re.fullmatch(r'[+-]?(?:\d{1,12}(?:\.\d{0,18})?|\.\d{1,18})', raw):
        raise ValueError(f'Simai 数值无效：{raw[:40]}')
    return Fraction(raw)


def positive(raw):
    value = number(raw)
    if value <= 0:
        raise ValueError('Simai 的 BPM 和分拍必须为正数')
    return value


def length(spec, bpm):
    """A bracket component is [localBPM#]division:count or a duration in seconds."""
    prefix, sep, part = spec.partition('#')
    if sep and prefix:
        bpm = positive(prefix)
    value = part if sep else spec
    division, colon, count = value.partition(':')
    seconds = 240 * number(count) / (positive(division) * bpm) if colon else number(value)
    if seconds < 0:
        raise ValueError('Simai 时长不能为负数')
    return seconds, bpm


def slide_duration(spec, bpm):
    wait, split, travel = spec.partition('##')
    if split:
        return length(wait, bpm)[0], length(travel, bpm)[0]
    moving, local = length(spec, bpm)
    return 60 / local, moving


@dataclass(slots=True)
class Note:
    note_type: str
    key: str
    time_sec: float
    duration_sec: float = 0.0
    is_break: bool = False
    is_ex: bool = False
    is_star: bool = False
    wait: float = 0.0
    path: str = ''
    firework: bool = False

    @property
    def button(self):
        return int(self.key) if self.key.isdigit() else 0


def _slide(text, pos, bpm, key, time):
    start = pos
    wait = None
    travel = Fraction(0)
    marked = False
    while segment := _SEGMENT.match(text, pos):
        pos = segment.end()
        marked |= bool(segment['before'] or segment['after'])
        if segment['length']:
            delay, duration = slide_duration(segment['length'], bpm)
            if wait is None:
                wait = delay
            travel += duration
    if wait is None:
        raise ValueError(f'滑条缺少路径或时长：{text[:60]}')
    return pos, Note('slide', key, time, float(wait + travel), marked,
                     wait=float(wait), path=text[start:pos])


def _notes(token, bpm, clock, beat):
    """An EACH can contain real key presses and several paths with the same head."""
    pos, micro = 0, 0
    while pos < len(token):
        if token[pos] in '/`':
            micro = 0 if token[pos] == '/' else micro + 1
            pos += 1
            continue
        head = _HEAD.match(token, pos)
        if not head:
            raise ValueError(f'无法识别 Simai 音符：{token[pos:pos+60]}')
        key = head['key']
        flags = head['flags'] + (head['tail'] or '')
        pos = head.end()
        time = clock + Fraction(micro, 1000)
        at = beat + Fraction(micro, 60000)*bpm
        touch = not key.isdigit()
        hold = 'h' in flags
        duration = Fraction(0)
        if hold:
            duration, local = length(head['hold'] or '0', bpm)
            duration = duration or 240 / (1280 * local)
        elif head['hold']:
            raise ValueError(f'普通音符不能直接指定时长：{token[:60]}')
        slides = []
        if not touch and pos < len(token) and token[pos] in '-<>^pqszvVw':
            while True:
                pos, slide = _slide(token, pos, bpm, key, float(time))
                slides.append(slide)
                if not token.startswith('*', pos):
                    break
                pos += 1
        if hold or not (slides and ('?' in flags or '!' in flags)):
            kind = ('touch_hold' if hold else 'touch') if touch else ('hold' if hold else 'tap')
            yield time, at, Note(kind, key, float(time), float(duration), 'b' in flags,
                                'x' in flags, '$' in flags or bool(slides and '@' not in flags),
                                firework='f' in flags)
        for slide in slides:
            yield time, at, slide


def parse(data, chart):
    """Accumulate exact beat and second coordinates. BPM changes never consume a step."""
    text = data.get(f'inote_{chart}', '')
    if not text:
        raise ValueError(f'maidata.txt 缺少 &inote_{chart}')
    bpm = positive(data.get('wholebpm') or '120')
    first = number(data.get('first') or '0')
    timeline = {Fraction(0): bpm}
    step = Fraction(1)
    seconds = None
    beat = clock = Fraction(0)
    notes = []
    pos = 0
    for match in _TOKEN.finditer(text):
        if text[pos:match.start()].strip():
            raise ValueError(f'无效的 BPM 或分拍：{text[pos:pos+40]}')
        pos = match.end()
        token = match[0]
        if token == 'E':
            break
        if match[1] is not None:
            bpm = positive(match[1])
            timeline[clock] = bpm
        elif match[2] is not None:
            div = match[2].strip()
            if div.startswith('#'):
                seconds = positive(div[1:])
            else:
                seconds = None
                step = 4 / positive(div)
        elif token == ',':
            clock += seconds if seconds is not None else step*60/bpm
            beat += seconds*bpm/60 if seconds is not None else step
        else:
            notes.extend(_notes(token, bpm, clock, beat))
    else:
        if text[pos:].strip():
            raise ValueError('谱面末尾有未闭合的 BPM 或分拍')
    if not notes:
        raise ValueError(f'&inote_{chart} 没有可用音符')
    groups = []
    for time, at, note in sorted(notes, key=lambda n: (n[0], n[2].button)):
        # Compare with the first note, never chain 5 ms gaps together.
        if not groups or time - groups[-1]['time'] > Fraction(5, 1000):
            groups.append(dict(time=time, beat=at, notes=[]))
        groups[-1]['notes'].append(note)
    return first, timeline, groups
