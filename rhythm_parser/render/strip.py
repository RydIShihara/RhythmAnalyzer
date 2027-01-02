"""Shared rolling scene. Canvas handles dynamic note layout and drawing."""
import json
import math
from bisect import bisect_right
from fractions import Fraction
from functools import lru_cache

from rhythm_parser.chart.timing import (
    first_note_beat, measure_origin, chart_first_note_beat,
    timing_beats as build_timing_beats, filter_measure_timings,
    DEFAULT_TIME_SIGNATURE_RULES,
)
from rhythm_parser.chart.lines import repeat_line_positions
from rhythm_parser.render.media import PREROLL
BEAT_UNITS = 48.0  # 逻辑单位 / 四分音符拍
WHITE_BAND_TOP = 24.0
WHITE_BAND_BOTTOM = 32.0
JUDGEMENT_BEAT = 1.139  # 判定线距左侧的拍数，禁止四舍五入
BOTTOM_LINE_Y = 32.4
BOTTOM_LINE_WIDTH = 0.4
DOT_PERIOD = 12.0
DOT_Y = 12.0
DOT_RADIUS = 0.4

# svgwrite.rgb(100, 100, 100, '%') 与 rgb(80, 80, 80, '%') 的结果。
LINE_COLOR = '#ffffff'
GRAY_LINE_COLOR = '#cccccc'

# 倚音 48/64/96 专用字形：资源索引、资源设计中心、固定宽度（逻辑单位）。
GRACE_VALUE_GLYPHS = {'48': (7, 927.912, 4.106), '64': (14, 1348.08, 4.08), '96': (29, 9429.805, 4.03)}

def format_number(value):
    if round(value, 2) % 1 == 0:  # 判断值是否为整数
        return int(value + 0.02)
    else:
        return round(float(value), 3)


NOTE_COLORS = {
    '2': 'darkblue', '3': '#006800', '4': 'darkblue', '8/3': 'darkblue',
    '5': '#5F0438', '6': '#006800', '7': '#492788', '8': 'red',
    '16/3': 'red', '9': '#396E72', '10': '#8F2874', '12': '#ff7700',
    '14': '#7C3ED3', '16': '#0080ff', '18': '#009D6F', '20': '#FD4294',
    '24': '#33ff00', '28': '#a159ff', '32': '#00ffff', '36': '#00ffb0',
    '40': '#FF77B2', '48': '#bbff77', '64': '#77ffff', '-': '#393939',
}


def note_color(value):
    """Colour used by the direct renderer and the faint candidate labels."""
    value = value.rstrip('!~').removesuffix('.')
    if value in NOTE_COLORS:
        return NOTE_COLORS[value]
    try:
        return 'gray' if Fraction(value) > 2 else '#393939'
    except (ValueError, ZeroDivisionError):
        return '#393939'


def _timeline_state(timing_info, line_start, rules, origin, axis_left):
    """Shared setup for background line generation."""
    line_rules_by_timestamp = {timestamp: dict(items) for timestamp, items in rules}
    timing_beats = build_timing_beats(timing_info, line_start, origin=origin)
    line_rules_by_beat = {beat[0]: line_rules_by_timestamp[timing[0]]
                          for timing, beat in zip(timing_info, timing_beats)}
    filtered_timings = filter_measure_timings(timing_info, timing_beats, origin=origin)
    return {'timing_info': timing_info, 'line_rules_by_beat': line_rules_by_beat,
            'filtered_timings': filtered_timings, 'origin': origin, 'axis_left': axis_left}


