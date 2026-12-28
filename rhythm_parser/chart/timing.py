from rhythm_parser.chart.lines import parse_line_rules
from dataclasses import dataclass, field, replace
from fractions import Fraction, Fraction as F
from pathlib import Path
import re
import math
from bisect import bisect_right, bisect_left
from rhythm_parser.files import atomic_write


def match_time(sorted_times, value, tolerance=3):
    """Return the first timestamp inside the inclusive matching window."""
    index = bisect_left(sorted_times, value-tolerance)
    return sorted_times[index] if index < len(sorted_times) and sorted_times[index] <= value+tolerance else None

@dataclass
class TimingEvent:
    timestamp_ms: int | Fraction
    bpm: float
    measure_beats: Fraction
    note_value: Fraction
    speed: Fraction
    line_rules: dict = field(default_factory=dict)
    position: str | None = None

    def as_tuple(self):
        """Return the numeric tuple used by beat mapping and rendering."""
        timestamp = float(self.timestamp_ms) if isinstance(self.timestamp_ms, Fraction) else self.timestamp_ms
        return (timestamp, self.bpm, self.measure_beats, self.note_value, self.speed)


@dataclass
class TimingDocument:
    path: Path
    text: str
    events: list[TimingEvent]
    start: int = 0
    offset: int = 0
    rhythm_lead: Fraction = Fraction(0)
    measure_start: int | Fraction | None = None
    measure_start_position: str | None = None
    note_start_position: str | None = None
    offset_position: str = '0'
    raw_events: list[TimingEvent] | None = None

    def timings(self, playable_only=False):
        # Keep extreme placeholder tempos out of the display map, but allow
        # fast charts such as Phigros BPM 540.
        return [event.as_tuple() for event in self.events
                if not playable_only or 20 <= event.bpm <= 1000]

    def display_timings(self):
        """Timing events shared by editor, preview, SVG, and video display axes."""
        return [event.as_tuple() for event in self.display_events()]

    def display_events(self):
        events = [event for event in self.events if 20 <= event.bpm <= 1000]
        return events or self.events


def format_fraction(value):
    value = Fraction(str(value))
    if value.denominator == 1:
        return str(value.numerator)
    # Start-derived beat positions are usually decimals; keep hand-written
    # fractions such as -1/6 readable instead of printing a huge numerator.
    if value.denominator > 1000:
        text = f'{float(value):.6f}'.rstrip('0').rstrip('.')
        return text or '0'
    return f'{value.numerator}/{value.denominator}'


def normalize_timing_text(text):
    """Drop blank lines while preserving metadata and timing order."""
    lines = [line.rstrip() for line in text.splitlines() if line.strip()]
    return '\n'.join(lines) + ('\n' if lines else '')


def set_timing_metadata(text, updates):
    """Insert or replace ``key=value`` metadata while preserving everything else."""
    text = normalize_timing_text(text)
    newline = '\r\n' if '\r\n' in text else '\n'
    for key, value in updates.items():
        pattern = rf'(?m)^[ \t]*{re.escape(key)}[ \t]*=[^\r\n]*'
        replacement = f'{key}={value}'
        if re.search(pattern, text):
            text = re.sub(pattern, replacement, text)
        else:
            text = replacement + newline + text
    return normalize_timing_text(text)


def canonical_note_start(document, *, start=None):
    """Write the note onset without changing authored timing rows."""
    text = document.text
    value = document.note_start_position if start is None else str(start)
    if value is None:
        value = str(document.start)
    return set_timing_metadata(text, {'note_start':value})


def set_measure_start(path, start):
    """Set the measure origin to the first note's time in milliseconds."""
    path = Path(path)
    if not path.exists():
        return False
    document = read_timing(path)
    text = set_timing_metadata(document.text, {'measure_start': str(int(start))})
    atomic_write(path, text)
    return True


