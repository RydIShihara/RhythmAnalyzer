from rhythm_parser.files import file_transaction, atomic_write
from fractions import Fraction
from rhythm_parser.games.arcaea.aff import note_times
from rhythm_parser.chart.timing import (
    read_timing, TimingIndex, parse_timing_text, set_timing_metadata, format_fraction,
    canonical_note_start
)
from rhythm_parser.chart.rhythm import (
    display_value, UNIT_PER_QUARTER, UNIT_PER_WHOLE, convert_dotted,
    entries_from_values, merge_hidden,
    duration
)
import json
from bisect import bisect_left, bisect_right
from rhythm_parser.chart.editing import remember_sources, available_candidates
from rhythm_parser.games.arcaea.analysis import processed_fraction

def analyze_arcaea(config):
    """Build rhythm_<chart>.txt for an Arcaea chart and update timing."""
    chart = config.chart
    timing_document = read_timing(config.timing_path, infer_note_value=True)
    timing_info = sorted(timing_document.timings())

    print(f'分析 Arcaea 谱面 {chart}，Timing {len(timing_info)} 条')

    raw_notes, offset = note_times(config.aff_path)
    if not raw_notes:
        raise ValueError('Arcaea 谱面没有可提取的音符，原输出已保留')
    note_value = []
    filtered_timings = [(timing[0], timing[1] * timing[4]) for timing in timing_info]
    unique_note_times = [raw_notes[0]]
    for index in range(1, len(raw_notes)):
        if raw_notes[index][0] - unique_note_times[-1][0] > 5:
            unique_note_times.append(raw_notes[index])

    if timing_document.measure_start is not None:
        timeline = TimingIndex(timing_info)
        positions = [timeline.beat_at_ms(time) for time, _ in unique_note_times]
        intervals = ((positions[index]-positions[index-1])/4 for index in range(1, len(positions)))
    else:
        def legacy_intervals():
            timing_index = 0
            for index in range(1, len(unique_note_times)):
                current_time = unique_note_times[index][0]
                previous_time = unique_note_times[index-1][0]
                while (timing_index+1 < len(filtered_timings)
                       and previous_time >= filtered_timings[timing_index+1][0]):
                    timing_index += 1
                interval_beats = 0
                segment_index = timing_index
                while segment_index < len(filtered_timings):
                    timing = filtered_timings[segment_index]
                    bpm = timing[1]
                    start_time = timing[0]
                    next_start = (filtered_timings[segment_index+1][0]
                                  if segment_index+1 < len(filtered_timings) else current_time)
                    end_time = next_start
                    if previous_time >= end_time:
                        segment_index += 1
                        continue
                    if previous_time >= start_time:
                        start_time = previous_time
                    if end_time > current_time:
                        end_time = current_time
                    if start_time >= current_time:
                        break
                    interval_beats += (end_time-start_time)/(240000/bpm)
                    if next_start >= current_time:
                        break
                    segment_index += 1
                yield interval_beats
        intervals = legacy_intervals()
    for index, interval in enumerate(intervals, 1):
        value = processed_fraction(interval)
        is_marked = unique_note_times[index-1][1]
        if value >= Fraction(1, 256):
            note_value.append(display_value(value) + ('!' if is_marked else ''))
    note_value.append('-!' if unique_note_times[-1][1] else '-')
    print(f'Arcaea 时值分析完成，音符 {len(note_value)} 个，首尾时间 {raw_notes[0][0]} / {raw_notes[-1][0]} ms')
    return commit_analysis(config, timing_document, note_value, start=raw_notes[0][0])


def analyze_phi(config):
    """Quantize the Phigros chart into rhythm_<chart>.txt and update timing."""
    chart = config.chart
    from rhythm_parser.games.phigros.phi import read
    from rhythm_parser.games.phigros.analysis import analyze_phi_notes
    from rhythm_parser.games.phigros.quantization import configured_fallback
    main, notes = read(config.phi_path)
    bpm = float(main)
    timing_path = config.timing_path
    timing_document = (read_timing(timing_path) if timing_path.exists() else
                       parse_timing_text(f'timing(0,{bpm},4);', timing_path))
    coordinates, note_value = analyze_phi_notes(
        notes, main, fallback_grid=configured_fallback(config),
        timings=timing_document.display_events(), offset=timing_document.offset)
    if not coordinates:
        raise ValueError('Phi chart contains no enabled notes')
    absolute_times = [coordinate*1875-Fraction(timing_document.offset) for coordinate in coordinates]
    print(f'Phigros 时值分析完成，音符 {len(note_value)} 个，首尾坐标 {coordinates[0]} / {coordinates[-1]}')
    return commit_analysis(config, timing_document, note_value, start=round(absolute_times[0]))


def commit_analysis(config, document, values, *, start):
    paths = [config.rhythm_path, config.timing_path]
    if not config.is_phi:
        paths.append(config.aff_path)
    from rhythm_parser.runtime import check_cancelled
    check_cancelled()
    with file_transaction(paths):
        # Analysis owns the generated spacing: timing edits must change rhythm,
        # instead of preserving the old authored variable-tempo sequence.
        entries = entries_from_values(values)
        ordinary = [item for item in available_candidates(config) if item['type'] == 'normal']
        if len(ordinary) != len(entries):
            raise ValueError('分析音符数量与来源不匹配，原输出已保留')
        for entry, item in zip(entries, ordinary):
            entry.update(source_ms=item['time'], source_id=item['id'])
            if config.is_phi and item.get('dashed'):
                entry['value'] = entry['value'].rstrip('!')+'!'
        merged = merge_hidden(entries)
        hidden_end = not merged[-1].get('visible', True)
        entries = [entry for entry in merged if entry.get('visible', True)]
        if not entries:
            raise ValueError('隐藏记录未保留任何显示音符')
        if hidden_end:
            entries[-1]['value'] = '-' + ('!' if entries[-1]['value'].endswith('!') else '')
        if not config.is_phi:
            from rhythm_parser.games.arcaea.aff import note_times
            marked_times = sorted(time for time, flag in note_times(config.aff_path)[0] if flag)
            for entry in entries:
                if not entry.get('sentinel'):
                    marked = bisect_left(marked_times, entry['source_ms']) < bisect_right(marked_times, entry['source_ms']+5)
                    entry['value'] = entry['value'].rstrip('!') + ('!' if marked else '')
        rhythm_values = [entry['value'] for entry in entries]
        entries_from_values(rhythm_values)
        rhythm_text = json.dumps(rhythm_values, ensure_ascii=False)
        timing_text = set_timing_metadata(canonical_note_start(document,start=start), {'offset': document.offset_position})
        if not config.is_phi:
            timing_text = set_timing_metadata(timing_text, {'rhythm_lead': format_fraction(document.rhythm_lead)})
        checked = parse_timing_text(timing_text, config.timing_path)
        if any(':' in (e.position or '') for e in (document.raw_events or document.events)):
            if [e.timestamp_ms for e in checked.raw_events] != [e.timestamp_ms for e in document.raw_events]:
                raise ValueError('重新分析将改变拍位置的第一小节基准；请先明确第一小节起点，原文件已保留')
        check_cancelled()
        for path, text in ((config.timing_path, timing_text), (config.rhythm_path, rhythm_text)):
            atomic_write(path, text)
        remember_sources(config, entries)
    return [entry['value'] for entry in entries]