def _generate_lines(state, total_beats):
    """Generate measure/beat/gray/accent line beat positions up to total_beats."""
    timing_info = state['timing_info']
    line_rules_by_beat = state['line_rules_by_beat']
    filtered_timings = state['filtered_timings']
    origin = state['origin']
    axis_left = state['axis_left']

    measure_positions = []
    current_beat_forward = origin
    while current_beat_forward - timing_info[0][2] * timing_info[0][4] >= axis_left - 1e-9:
        current_beat_forward -= timing_info[0][2] * timing_info[0][4]
        if current_beat_forward >= axis_left - 1e-9:
            measure_positions.append(format_number(current_beat_forward))
    measure_positions = sorted(set(measure_positions))
    current_beat = origin
    current_index = 0
    while current_beat <= total_beats:
        measure_positions.append(format_number(current_beat))
        if current_index < len(filtered_timings) - 1 and current_beat + 0.02 >= filtered_timings[current_index + 1][0]:
            current_index += 1
        if current_index >= len(filtered_timings):
            current_beat += timing_info[-1][2] * timing_info[-1][4]
        else:
            current_beat += filtered_timings[current_index][2] * filtered_timings[current_index][4]

    beat_positions = []
    gray_beat_positions = []
    sub_measure_positions = []
    current_beat = 0
    time_signature_rules = DEFAULT_TIME_SIGNATURE_RULES

    for i, timing in enumerate(filtered_timings):
        start_beat = max(timing[0], origin)
        speeded_beats = timing[2] * timing[4]
        note_value_per_beat = timing[3] / timing[4]
        next_start_beat = filtered_timings[i + 1][0] if i + 1 < len(filtered_timings) else total_beats
        actual_beats = speeded_beats * note_value_per_beat / 4
        custom_lines = line_rules_by_beat.get(timing[0], {})
        if 'accents' in custom_lines:
            positions = repeat_line_positions(custom_lines['accents'], start_beat,
                                               timing[2], timing[4], next_start_beat,
                                               include_intro=i == 0, left=axis_left if i == 0 else 0)
            sub_measure_positions.extend(format_number(position) for position in positions)
        elif (actual_beats, note_value_per_beat) in time_signature_rules:
            for offset in time_signature_rules[(actual_beats, note_value_per_beat)]:
                if i == 0:
                    beat_forward = origin
                    while beat_forward - speeded_beats >= axis_left:
                        beat_forward -= speeded_beats
                        sub_measure_positions.append(format_number(beat_forward + offset))
                measure_beat = start_beat
                while measure_beat + 0.02 < next_start_beat:
                    sub_measure_positions.append(format_number(measure_beat + offset))
                    measure_beat += speeded_beats
        if 'beats' in custom_lines:
            positions = repeat_line_positions(custom_lines['beats'], start_beat,
                                               timing[2], timing[4], next_start_beat,
                                               include_intro=i == 0, left=axis_left if i == 0 else 0)
            beat_positions.extend(format_number(position) for position in positions)
            current_beat = next_start_beat
            continue
        if i == 0:
            step = 4 / note_value_per_beat
            beat_forward = -step
            while beat_forward >= axis_left - 1e-9:
                (gray_beat_positions if note_value_per_beat >= 8 else beat_positions).append(
                    format_number(beat_forward))
                beat_forward -= step
        while current_beat + 0.02 < next_start_beat:
            if note_value_per_beat >= 8:
                gray_beat_positions.append(format_number(current_beat))
            else:
                beat_positions.append(format_number(current_beat))
            current_beat += 4 / note_value_per_beat

    state['total_beats'] = total_beats
    return measure_positions, beat_positions, gray_beat_positions, sub_measure_positions


def _dot_exclusions(measure_set, left_extension, range_left, range_right):
    """Period indices (and world x) of dots hidden by measure lines.

    The test keeps the retired renderer's beat-space equality
    (``x/48 - left_extension in measure_set``), so the phase is exact; the
    frontend only compares integers against ``exclude_indices``.
    """
    exclude = []
    exclude_indices = []
    index = math.ceil(range_left / DOT_PERIOD)
    while index * DOT_PERIOD < range_right:
        x = index * DOT_PERIOD
        if x / BEAT_UNITS - left_extension in measure_set:
            exclude.append(x)
            exclude_indices.append(index)
        index += 1
    return exclude, exclude_indices