def read_timing(path, *, infer_note_value=False):
    """Read the timing document; denominator inference is used by the AFF analyzer."""
    path = Path(path)
    text = path.read_bytes().decode('utf-8-sig')
    return parse_timing_text(text, path, infer_note_value=infer_note_value)


def parse_timing_text(text, path='<timing>', *, infer_note_value=False):
    path = Path(path)
    events = []
    metadata = {'offset': '0', 'rhythm_lead': Fraction(0), 'measure_start': None, 'note_start': None}
    # Position resolution must not depend on metadata appearing before rows.
    for raw in text.splitlines():
        key, separator, value = raw.strip().partition('=')
        if separator and key.strip() in metadata:
            try:
                metadata[key.strip()] = (value.strip() if key.strip() in ('measure_start','note_start','offset') else
                                        Fraction(value.strip()))
            except (ValueError, ZeroDivisionError) as error:
                raise ValueError(f'{path}: {key.strip()} 的值无效') from error
    metadata['start'] = 0
    measure_start_position = metadata['measure_start']
    offset_position = str(metadata['offset'])
    if ':' in offset_position:
        if not offset_position.startswith(':'):
            raise ValueError('offset 仅支持整数毫秒或 :拍数，不使用小节')
        metadata['offset'] = 0
    else:
        metadata['offset'] = int(offset_position)
    note_start_position = metadata.pop('note_start')
    if measure_start_position is not None:
        if ':' in measure_start_position and not measure_start_position.startswith(':'):
            raise ValueError('measure_start 仅支持整数毫秒或 :拍数')
        metadata['measure_start'] = resolve_measure_start(measure_start_position,text)
    if note_start_position is not None:
        if note_start_position.startswith(':') and Fraction(note_start_position[1:])>=0:
            raise ValueError('note_start 的 :拍数 必须为负；小节内请使用 小节:拍')
        if ':' in note_start_position and metadata['measure_start'] is None:
            metadata['measure_start'] = 0
        metadata['start'] = resolve_measure_start(note_start_position,text,origin=metadata['measure_start'] or 0)
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        try:
            key, separator, value = line.partition('=')
            key = key.strip()
            if separator and key in metadata:
                continue
            if not line.startswith('timing('):
                continue
            if not line.endswith(');'):
                raise ValueError('timing 必须以 ); 结尾')
            parts = line[len('timing('):-2].split(',', 5)
            if len(parts) < 3:
                raise ValueError('timing 至少需要三个参数')
            position = parts[0].strip()
            bpm, length = float(parts[1]), Fraction(parts[2])
            default_note = {4: 16, 2: 8}.get(length.denominator, 4) if infer_note_value else 4
            note_value = Fraction(parts[3]) if len(parts) > 3 else Fraction(default_note)
            speed = Fraction(parts[4]) if len(parts) > 4 else Fraction(1)
            if not math.isfinite(bpm) or bpm <= 0:
                raise ValueError('分析 timing 的 BPM 必须为有限正数')
            if length <= 0 or note_value <= 0 or speed <= 0:
                raise ValueError('小节长度、拍号分母和倍率必须为正数')
            if position.startswith(':'):
                basis = events or [TimingEvent(0,bpm,length,note_value,speed)]
                clock = TimeMap(basis,{})
                timestamp = clock.milliseconds(clock.quarter(0)+Fraction(position[1:]))
            elif ':' in position:
                basis = events or [TimingEvent(0,bpm,length,note_value,speed)]
                timestamp = PositionMap(basis,metadata).resolve(position)
            else:
                timestamp = Fraction(position)
            if events and timestamp <= events[-1].timestamp_ms:
                raise ValueError('timing 时间必须严格递增，不允许重复时间；请检查删除或修改后的小节位置')
            events.append(TimingEvent(timestamp, bpm, length, note_value, speed, parse_line_rules(line), position))
        except (ValueError, ZeroDivisionError) as error:
            raise ValueError(f'{path}:{number}: {error}') from error
    if not events:
        raise ValueError(f'{path}: 没有 timing 记录')
    if note_start_position is not None and note_start_position.startswith(':'):
        clock = TimeMap(events,{})
        metadata['start'] = clock.milliseconds(clock.quarter(metadata['measure_start'] or 0)+Fraction(note_start_position[1:]))
    elif note_start_position is not None and ':' in note_start_position:
        metadata['start'] = PositionMap(events,{'measure_start':metadata['measure_start'] or 0}).resolve(note_start_position)
    if offset_position.startswith(':'):
        clock = TimeMap(events,{})
        metadata['offset'] = clock.milliseconds(clock.quarter(0)+Fraction(offset_position[1:]))
    if any(':' in event.position for event in events):
        final_map = PositionMap(events,metadata)
        for event in events:
            if event.position.startswith(':'):
                expected = final_map.milliseconds(final_map.quarter(0)+Fraction(event.position[1:]))
            else:
                expected = final_map.resolve(event.position) if ':' in event.position else event.timestamp_ms
            if expected != event.timestamp_ms:
                raise ValueError(f'{path}: 拍位置与首音基准存在循环依赖，请明确第一小节起点后再转换')
    raw_events = list(events)
    anchor = metadata['measure_start']
    if anchor is not None:
        future = [event for event in events if event.timestamp_ms >= anchor]
        if future and future[0].timestamp_ms == anchor:
            events = future
        else:
            previous = [event for event in events if event.timestamp_ms <= anchor]
            events = [replace(previous[-1] if previous else events[0], timestamp_ms=anchor)] + future
    return TimingDocument(path, text, events, raw_events=raw_events,
                          measure_start_position=measure_start_position,
                          note_start_position=note_start_position, offset_position=offset_position, **metadata)


