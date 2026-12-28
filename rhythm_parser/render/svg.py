from rhythm_parser.files import atomic_write_many
from rhythm_parser.chart.editing import hydrate, layout, adjusted_time
from rhythm_parser.chart.rhythm import merge_hidden, tuplet_number, note_markers
from rhythm_parser.chart.grace import grace_display, grace_positions
from rhythm_parser.chart.lines import repeat_line_positions
from rhythm_parser.chart.timing import (
    TimingIndex, first_note_beat, measure_origin, chart_first_note_beat, read_timing, timing_beats as
    build_timing_beats, filter_measure_timings, DEFAULT_TIME_SIGNATURE_RULES
)
import svgwrite
from fractions import Fraction
from functools import lru_cache
import math
import xml.etree.ElementTree as ET


@lru_cache(maxsize=512)
def _label_width(value, size, weight):
    from pathlib import Path
    from PIL import ImageFont
    font = ImageFont.truetype(str(Path(__file__).resolve().parents[2] / 'assets/fonts/Exo-VariableFont_wght.ttf'), round(size*100))
    font.set_variation_by_axes([weight])
    return font.getlength(value)/100

def _note_parts(value):
    """Strip presentation markers before interpreting a legal note value."""
    plain = value.rstrip('!~')
    dotted = plain.endswith('.')
    return plain[:-1] if dotted else plain, dotted


def _note_fraction(value, *, dotted=False):
    plain, has_dot = _note_parts(value)
    number = Fraction(1) if plain == '-' else Fraction(plain)
    return number / Fraction(3, 2) if dotted and has_dot else number


def format_number(value):
    if round(value, 2) % 1 == 0:  # 判断值是否为整数
        return int(value + 0.02)
    else:
        return round(float(value),3)


NOTE_COLORS = {
    '2': 'darkblue', '3': '#006800', '4': 'darkblue', '8/3': 'darkblue',
    '5': '#5F0438', '6': '#006800', '7': '#492788', '8': 'red',
    '16/3': 'red', '9': '#396E72', '10': '#8F2874', '12': '#ff7700',
    '14': '#7C3ED3', '16': '#0080ff', '18': '#009D6F', '20': '#FD4294',
    '24': '#33ff00', '28': '#a159ff', '32': '#00ffff', '36': '#00ffb0',
    '40': '#FF77B2', '48': '#bbff77', '64': '#77ffff', '-': '#393939',
}


def note_color(value):
    """Colour used by both the SVG renderer and the faint candidate labels."""
    value = value.rstrip('!~').removesuffix('.')
    if value in NOTE_COLORS:
        return NOTE_COLORS[value]
    try:
        return 'gray' if Fraction(value) > 2 else '#393939'
    except (ValueError, ZeroDivisionError):
        return '#393939'


def render_chart(config, *, annotate_deviations=False):
    """Render rhythm_<chart>.svg and default_<chart>.svg for one chart."""
    document = read_timing(config.timing_path)
    entries, _ = hydrate(config, document)
    from rhythm_parser.render.media import audio_duration, audio_source_signature
    paths = (config.note_audio_path, *(config.chart_dir/f'base.{ext}' for ext in ('ogg','mp3','wav')))
    audio_ends = [audio_duration(path)*1000 for path in paths if path.is_file()]
    rhythm, background, measure_positions, geometry = render_svg(
        config, document, entries, annotate_deviations=annotate_deviations,
        log=print, audio_end_ms=max(audio_ends)+2000 if audio_ends else None,
        audio_duration_ms=max(audio_ends) if audio_ends else None,
        audio_signature=audio_source_signature(paths))
    atomic_write_many(((config.rhythm_svg_path, rhythm),
                       (config.default_svg_path, background)))
    return measure_positions, geometry


def _svg_element_bounds(child):
    tag = child.tag.rsplit('}', 1)[-1]
    bounds = None
    try:
        number = lambda name, default='0': float(child.get(name, default).removesuffix('px'))
        if tag == 'line': bounds = sorted((number('x1'), number('x2')))
        elif tag == 'circle': bounds = (number('cx')-number('r'), number('cx')+number('r'))
        elif tag == 'rect': bounds = (number('x'), number('x')+number('width'))
        elif tag == 'text' and 'x' in child.attrib:
            allowance = max(12, len(''.join(child.itertext()))*max(3, number('font-size', '6'))*0.9+6)
            bounds = (number('x')-allowance, number('x')+allowance)
        if child.get('transform'):
            if child.get('data-tile-x') is None:
                return None
            center = number('data-tile-x')
            bounds = (center-36, center+36)
    except (ValueError, TypeError):
        return None
    return bounds