def _line_records(measure_positions, beat_positions, gray_beat_positions,
                  sub_measure_positions, drawing_origin, origin):
    """Build world-x line records in the retired renderer's paint order."""
    measure_set = set(measure_positions)
    lines = []

    def x_of(beat):
        return (drawing_origin + beat - origin) * BEAT_UNITS

    for beat in measure_positions:
        lines.append({'x': x_of(beat), 'y0': 2.5, 'y1': 21.5, 'color': LINE_COLOR, 'width': 1.0})
    for beat in beat_positions:
        if beat in measure_set:
            continue
        lines.append({'x': x_of(beat), 'y0': 4.5, 'y1': 7.5, 'color': LINE_COLOR, 'width': 0.4})
        lines.append({'x': x_of(beat), 'y0': 16.5, 'y1': 19.5, 'color': LINE_COLOR, 'width': 0.4})
    for beat in gray_beat_positions:
        if beat in measure_set:
            continue
        lines.append({'x': x_of(beat), 'y0': 4.5, 'y1': 7.5, 'color': GRAY_LINE_COLOR, 'width': 0.4})
        lines.append({'x': x_of(beat), 'y0': 16.5, 'y1': 19.5, 'color': GRAY_LINE_COLOR, 'width': 0.4})
    for beat in sub_measure_positions:
        if beat in measure_set:
            continue
        lines.append({'x': x_of(beat), 'y0': 4.0, 'y1': 8.0, 'color': LINE_COLOR, 'width': 0.8})
        lines.append({'x': x_of(beat), 'y0': 16.0, 'y1': 20.0, 'color': LINE_COLOR, 'width': 0.8})
    return lines, measure_set


def _background_geometry(document, timing_info, origin, axis_left, total_beats,
                         drawing_origin, range_left, range_right, left_extension):
    timing_rows = tuple(tuple(row) for row in timing_info)
    line_start = -document.measure_start if document.measure_start is not None else document.offset
    rules = tuple((float(event.timestamp_ms),
                   tuple((name, tuple(values)) for name, values in sorted(event.line_rules.items())))
                  for event in document.events)
    return _background_geometry_cached(timing_rows, line_start, rules, origin, axis_left, total_beats,
                                       drawing_origin, range_left, range_right, left_extension)


@lru_cache(maxsize=4)
def _background_geometry_cached(timing_info, line_start, rules, origin, axis_left, total_beats,
                                drawing_origin, range_left, range_right, left_extension):
    state = _timeline_state(timing_info, line_start, rules, origin, axis_left)
    measure_positions, beat_positions, gray_beat_positions, sub_measure_positions = _generate_lines(state, total_beats)
    lines, measure_set = _line_records(measure_positions, beat_positions, gray_beat_positions,
                                       sub_measure_positions, drawing_origin, origin)
    measures = sorted({float(beat * 48) / 48 for beat in measure_positions})
    dot_exclude, dot_exclude_indices = _dot_exclusions(measure_set, left_extension, range_left, range_right)
    background = {
        'x0': range_left,
        'x1': range_right,
        'black': {'y0': 0.0, 'y1': WHITE_BAND_TOP},
        'white': {'y0': WHITE_BAND_TOP, 'y1': WHITE_BAND_BOTTOM},
        'bottom_line': {'y': BOTTOM_LINE_Y, 'width': BOTTOM_LINE_WIDTH, 'color': '#000000'},
        'dots': {'period': DOT_PERIOD, 'y': DOT_Y, 'radius': DOT_RADIUS, 'start': 0.0,
                 'color': '#ffffff', 'exclude': dot_exclude, 'exclude_indices': dot_exclude_indices},
        'lines': lines,
    }
    return background, measures

@lru_cache(maxsize=2)
def _anchors(path):
    anchors = json.loads(path.read_text(encoding='utf-8'))
    return {str(i): anchors[str(i)][:2] for i in {4, 5, 6, *(g[0] for g in GRACE_VALUE_GLYPHS.values())}}