def timing_beats(timings, offset=0, origin=16):
    """Shared conversion from milliseconds to displayed quarter beats."""
    result = []
    current = origin
    last_timestamp = -offset
    last_bpm = timings[0][1]
    for i, (timestamp, bpm, length, note_value, speed) in enumerate(timings):
        last_speed = timings[i - 1][4] if i else speed
        current += (timestamp - last_timestamp) / 1000 * last_bpm / 60 * last_speed
        next_timestamp = timings[i + 1][0] if i + 1 < len(timings) else timestamp
        delta = (next_timestamp - timestamp) / 1000 * bpm / 60 * speed
        result.append((current, bpm, length, delta, note_value, speed))
        last_timestamp, last_bpm = timestamp, bpm
    return result


def filter_measure_timings(timings, beats, origin=16):
    result = []
    last_beat = origin
    last_length = timings[0][2] * timings[0][4]
    for current, bpm, length, delta, note_value, speed in beats:
        remainder = (current - last_beat) % last_length
        if remainder < 0.02 or remainder > last_length - 0.02:
            result.append((current, bpm, length, note_value, speed))
            last_beat = current
        last_length = length * speed
    if len(timings) == 1:
        return [(beats[0][0], *timings[0][1:])]
    return result


class TimingIndex:
    """Reusable bidirectional index over one ordered display timing map."""

    def __init__(self, timings):
        if not timings:
            raise ValueError('时间轴没有 timing')
        self.events = tuple(tuple(event) for event in timings)
        self.starts = tuple(event[0] for event in self.events)
        first = self.events[0]
        self.rates = tuple(event[1] / 60000 * event[4] for event in self.events)
        beats = [first[0] / 1000 * first[1] / 60 * first[4]]
        for index in range(1, len(self.events)):
            previous = self.events[index-1]
            beats.append(beats[-1] + (self.starts[index]-self.starts[index-1]) / 1000
                         * previous[1] / 60 * previous[4])
        self.beats = tuple(beats)

    def event_at_ms(self, timestamp_ms):
        time = float(timestamp_ms)
        return self.events[max(0, bisect_right(self.starts, time)-1)]

    def beat_at_ms(self, timestamp_ms):
        time = float(timestamp_ms)
        if time < self.starts[0]:
            first = self.events[0]
            return time / 1000 * first[1] / 60 * first[4]
        index = bisect_right(self.starts, time)-1
        event = self.events[index]
        return self.beats[index] + (time-self.starts[index]) / 1000 * event[1] / 60 * event[4]

    def ms_at_beat(self, beat):
        if beat <= self.beats[0]:
            first = self.events[0]
            return beat * 60000 / first[1] / first[4]
        index = max(0, bisect_left(self.beats, beat)-1)
        event = self.events[index]
        return self.starts[index] + (beat-self.beats[index]) * 60000 / event[1] / event[4]