def svg_tile_index(root, ranges):
    """Assign ordered SVG children to overlapping tile ranges in one pass."""
    from bisect import bisect_left
    result = [[] for _ in ranges]
    starts = [start for start, _ in ranges]
    ends = [start+width for start, width in ranges]
    for child in root:
        bounds = _svg_element_bounds(child)
        if bounds is None:
            for selected in result:
                selected.append(child)
            continue
        left, right = bounds
        index = max(0, bisect_left(ends, left-8))
        while index < len(ranges) and starts[index]-8 <= right:
            result[index].append(child)
            index += 1
    return result


def svg_tile(root, start, width, height=48, children=None):
    """Build a clipped viewBox while preserving SVG paint order."""
    tile = ET.Element(root.tag, dict(root.attrib))
    tile.set('width', f'{width}px')
    tile.set('height', f'{height}px')
    tile.set('viewBox', f'{start} 0 {width} {height}')
    if children is None:
        children = svg_tile_index(root, [(start, width)])[0]
    for child in children:
        tile.append(child)
    return ET.tostring(tile, encoding='unicode')


def svg_tiles(svg, tile_width=2048):
    root = ET.fromstring(svg) if isinstance(svg, (str, bytes)) else svg
    total = math.ceil(float(root.get('width', '0').removesuffix('px')))
    ranges = [(start, min(tile_width, total-start)) for start in range(0, total, tile_width)]
    children = svg_tile_index(root, ranges)
    return [{'start': start, 'width': width, 'svg': svg_tile(root, start, width, children=children[index])}
            for index, (start, width) in enumerate(ranges)]