def note_rings(config):
    """Multi, flick, BREAK, protected judgement and sweep start respectively."""
    if config.is_maimai:
        from rhythm_parser.games.maimai.mai import read, ring
        return {e['id']: ring(e) for e in read(config.processed_path)['events']}
    if config.is_phi:
        from rhythm_parser.games.phigros.phi import read
        groups = {}
        for note in read(config.phi_path)[1]:
            time = note.coordinate
            flags = groups[time] | 1 if time in groups else 0
            groups[time] = flags | (2 if note.kind == 'flick' else 0)
        return {f'phi:{time}': flags for time, flags in groups.items() if flags}
    from rhythm_parser.games.arcaea.aff import snapshot
    counts = snapshot(config.aff_path).hit_counts
    return {f'aff-ms:{time}': 1 for time, count in counts.items() if count >= 2}


def build_strip(config, document, notes, *, timeline, entry_beats, audio_end_ms,
                viewport_width, extra_beats=(), anchor_beat=None):
    from rhythm_parser.workbench.note_display import apply_to_notes
    apply_to_notes(config, notes)
    rings = note_rings(config)
    for note in notes:
        note['ring'] = rings.get(note.get('source_id'), 0)
    timing_info = timeline.events
    first_beat = chart_first_note_beat(config, document, timeline)
    origin = measure_origin(first_beat)
    if anchor_beat is None:
        anchor_beat = first_note_beat(config, document, timeline=timeline)
    left_beat = timeline.beat_at_ms(-PREROLL * 1000)
    left_extension = max(0, math.ceil(JUDGEMENT_BEAT + anchor_beat - left_beat - origin))
    visible_beats = [entry_beats[note['index']] for note in notes]
    left_beats = [*visible_beats, *extra_beats]
    if left_beats:
        left_extension = max(left_extension, math.ceil(anchor_beat - min(left_beats) + 0.5 - origin))
    drawing_origin = origin + left_extension
    estimated_end = float(timeline.ms_at_beat(max(entry_beats, default=anchor_beat) + 4))
    end_ms = max(estimated_end, float(audio_end_ms)) if audio_end_ms is not None else estimated_end
    end_beat = timeline.beat_at_ms(end_ms)
    total_length = max(viewport_width, math.ceil(
        (drawing_origin - JUDGEMENT_BEAT + end_beat - anchor_beat) * BEAT_UNITS + viewport_width))
    if visible_beats or extra_beats:
        total_length = max(total_length, math.ceil(
            (drawing_origin + max((*visible_beats, *extra_beats)) - anchor_beat) * BEAT_UNITS + 64))
    range_right = total_length + viewport_width
    range_left = min(0.0, (drawing_origin - JUDGEMENT_BEAT + left_beat - anchor_beat) * BEAT_UNITS)
    total_beats = range_right / BEAT_UNITS - left_extension
    axis_left = range_left / BEAT_UNITS - left_extension

    background, measures = _background_geometry(document, timing_info, origin, axis_left, total_beats,
                                                drawing_origin, range_left, range_right, left_extension)
    measure_base = 0
    if entry_beats:
        first_coordinate = origin if document.measure_start is not None else origin + entry_beats[0] - anchor_beat
        measure_base = bisect_right(measures, first_coordinate + 1e-6)
    for note, beat in zip(notes, visible_beats):
        note['x'] = float((drawing_origin + beat - anchor_beat) * BEAT_UNITS)
    events, signatures = [], []
    for event, beat in zip(timing_info, timeline.beats):
        start, bpm, meter, unit, speed = event[:5]
        events.append([float(start), float(bpm), float(speed), float(beat)])
        ratio = unit / speed
        signatures.append(f'{meter * unit / 4 * ratio.denominator}/{ratio.numerator}')
    palette = config.assets_dir / 'note-glyphs.json'
    return dict(version=config.version, ring_mask=config.ring_mask, events=events, signatures=signatures,
                editor_notes=notes, note_colors=NOTE_COLORS, measures=measures,
                measure_origin=float(origin), drawing_origin=float(drawing_origin),
                first_note_beat=float(anchor_beat), measure_base=measure_base,
                grace_layout=dict(anchors=_anchors(config.assets_dir / 'note-anchors.json'),
                                  value_glyphs=GRACE_VALUE_GLYPHS),
                strip=dict(background=background, palette_url=f'/note-glyphs.json?v={palette.stat().st_mtime_ns}'))