def beat_at_ms(timings, timestamp_ms):
    """Integrate the display tempo map from music time 0, excluding intro frames."""
    return TimingIndex(timings).beat_at_ms(timestamp_ms)


def beat_to_ms(timings):
    """Build an inverse lookup for a timeline with positive display tempos."""
    index = TimingIndex(timings)
    return index.ms_at_beat


def ms_at_beat(timings, beat):
    """Inverse of beat_at_ms for positive display tempos."""
    return TimingIndex(timings).ms_at_beat(beat)


FIRST_BEAT_GRID = Fraction(1, 48)


def measure_number(positions, first_coordinate, coordinate, anchor=None):
    """Number the bar containing the first displayed onset as bar one."""
    base = bisect_right(positions, (first_coordinate if anchor is None else anchor) + 1e-6)
    return max(0, bisect_right(positions, coordinate + 1e-6) - base + 1)


def first_note_beat_for_start(document, start=None, timeline=None):
    """Snap automatically derived positions to the 1/48-beat notation grid."""
    timings = document.display_timings()
    if not timings:
        return Fraction(0)
    time = float(document.start if start is None else start)
    timeline = timeline or TimingIndex(timings)
    derived = Fraction(str(timeline.beat_at_ms(time)))
    if document.measure_start is not None:
        derived -= Fraction(str(timeline.beat_at_ms(document.measure_start)))
    return round(derived / FIRST_BEAT_GRID) * FIRST_BEAT_GRID


def config_first_note_beat(config):
    """Return an explicitly configured first beat, or None to derive it."""
    if not getattr(config, 'first_note_beat_set', False):
        return None
    value = Fraction(str(config.first_note_beat))
    return value - 1
    return value


def chart_first_note_beat(config, document=None, timeline=None):
    """Per-chart downbeat position; timing metadata takes priority."""
    if document is not None and document.measure_start is not None:
        return first_note_beat_for_start(document, timeline=timeline)
    configured = config_first_note_beat(config)
    if configured is not None:
        return configured
    if document is not None:
        return first_note_beat_for_start(document, timeline=timeline)
    return Fraction(0)


def measure_origin(first_note_beat):
    """Keep early pickup notes inside the SVG's leading space.

    Measure heads are numbered from 0, so the default origin (beat 16) puts
    the first note exactly on a measure head when its position is 0.
    """
    return max(16.0, 1 - float(Fraction(str(first_note_beat))))


def validate_first_note_position(value, document=None):
    length = document.display_events()[0].measure_beats if document is not None else Fraction(4)
    if Fraction(str(value)) < -length:
        raise ValueError(f'负数首音拍位不能超过一个小节，当前最低为 {-length} 拍')