def render_svg(config, timing_document, entries, *, annotate_deviations=False, include_background=True,
               log=None, timeline=None, anchor_timeline=None, entry_beats=None,
               audio_end_ms=None, audio_duration_ms=None, audio_signature='', extra_beats=(), viewport_width=320,
               prepared_grace_plan=None, return_grace_positions=False):
    version, a192 = config.version, config.a192
    if timeline is None:
        timing_info = timing_document.display_timings()
        timeline = TimingIndex(timing_info)
    else:
        timing_info = timeline.events
    if anchor_timeline is None:
        anchor_timeline = timeline
    first_beat = chart_first_note_beat(config, timing_document, timeline)
    origin = measure_origin(first_beat)
    entry_beats = entry_beats if entry_beats is not None else layout(config, timing_document, entries, timeline)
    anchor_beat = first_note_beat(config, timing_document, timeline=anchor_timeline)
    from rhythm_parser.render.media import PREROLL
    left_beat = timeline.beat_at_ms(-PREROLL*1000)
    left_extension = max(0, math.ceil(1.139+anchor_beat-left_beat-origin))
    visible_beats = [beat for beat, entry in zip(entry_beats, entries) if not entry.get('sentinel')]
    left_beats = [*visible_beats, *extra_beats]
    if left_beats:
        left_extension = max(left_extension, math.ceil(anchor_beat-min(left_beats)+0.5-origin))
    preliminary_plan = (prepared_grace_plan if prepared_grace_plan is not None
                        else grace_display(merge_hidden(entries)))
    preliminary_positions = grace_positions(
        preliminary_plan, [(origin+beat-anchor_beat)*48 for beat in entry_beats])
    grace_left = [position[0] for index, position in enumerate(preliminary_positions)
                  if index < len(entries) and not entries[index].get('sentinel')]
    if grace_left:
        left_extension = max(left_extension, math.ceil((24-min(grace_left))/48))
    drawing_origin = origin+left_extension
    estimated_end = float(timeline.ms_at_beat(max(entry_beats, default=anchor_beat)+4))
    end_ms = max(estimated_end, float(audio_end_ms)) if audio_end_ms is not None else estimated_end
    end_beat = timeline.beat_at_ms(end_ms)
    total_length = max(viewport_width, math.ceil((drawing_origin-1.139+end_beat-anchor_beat)*48+viewport_width))
    if visible_beats or extra_beats:
        total_length = max(total_length, math.ceil((drawing_origin+max((*visible_beats,*extra_beats))-anchor_beat)*48+64))
    geometry = {'origin': drawing_origin, 'layout_origin': origin, 'anchor': anchor_beat,
                'width': total_length, 'end_ms': end_ms}
    line_rules_by_timestamp = {float(event.timestamp_ms): event.line_rules for event in timing_document.events}
    line_rules_by_beat = {}
    start, offset = timing_document.start, timing_document.offset

    first_speed = timing_info[0][4]
    timing_beats = build_timing_beats(timing_info, -timing_document.measure_start if timing_document.measure_start is not None else offset, origin=origin)
    line_rules_by_beat = {beat[0]: line_rules_by_timestamp[timing[0]]
                         for timing, beat in zip(timing_info, timing_beats)}

    if log:
        for i, (current_beat, bpm, beats_per_measure, next_delta_beats, note_value_per_beat, speed) in enumerate(timing_beats):
            log(f"Timing {i}: {format_number(next_delta_beats)}({format_number(current_beat)}), {format_number(bpm)}, {format_number(beats_per_measure)}, {note_value_per_beat}, {speed}")

    # 过滤出合适的 timing
    filtered_timings = filter_measure_timings(timing_info, timing_beats, origin=origin)

    if log:
        for timing in filtered_timings:
            log(f"Filtered Timing: {format_number(round(timing[0], 1))}, {format_number(timing[1])}, {format_number(timing[2])}, {timing[3]}, {timing[4]}")

    # 生成小节线位置数组
    measure_positions = []
    current_beat_forward = current_beat = origin
    current_index = 0
    axis_left = -left_extension
    total_beats = origin+total_length/48-drawing_origin

    while current_beat_forward-timing_info[0][2]*timing_info[0][4] >= axis_left-1e-9:
        current_beat_forward -= timing_info[0][2] * timing_info[0][4]
        if current_beat_forward >= axis_left-1e-9:
            measure_positions.append(format_number(current_beat_forward))
    measure_positions = sorted(set(measure_positions))
    current_index = 0
    while current_beat <= total_beats:
        measure_positions.append(format_number(current_beat))
        if current_index < len(filtered_timings) - 1 and current_beat + 0.02 >= filtered_timings[current_index + 1][0]:
            current_index += 1
        if current_index >= len(filtered_timings):
            current_beat += timing_info[-1][2] * timing_info[-1][4]
        else:
            current_beat += filtered_timings[current_index][2] * filtered_timings[current_index][4]
    if log:
        log(f"Total Beats: {format_number(total_beats)}")
        log(measure_positions)

    # 生成每一拍的竖线位置数组
    beat_positions = []
    gray_beat_positions = []
    sub_measure_positions = []
    current_beat = 0

    # 拍号规则字典
    time_signature_rules = DEFAULT_TIME_SIGNATURE_RULES

    # 计算节拍线位置
    for i, timing in enumerate(filtered_timings):
        start_beat = max(timing[0], origin)
        speeded_beats = timing[2] * timing[4]
        note_value_per_beat = timing[3] / timing[4]

        # 根据拍号规则计算重拍位置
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

        # 计算每一拍的位置
        if 'beats' in custom_lines:
            positions = repeat_line_positions(custom_lines['beats'], start_beat,
                                               timing[2], timing[4], next_start_beat,
                                               include_intro=i == 0, left=axis_left if i == 0 else 0)
            beat_positions.extend(format_number(position) for position in positions)
            current_beat = next_start_beat
            continue

        if i == 0:
            step = 4/note_value_per_beat
            beat_forward = -step
            while beat_forward >= axis_left-1e-9:
                (gray_beat_positions if note_value_per_beat >= 8 else beat_positions).append(
                    format_number(beat_forward))
                beat_forward -= step

        while current_beat + 0.02 < next_start_beat:
            if note_value_per_beat >= 8:
                gray_beat_positions.append(format_number(current_beat))
            else: 
                beat_positions.append(format_number(current_beat))
            current_beat += 4 / note_value_per_beat


    # 创建SVG绘图对象，设置黑色背景
    measure_set = set(measure_positions)
    dwg = svgwrite.Drawing(profile='tiny', size=(f'{total_length}px', '48px'), debug=False)
    dwg.attribs['data-rhythm-layout-version'] = '3'
    dwg.attribs['data-render-version'] = str(int(version))
    dwg.attribs['data-a192'] = str(int(a192))
    dwg.attribs['data-audio-duration-ms'] = ('none' if audio_duration_ms is None else format(float(audio_duration_ms), '.12g'))
    dwg.attribs['data-audio-source-signature'] = audio_signature
    dwg.add(dwg.rect(insert=(0, 0), size=(total_length, '32px'), fill='black'))

    # 绘制时间轴，每12px一个小圆点
    for i in range(0, int(total_length), 12): 
        pos_beat = i / 48 
        if pos_beat-left_extension not in measure_set:
            dwg.add(dwg.circle(center=(i, 12), r=0.4, fill='white'))

    # 绘制小节线
    for beat in measure_positions:
        pos = f"{(drawing_origin+beat-origin)*48}px"
        dwg.add(dwg.line(start=(pos, 2.5), end=(pos, 21.5), stroke=svgwrite.rgb(100, 100, 100, '%'), stroke_width=1))

    # 绘制每一拍的竖线
    for beat in beat_positions:
        pos = f"{(drawing_origin+beat-origin)*48}px"
        if beat not in measure_set:
            dwg.add(dwg.line(start=(pos, 4.5), end=(pos, 7.5), stroke=svgwrite.rgb(100, 100, 100, '%'), stroke_width=0.4))
            dwg.add(dwg.line(start=(pos, 16.5), end=(pos, 19.5), stroke=svgwrite.rgb(100, 100, 100, '%'), stroke_width=0.4))

    for beat in gray_beat_positions:
        pos = f"{(drawing_origin+beat-origin)*48}px"
        if beat not in measure_set:
            dwg.add(dwg.line(start=(pos, 4.5), end=(pos, 7.5), stroke=svgwrite.rgb(80, 80, 80, '%'), stroke_width=0.4))
            dwg.add(dwg.line(start=(pos, 16.5), end=(pos, 19.5), stroke=svgwrite.rgb(80, 80, 80, '%'), stroke_width=0.4))

    # 绘制重拍竖线
    for beat in sub_measure_positions:
        pos = (drawing_origin+beat-origin)*48
        if beat not in measure_set:
            dwg.add(dwg.line(start=(pos, 4), end=(pos, 8), stroke=svgwrite.rgb(100, 100, 100, '%'), stroke_width=0.8))
            dwg.add(dwg.line(start=(pos, 16), end=(pos, 20), stroke=svgwrite.rgb(100, 100, 100, '%'), stroke_width=0.8))

    # 在图片最下方加上白底和黑线，并保存default.svg
    dwg.add(dwg.rect(insert=(0, 24), size=(total_length, 8), fill='white'))
    dwg.add(dwg.line(start=(0, 32.4), end=(total_length, 32.4), stroke='black', stroke_width=0.4))
    default_svg = dwg.tostring() if include_background else None


    # 读取rhythm.txt文件中的内容
    display_plan = preliminary_plan
    note_values_str = [item['value'] for item in display_plan]

    # 归一化音符时值
    note_values = []
    adjusted_note_values = []
    prev_value = note_values_str[0].rstrip('!')
    for note_index, value in enumerate(note_values_str):
        current_value = value
        marked = False
        if value.endswith('!'):
            current_value = value.rstrip('!')
            marked = True
        base_value = _note_fraction(current_value, dotted=True)
        prev_base_value = _note_fraction(prev_value, dotted=True)
        note_values.append(base_value)
        if base_value < prev_base_value:
            processed_value = prev_value
        else:
            processed_value = current_value
        if processed_value == '-':
            processed_value = '1'
        if marked:
            processed_value += "!"
        adjusted_note_values.append(processed_value)
        if not display_plan[note_index]['grace']:
            prev_value = current_value

    # 计算每个音符的位置
    note_positions = [(drawing_origin + beat - anchor_beat) * 48 for beat in entry_beats]
    grace_owner_positions = {note_positions[item['owner']] for item in display_plan if item['grace']}

    def get_color(value):
        return note_color(value)

    # 与普通音符重合的虚线音符不绘制（按多押的 5ms 判定）
    skip_marked = [not entry.get('visible', True) or entry.get('sentinel', False) or bool(display_plan[i]['grace']) for i, entry in enumerate(entries)]
    import json
    from pathlib import Path
    grace_asset = config.assets_dir / 'grace-reference.json'
    if not grace_asset.exists():
        grace_asset = Path(__file__).resolve().parents[2] / 'assets' / 'grace-reference.json'
    grace_reference = json.loads(grace_asset.read_text(encoding='utf-8'))
    def reference_path(index, dx, mirror=False, fill=None, dashed=False, role=None):
        attrs = dict(grace_reference[str(index)])
        path = dwg.path(d=attrs.pop('d'))
        path.update(attrs)
        if fill is not None:
            path['fill'] = fill
        if dashed:
            path['stroke-dasharray'] = '1,1'
        if role:
            path['data-grace-role'] = role
        dx = round(dx, 9)
        path['transform'] = f'translate({dx},0)' + (' scale(-1,1)' if mirror else '')
        center = {0: 923.962, 1: 923.962, 2: 927.935, 3: 927.935,
                  4: 927.935, 5: 927.935, 6: 923.962,
                  7: 927.912, 14: 1348.08, 29: 9429.805}.get(index)
        if center is None:
            dwg.add(path)
            return
        path['data-tile-x'] = round(dx-center if mirror else dx+center, 9)
        if 'fill' not in attrs and fill is None:
            path['fill'] = 'none'
        dwg.add(path)

    display_positions = [(position[0]+left_extension*48, position[1])
                         for position in preliminary_positions]
    if return_grace_positions:
        geometry['_display_positions'] = display_positions
    # 绘制音符
    for pos, value, adjusted_value, hidden in zip(note_positions, note_values_str, adjusted_note_values, skip_marked):
        if hidden:
            continue
        color = get_color(adjusted_value.rstrip('!').rstrip('.').rstrip('~'))

        if adjusted_value.strip('!').endswith('.') or ():  # 判断是否是附点音符
            if value.endswith('!'):  # 判断是否是标记的音符
                outer = dwg.rect(insert=(pos - 4.6, 12 - 4.6), size=(9.2, 9.2), stroke='white', stroke_dasharray='1,1', stroke_width=0.5, transform='rotate(45, {0}, {1})'.format(pos, 12))
                inner = dwg.rect(insert=(pos - 4.1, 12 - 4.1), size=(8.2, 8.2), fill=color, stroke='black', stroke_width=0.5, transform='rotate(45, {0}, {1})'.format(pos, 12))
                outer['data-tile-x'] = inner['data-tile-x'] = round(pos, 9)
                dwg.add(outer); dwg.add(inner)
            else:
                outer = dwg.rect(insert=(pos - 4.6, 12 - 4.6), size=(9.2, 9.2), fill='white', stroke='white', stroke_width=0.5, transform='rotate(45, {0}, {1})'.format(pos, 12))
                inner = dwg.rect(insert=(pos - 4.1, 12 - 4.1), size=(8.2, 8.2), fill=color, stroke='black', stroke_width=0.5, transform='rotate(45, {0}, {1})'.format(pos, 12))
                outer['data-tile-x'] = inner['data-tile-x'] = round(pos, 9)
                dwg.add(outer); dwg.add(inner)
        #elif adjusted_value.strip('!') == '64/5': # 对5:3跳拍的特殊适配
            #if value.endswith('!'):  # 判断是否是标记的音符
                #dwg.add(dwg.circle(center=(pos, 12), r=5.75, stroke='#00CC00', stroke_width=0.7, fill='black', stroke_dasharray='1.004,1.003'))
            #else:
                #dwg.add(dwg.circle(center=(pos, 12), r=5.75, stroke='#00CC00', stroke_width=0.7, fill='black'))
            #dwg.add(dwg.circle(center=(pos, 12), r=5, fill=color))
        else: # 不是附点音符
            if pos in grace_owner_positions:
                reference_path(0, pos-923.962, dashed=value.endswith('!'), role='main-outer')
                reference_path(1, pos-923.962, fill=color, role='main-inner')
            else:
                if value.endswith('!'):  # 判断是否是标记的音符
                    dwg.add(dwg.circle(center=(pos, 12), r=5.75, stroke='white', stroke_width=0.5, fill='black', stroke_dasharray='1.004,1.003'))
                else:
                    dwg.add(dwg.circle(center=(pos, 12), r=5.75, stroke='white', stroke_width=0.5, fill='black'))
                dwg.add(dwg.circle(center=(pos, 12), r=5, fill=color))
            # 判断是否是连音符
        tuplet = tuplet_number(adjusted_value.rstrip('!').rstrip('.'))
        if value.rstrip('!') != '-' and tuplet != 1:  
            dwg.add(dwg.text(str(tuplet), insert=(pos, 14.4), text_anchor='middle', fill='white', font_size='6.4px', font_family='Edwin', font_weight='bold', font_style='italic'))

    # 标注音符时值，使用Exo字体，白底黑字并根据条件设置不同的粗细和颜色
    # Grace symbols are painted over their main symbols, as in the manual reference.
    label_edges = {}
    for i, item in sorted(enumerate(display_plan), key=lambda pair: abs(display_positions[pair[0]][0]-note_positions[pair[1]['owner']])):
        if not item['grace']:
            continue
        x, y = display_positions[i]
        base, _, dashed = note_markers(item['value'])
        number = _note_fraction(base)
        color = note_color(str(number / 2))
        reference_path(2, x-927.935, dashed=dashed, role='outer')
        reference_path(3, x-927.935, fill=color, role='inner')
        tuplet = tuplet_number(number)
        if tuplet == 3:
            reference_path(4, x-927.935)
        elif tuplet != 1:
            dwg.add(dwg.text(str(tuplet), insert=(x, y+1.5), text_anchor='middle', fill='white', font_size='4.3px', font_family='Edwin', font_weight='bold', font_style='italic'))
        before = item['grace'] == 'before'
        # Follow the actual small symbol, not a fixed offset from its owner.
        # Retain the reference 48th label's optical centering and baseline.
        tx = x + (927.912-927.935)
        glyph = {'48': (7, 927.912), '64': (14, 1348.08), '96': (29, 9429.805)}.get(base)
        owner = item['owner']
        main_value = display_plan[owner]['value'].rstrip('!')
        main_width = _label_width(main_value, 5.7, 600 if main_value.endswith('.') else 500)
        width = {'48': 4.106, '64': 4.08, '96': 4.03}.get(base)
        if width is None:
            width = _label_width(base, 3.6, 500)
        edge = label_edges.get((owner, before), note_positions[owner]+(-main_width/2 if before else main_width/2))
        if before:
            tx = min(tx, edge-.4-width/2)
            label_edges[owner, before] = tx-width/2
        else:
            tx = max(tx, edge+.4+width/2)
            label_edges[owner, before] = tx+width/2
        if glyph:
            index, original_center = glyph
            reference_path(index, tx-original_center, role='label')
        else:
            label = dwg.text(base, insert=(tx, 27.96), text_anchor='middle', fill='#7F7F7F', font_family='Exo Medium', font_size='3.6px')
            label['data-grace-role'] = 'label'
            dwg.add(label)
        if before:
            reference_path(5, tx+.023+927.935, mirror=True, role='hook')
        else:
            reference_path(5, tx+.023-927.935, role='hook')

    previous_note_value = note_values_str[0]  # 初始化前一个音符的时值用于判断
    previous_spacing_value = None
    if version:
        note_values_str = adjusted_note_values
    for pos, value, adjusted_value, hidden, spacing_value in zip(note_positions, note_values_str, adjusted_note_values, skip_marked, note_values):
        if hidden:
            continue
        font_weight = 'Exo Medium'
        fill_color = 'black'
        font_size = '5.7px'
        y_position = 30.05
        display_value = value.rstrip('!')
        font_style = 'normal'
        # 附点音符标红
        if value.rstrip('!').endswith('.'):
            font_weight = 'Exo Semibold'
            fill_color = '#dd1313'
            display_value = value.rstrip('!')
        # 标记的软音符使用斜体
        if value.endswith('!'):
            font_style='italic'
        # 时值比 24 分更快时缩小字体为0.8x
        if value.rstrip('!') != '-' and _note_fraction(adjusted_value) >= 25 and adjusted_value != '32.':
            font_size = '4.8px'
            y_position = 29.85
        # 附点32 分特别缩小字体为0.9x
        if value.rstrip('!') in ('32.', '28.') and _note_fraction(adjusted_value, dotted=True) <= 32:
            font_size = '5.4px'
            y_position = 29.98
        # 判断分数，使用灰色字体
        if '/' in value:
            numerator, denominator = map(int, value.rstrip('!').rstrip('.').split('/'))
            fill_color = '#7f7f7f'
            # 当前一个音符的时值快于 16 分时，分子大于 16 或分子分母同时为两位数时在开头添加空格
            if _note_fraction(previous_note_value) >= 17:
                if numerator >= 17 or (numerator >= 10 and denominator >= 10):
                    display_value = '\u3000' + value.rstrip('!')  # 使用全角空格
            # 分子大于 32 且前一个音符的时值快于 32 分时在开头添加两个空格
            if numerator >= 33 and _note_fraction(previous_note_value) >= 33:
                display_value = '\u3000\u3000' + value.rstrip('!')  # 使用全角空格
            # 分子大于 24 时，若分子大于等于 56 或前一个音符的时值快于 16 分时缩小字体
            if numerator >= 25:
                if numerator >= 56 or _note_fraction(previous_note_value) >= 17:
                    font_size = '4.8px'
                    y_position = 29.85
        # 如果是毫秒采音，保留三位有效数字，并使用灰色字体
        if '.' in value and not _note_parts(value)[1]:
            numeric_value = float(_note_fraction(value))
            if numeric_value < 9.995:
                display_value = f"{numeric_value:.2f}"
            else:
                display_value = f"{numeric_value:.1f}"
            if numeric_value < 1.4 or numeric_value > 15:
                font_size = '5.4px'
                y_position = 29.98
            if numeric_value > 18:
                font_size = '4.8px'
                y_position = 29.85
            if numeric_value > 20:
                font_size = '4.2px'
                y_position = 29.72
            if 21.4<numeric_value <22:
                display_value = f" {numeric_value:.1f}"
            if numeric_value < 1:
                display_value = f"4/{4/numeric_value:.2f}"
            fill_color = '#7f7f7f'
        # 如果是伪毫秒采音且开启192分音分度表示，按照192分音的倍数表示
        if ('192/' in value or '96/' in value or '64/' in value or '48/' in value or '32/' in value) and a192 == 1:
            font_size = '5.2px'
            y_position = 29.75
            display_value = f"[{int(192 / _note_fraction(value))}]"
            if _note_fraction(previous_note_value) == 64:
                display_value = f"　[{int(192 / _note_fraction(value))}]"
            if _note_fraction(previous_note_value) == 192:
                display_value = f" 　[{int(192 / _note_fraction(value))}]"
            fill_color = '#7f7f7f'
        if a192 == 1:
            if value == "192":
                display_value = "192 　"
            if value == "64":
                display_value = "64　"
        # 连音符设置
        if value.rstrip('!') != '-':
            tuplet = tuplet_number(value.rstrip('!').rstrip('.'))
            if tuplet != 1:
                font_weight = 'Exo Semibold'
                fill_color = '#7f7f7f'
            if tuplet == 3:
                fill_color = '#2020ff'
            if tuplet == 5:
                fill_color = '#8F2874'
            if tuplet == 7:
                fill_color = '#7C3ED3'
            if tuplet == 9:
                fill_color = '#396E72'

        if previous_spacing_value is not None and previous_spacing_value > 48 and spacing_value <= 32:
            display_value = '\u2002' + display_value
        previous_spacing_value = spacing_value

        # 更新前一个音符的时值
        previous_note_value = value

        if display_value.removeprefix('\u2002') == '8' and pos in grace_owner_positions:
            prefix_shift = _label_width('\u2002', float(font_size.removesuffix('px')), 500)/2 if display_value.startswith('\u2002') else 0
            reference_path(6, pos-923.962+prefix_shift)
        else:
            dwg.add(dwg.text(display_value, insert=(pos, y_position), text_anchor='middle', fill=fill_color, font_family=font_weight, font_size=font_size, font_style=font_style))

    # 保存SVG文件
    if annotate_deviations:
        ms_for_beat = timeline.ms_at_beat
        for entry, beat, pos, hidden in zip(entries, entry_beats, note_positions, skip_marked):
            if hidden or entry.get('source_ms') is None:
                continue
            delta = float(ms_for_beat(beat)) - adjusted_time(config, entry['source_ms'])
            if abs(delta) > 5:
                dwg.add(dwg.text(f'{round(delta):+d}', insert=(pos, 3.5), text_anchor='middle',
                                 fill='#ffb4ab', font_size='3.3px', font_family='sans-serif'))
    return dwg.tostring(), default_svg, sorted({float(beat * 48) / 48 for beat in measure_positions}), geometry