def first_note_beat(config, document, value=None, timeline=None):
    """Return the timing coordinate that places the first note at its bar beat.

    ``value`` is the 0-based beat inside the measure (0 is the measure head).
    When omitted, the per-chart timing metadata is used.
    """
    if document.measure_start is not None:
        timeline = timeline or TimingIndex(document.display_timings())
        return timeline.beat_at_ms(document.measure_start)
    first = chart_first_note_beat(config, document, timeline) if value is None else Fraction(str(value))
    validate_first_note_position(first, document)
    time = document.start
    if config.is_phi:
        from rhythm_parser.games.phigros.phi import read_phi, analysis_times
        times = analysis_times(read_phi(config.phi_path, config.offset))
        if times:
            time = times[0]
    timeline = timeline or TimingIndex(document.display_timings())
    actual = timeline.beat_at_ms(time)
    return actual - float(first)


def beat_position(text):
    match = re.fullmatch(r'([1-9]\d*):(?:([1-9]\d*)(?:\+([^:+]+))?)?', text.strip())
    if not match:
        raise ValueError('拍位置应为 2:、3:3 或 3:3+1/2')
    bar, beat = int(match[1]), int(match[2] or 1)
    fraction = F(match[3]) if match[3] else F(0)
    if not 0 <= fraction < 1:
        raise ValueError('拍内偏移必须满足 0 ≤ 偏移 < 1')
    return bar, F(beat-1)+fraction


class TimeMap:
    def __init__(self, events, metadata):
        if not events:
            raise ValueError('定位需要至少一条 timing')
        self.events = events
        self.times = [F(e.timestamp_ms) for e in events]
        self.rates = [F(str(e.bpm))*e.speed/60000 for e in events]
        self.quarters = [self.times[0]*self.rates[0]]
        for i in range(1,len(events)):
            self.quarters.append(self.quarters[-1]+(self.times[i]-self.times[i-1])*self.rates[i-1])

    def quarter(self, timestamp):
        index=max(0,bisect_right(self.times,F(timestamp))-1)
        return self.quarters[index]+(F(timestamp)-self.times[index])*self.rates[index]

    def milliseconds(self, quarter):
        index=max(0,bisect_right(self.quarters,quarter)-1)
        return self.times[index]+(quarter-self.quarters[index])/self.rates[index]


class PositionMap(TimeMap):
    def __init__(self, events, metadata):
        super().__init__(events, metadata)
        explicit = metadata.get('measure_start')
        if explicit is not None:
            self.anchor = self.quarter(F(explicit))
            index = max(0,bisect_right(self.quarters,self.anchor)-1)
            length = events[index].measure_beats*events[index].speed
            self.bars = self._measure_changes(self.anchor,length)
        else:
            actual_first = self.quarter(F(metadata.get('start',0)))
            length = events[0].measure_beats*events[0].speed
            initial = min(F(0),actual_first//length*length)
            index = max(0,bisect_right(self.quarters,initial)-1)
            length = events[index].measure_beats*events[index].speed
            bars = self._measure_changes(initial,length)
            origin,bar,length = next(item for item in reversed(bars) if item[0]<=actual_first)
            extra = (actual_first-origin)//length
            self.anchor = origin+extra*length
            first_bar = bar+extra
            self.bars = [(self.anchor,1,length)] + [
                (q,b-first_bar+1,l) for q,b,l in bars if q>self.anchor]

    def _measure_changes(self,anchor,length):
        bars = [(anchor,1,length)]
        for q,event in zip(self.quarters,self.events):
            new_length = event.measure_beats*event.speed
            if q <= anchor or new_length == length:
                continue
            origin,bar,_ = bars[-1]
            distance = (q-origin)/length
            whole = round(distance)
            # Same boundary tolerance used by existing measure-line selection.
            if abs(q-origin-whole*length) > F(1,50):
                raise ValueError('拍号或倍率在小节中途变化，无法唯一编号；请先明确小节边界，或保留毫秒写法')
            bar += whole
            if bar <= bars[-1][1]:
                raise ValueError('小节长度变更位置冲突')
            bars.append((q,bar,new_length))
            length = new_length
        return bars

    def resolve(self, text):
        bar,offset=beat_position(text)
        candidates=[item for item in self.bars if item[1]<=bar]
        origin,first,length=candidates[-1]
        if offset>=length:
            raise ValueError('拍位置超出小节总长')
        return self.milliseconds(origin+(bar-first)*length+offset)

    def position(self,timestamp, *, grid=None):
        quarter=self.quarter(timestamp)
        if quarter<self.anchor:
            # Source timestamps use integer milliseconds; a beat-defined
            # origin can fall slightly later without making this a pickup.
            if self.milliseconds(self.anchor)-F(timestamp)<=3:
                quarter=self.anchor
            else:
                raise ValueError('第一小节起点前的 timing 请保留毫秒写法')
        origin,bar,length=next(item for item in reversed(self.bars) if item[0]<=quarter)
        extra=(quarter-origin)//length
        offset=quarter-origin-extra*length
        bar+=extra
        if grid is not None:
            offset=F(round(offset*grid),grid)
            if offset>=length:
                bar+=1
                offset=F(0)
        whole=offset//1
        fraction=offset-whole
        text=f'{bar}:' if offset==0 else f'{bar}:{whole+1}'
        if fraction:
            text+='+'+str(fraction)
        return text,self.resolve(text)


def metadata_of(document):
    return {key:getattr(document,key) for key in ('measure_start','start')}


def resolve_measure_start(raw, text, *, origin=0):
    """Absolute quarters use numeric timings before the first measure.

    Measure-based rows cannot precede their own origin, so excluding them
    avoids a circular dependency without discarding any earlier tempo change.
    """
    raw = str(raw).strip()
    if ':' not in raw:
        if not re.fullmatch(r'-?\d+', raw):
            raise ValueError('第一小节起点请填写整数毫秒或 :3、:3/2 这样的拍数')
        return int(raw)
    beat = F(raw[1:]) if raw.startswith(':') else None
    from dataclasses import replace
    events = []
    initial = None
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith('timing(') or not line.endswith(');'):
            continue
        parts = line[7:-2].split(',',5)
        event = TimingEvent(0,float(parts[1]),F(parts[2]),
                            F(parts[3]) if len(parts)>3 else F(4),
                            F(parts[4]) if len(parts)>4 else F(1))
        if initial is None:
            initial = event
        if ':' not in parts[0]:
            event.timestamp_ms = F(parts[0])
            events.append(event)
    if initial is None:
        raise ValueError('定位需要至少一条 timing')
    if not events or events[0].timestamp_ms > 0:
        events.insert(0,replace(initial,timestamp_ms=0))
    clock = TimeMap(events,{})
    if any(rate<=0 for rate in clock.rates):
        raise ValueError('BPM 和倍率必须为正数')
    if beat is not None:
        return clock.milliseconds(clock.quarter(origin)+beat)
    return PositionMap(events,{'measure_start':origin}).resolve(raw)


def convert_measure_start(text, target, *, field='measure_start'):
    document = parse_timing_text(text)
    timestamp = {'measure_start':document.measure_start,'note_start':document.start,'offset':document.offset}[field]
    if timestamp is None:
        raise ValueError('请先填写起点')
    clock = TimeMap(document.raw_events,{})
    timestamp = F(timestamp)
    if target == 'beat':
        if field=='note_start':
            mapping = PositionMap(document.raw_events,metadata_of(document))
            beat = F(round((clock.quarter(timestamp)-mapping.anchor)*12),12)
            if beat<0:
                value = ':'+str(beat)
            else:
                value,_ = mapping.position(clock.milliseconds(mapping.anchor+beat),grid=12)
            whole_or_half = beat.denominator in (1,2)
        else:
            beat = F(round((clock.quarter(timestamp)-clock.quarter(0))*12),12)
            value = ':'+str(beat)
            whole_or_half = beat.denominator in (1,2)
    elif target == 'ms':
        rounded = (abs(timestamp)+F(1,2))//1
        value = str(-rounded if timestamp<0 else rounded)
        whole_or_half = True
    else:
        raise ValueError('未知位置格式')
    result = change_measure_start(text,value,field=field)
    after = parse_timing_text(result['text'])
    new_time = {'measure_start':after.measure_start,'note_start':after.start,'offset':after.offset}[field]
    result.update(position=value,delta_ms=float(new_time-timestamp),whole_or_half=whole_or_half)
    return result


def change_position(text,index,target):
    document=parse_timing_text(text)
    events=document.raw_events
    if not 0<=index<len(events):
        raise ValueError('timing 行号无效')
    event=events[index]
    if target=='beat':
        position,_=PositionMap(events,metadata_of(document)).position(event.timestamp_ms,grid=12)
    elif target=='ms':
        timestamp=F(event.timestamp_ms)
        rounded=(abs(timestamp)+F(1,2))//1
        position=str(-rounded if timestamp<0 else rounded)
    else:
        raise ValueError('未知位置格式')
    lines=text.splitlines()
    rows=[i for i,line in enumerate(lines) if line.strip().startswith('timing(')]
    line=lines[rows[index]]
    lines[rows[index]]=re.sub(r'(timing\()[^,]+',lambda m:m[1]+position,line,count=1)
    changed='\n'.join(lines)+'\n'
    after=parse_timing_text(changed)
    delta=F(after.raw_events[index].timestamp_ms)-F(event.timestamp_ms)
    changes=[dict(index=i+1,before=float(a.timestamp_ms),after=float(b.timestamp_ms))
             for i,(a,b) in enumerate(zip(events,after.raw_events)) if a.timestamp_ms!=b.timestamp_ms]
    return dict(text=changed,position=position,delta_ms=float(delta),exact=delta==0,changes=changes)


def change_measure_start(text, value, *, field='measure_start'):
    """Rebase musical coordinates without moving existing tempo changes."""
    before = parse_timing_text(text)
    if field not in ('measure_start','note_start','offset'):
        raise ValueError('未知起点字段')
    raw = str(value).strip() if value is not None else ''
    if raw:
        if field in ('offset','measure_start') and ':' in raw and not raw.startswith(':'):
            raise ValueError('offset 和 measure_start 仅支持整数毫秒或 :拍数，不使用小节')
        if field=='note_start' and raw.startswith(':') and F(raw[1:])>=0:
            raise ValueError('note_start 的 :拍数 必须为负；小节内请使用 小节:拍')
    elif field in ('note_start','offset'):
        raise ValueError('请填写首音起点')
    lines = [line for line in text.splitlines()
             if not re.match(r'^\s*'+field+r'\s*=', line)]
    if raw:
        lines.insert(0, field+'='+raw)
    if field=='note_start' and ':' in raw and before.measure_start is None:
        old_map = PositionMap(before.raw_events,metadata_of(before))
        old_clock = TimeMap(before.raw_events,{})
        lines.insert(0,'measure_start=:'+str(old_map.anchor-old_clock.quarter(0)))
    preserve_note = field=='measure_start' and ':' in (before.note_start_position or '')
    if preserve_note:
        onset = F(before.start)
        rounded = (abs(onset)+F(1,2))//1
        provisional = str(-rounded if onset<0 else rounded)
        lines = [re.sub(r'^(\s*note_start\s*=).*',lambda m:m[1]+provisional,line)
                 for line in lines]
    rows = [i for i,line in enumerate(lines) if line.strip().startswith('timing(')]
    musical = [i for i,event in enumerate(before.raw_events) if ':' in event.position]
    def replace_position(index, position):
        row = rows[index]
        lines[row] = re.sub(r'(timing\()[^,]+', lambda m:m[1]+position, lines[row], count=1)
    # Resolve the OLD coordinates before changing their reference. Numeric rows
    # stay fixed. Use exact values provisionally, so rebasing adds no drift.
    for index in musical:
        replace_position(index, str(F(before.raw_events[index].timestamp_ms)))
    numeric = parse_timing_text('\n'.join(lines)+'\n')
    try:
        mapping = PositionMap(numeric.raw_events, metadata_of(numeric))
    except ValueError:
        mapping = None
    fallback = []
    for index in musical:
        timestamp = F(before.raw_events[index].timestamp_ms)
        if mapping is not None:
            try:
                position, resolved = mapping.position(timestamp, grid=12)
                if resolved == timestamp:
                    replace_position(index, position)
                    continue
            except ValueError:
                pass
        rounded = (abs(timestamp)+F(1,2))//1
        replace_position(index, str(-rounded if timestamp<0 else rounded))
        fallback.append(index+1)
    if preserve_note:
        clock = TimeMap(numeric.raw_events,{})
        timestamp = F(before.start)
        rounded = (abs(timestamp)+F(1,2))//1
        note_value = str(-rounded if timestamp<0 else rounded)
        if mapping is not None:
            beat = clock.quarter(timestamp)-mapping.anchor
            if beat<0 and (beat*12).denominator==1:
                note_value = ':'+str(beat)
            elif beat>=0:
                candidate,resolved = mapping.position(timestamp,grid=12)
                if resolved==timestamp:
                    note_value=candidate
        lines = [re.sub(r'^(\s*note_start\s*=).*',lambda m:m[1]+note_value,line)
                 for line in lines]
    changed = '\n'.join(lines)+'\n'
    after = parse_timing_text(changed)
    changes = [dict(index=i+1,before=float(a.timestamp_ms),after=float(b.timestamp_ms))
               for i,(a,b) in enumerate(zip(before.raw_events,after.raw_events))
               if a.timestamp_ms != b.timestamp_ms]
    return dict(text=changed,changes=changes,millisecond_rows=fallback)


def delete_position(text,index):
    before=parse_timing_text(text)
    events=before.raw_events
    if len(events)<=1:
        raise ValueError('至少保留一条 timing')
    if not 0<=index<len(events):
        raise ValueError('timing 行号无效')
    lines=text.splitlines()
    rows=[i for i,line in enumerate(lines) if line.strip().startswith('timing(')]
    del lines[rows[index]]
    changed='\n'.join(lines)+'\n'
    after=parse_timing_text(changed)
    old=events[:index]+events[index+1:]
    changes=[dict(index=i+1,before=float(a.timestamp_ms),after=float(b.timestamp_ms))
             for i,(a,b) in enumerate(zip(old,after.raw_events)) if a.timestamp_ms!=b.timestamp_ms]
    return dict(text=changed,changes=changes)


DEFAULT_TIME_SIGNATURE_RULES = {
    (5, 8): [1.5], (6, 8): [1.5], (7, 8): [2],
    (9, 8): [1.5, 3], (12, 8): [1.5, 3, 4.5], (6, 4): [3], (8, 4): [4],
}


def measure_line_preview(event):
    """Return local quarter-note positions using the SVG renderer's rules."""
    length = event.measure_beats
    rules = event.line_rules
    if 'beats' in rules:
        beats = rules['beats']
    else:
        step = 4 / event.note_value
        count = -(-length // step)
        if count > 600:
            raise ValueError('节拍线过密，无法预览')
        beats = [index * step for index in range(int(count))]
    accents = rules.get('accents')
    if accents is None:
        signature = (length * event.note_value / 4, event.note_value / event.speed)
        accents = [Fraction(str(value)) / event.speed
                   for value in DEFAULT_TIME_SIGNATURE_RULES.get(signature, [])]
    return dict(length=float(length), beats=[float(value) for value in beats],
                accents=[float(value) for value in accents if 0 <= value < length],
                beats_auto='beats' not in rules, accents_auto='accents' not in rules,
                muted='beats' not in rules and event.note_value / event.speed >= 8)


