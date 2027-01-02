"""Build live rhythm previews without changing the chart outputs."""
from bisect import bisect_right
from dataclasses import replace
from fractions import Fraction
from functools import lru_cache
from itertools import count
from urllib.parse import quote

from rhythm_parser.config import load_config
from rhythm_parser.chart.timing import (
    parse_timing_text, read_timing, chart_first_note_beat,
    first_note_beat, measure_origin
)
from rhythm_parser.chart.editing import (
    hydrate, layout, adjusted_time, source_kind, candidate_gap_value, candidate_split,
    value_for_duration, source_interval_ratio,
    is_normal_source, bind_durations, phi_timing_rhythm_plan
)
from rhythm_parser.chart.rhythm import (
    revision, duration, duration_metadata, source_note_value
)
from rhythm_parser.render.audio import playback_hits
from rhythm_parser.render.strip import build_strip, note_color


def phi_preview_value_maps(fit, notes, fallback, all_values=None):
    from rhythm_parser.games.phigros.analysis import build_fit_context, timing_mapped_fit

    def by_time(values):
        return {float(coordinate * 1875): value for coordinate, value in values.items()}

    normal = by_time(fit['values'])
    # Visibility edits do not change the fit that includes every source note.
    if all_values is not None:
        return normal, all_values
    if not any(note.state == 'hidden' for note in notes):
        return normal, normal
    all_context = build_fit_context(notes, fit['main_bpm'], fallback_grid=fallback, include_hidden=True)
    _, values = timing_mapped_fit(all_context, fit['timings'], fit['timing_offset'])
    return normal, by_time(values)


def editor_value(entry, original_ms, normal, all_values):
    if original_ms != entry.get('source_duration_ms'):
        return None
    pool = normal if is_normal_source(entry) else all_values
    return pool.get(entry.get('source_ms'))


def candidate_value(item, normal, all_values):
    return (normal if item['type'] == 'normal' else all_values).get(item['time'])


def preview_candidates(config, kind, entries, available, omitted, timeline, beats, phi_context, *,
                       normal_values, all_values, anchor, origin,
                       interactive_notes):
    """Build the interactive candidate list; read-only.

    Candidate construction split out of ``build_preview``: the inputs are the
    hydrated entries, the omitted candidates, the one shared TimingIndex and
    layout, the Phigros fit context and the two value maps; the output is the
    ``candidates`` response list (empty when ``interactive_notes`` is false).
    The interval decisions are the same single implementations the mutating
    ``insert_candidate`` uses — ``candidate_gap_value`` for head/tail gaps and
    ``candidate_split`` (source_interval_ratio + split_source_interval) for a
    middle split — plus the windowed Phigros visibility plan for hidden
    coordinates.  Per candidate only bisect lookups and the local plan run;
    no candidate rescans the chart or rebuilds the timeline.
    """
    from rhythm_parser.games.phigros.insertion import (
        coordinate_group, is_drag_group, plan_visibility_change
    )
    if not interactive_notes or not omitted:
        return []
    source_entries = entries[:-1] if entries[-1].get('sentinel') else entries
    source_beats = beats[:len(source_entries)]
    # source_ms 为 None 的行按 +inf 参与二分（排在候选之后），避免定位时抛裸
    # TypeError；缺来源时间的行在下方取值处显式拒绝。
    source_times = phi_context['source_times'] if phi_context else [entry['source_ms'] if entry.get('source_ms') is not None else float('inf')
                    for entry in source_entries]
    all_times = [item['time'] for item in available]
    normal_times = [item['time'] for item in available if item['type'] == 'normal']
    editable = []
    for item in sorted(omitted, key=lambda candidate: float(candidate['time'])):
        raw = float(item['time'])
        index = bisect_right(source_times, raw+1e-4)
        reference = adjusted_time(config, raw)
        insertion_value = source_ratio = None
        formal_left_duration = formal_right_duration = None
        coordinate = Fraction(item['id'].removeprefix('phi:')) if kind == 'phi' else None
        if kind == 'phi' and item['type'] == 'hidden':
            if 0 < index < len(source_entries):
                source_ratio = source_interval_ratio(config, timeline, raw, source_entries[index-1], source_entries[index])
            planned = plan_visibility_change(phi_context, entries, coordinate, True, preview_only=True)
            beat = float(planned['candidate_beat'])
            planned_value = planned['candidate_value']
            formal_left_duration = planned.get('formal_left_duration')
            formal_right_duration = planned.get('formal_right_duration')
            if planned_value and planned_value.rstrip('!') != '-':
                insertion_value = planned_value.rstrip('!')
        else:
            if index == 0:
                if source_entries[0].get('source_ms') is None:
                    raise ValueError('候选缺少来源时间，无法计算拍位')
                insertion_value = candidate_gap_value(config, timeline, raw,
                                                      source_entries[0]['source_ms'], before=True)
                beat = source_beats[0]-float(duration(insertion_value))
            elif index == len(source_entries):
                # 末尾候选的间隔只能取自最后一个业务行的来源时间：缺来源时间
                # 时既不能虚构时间，也不能把间隔按 0 计算而触发
                # value_for_duration(0) 的误导性 ValueError，显式拒绝。
                if source_entries[-1].get('source_ms') is None:
                    raise ValueError('候选缺少来源时间，无法计算拍位')
                insertion_value = candidate_gap_value(config, timeline, raw,
                                                      source_entries[-1]['source_ms'], before=False)
                beat = source_beats[-1]+float(duration(insertion_value))
            else:
                previous, following = source_entries[index-1], source_entries[index]
                if previous.get('source_ms') is None or following.get('source_ms') is None:
                    raise ValueError('候选缺少来源时间，无法计算拍位')
                left_duration, right_duration, source_ratio = candidate_split(config, timeline, previous, following, raw)
                if kind != 'arcaea':
                    insertion_value = value_for_duration(right_duration)
                beat = source_beats[index-1]+float(left_duration)
        anchor_index = 0 if index == 0 else min(index-1, len(source_entries)-1)
        anchor_gap = beat-source_beats[anchor_index]
        duration_times = normal_times if item['type'] == 'normal' else all_times
        following = bisect_right(duration_times, raw+5)
        next_time = duration_times[following] if following < len(duration_times) else None
        actual_duration = max(0,next_time-raw) if next_time is not None else None
        actual_duration_data = duration_metadata(timeline, reference, actual_duration, kind)
        actual_beats = actual_duration_data['duration_beats']
        coordinate_notes = coordinate_group(phi_context['fit'], coordinate) if kind == 'phi' else ()
        hidden_drag = kind == 'phi' and item['type'] == 'hidden' and is_drag_group(coordinate_notes)
        source_value = candidate_value(item, normal_values, all_values) or ''
        if not source_value and not hidden_drag:
            source_value = source_note_value(actual_beats, kind) or ''
        value = insertion_value if kind != 'arcaea' and insertion_value else source_value
        display_value = (source_value if hidden_drag else value) or ''
        editable.append({**item, 'time': reference, 'beat': beat, 'x': (origin+beat-anchor)*48,
                         'anchor_index': anchor_index,
                         'right_index': index if index < len(source_entries) else None,
                         'anchor_gap': anchor_gap, 'source_ratio': float(source_ratio) if source_ratio is not None else None,
                         **({'formal_left_duration': float(formal_left_duration),
                             'formal_right_duration': float(formal_right_duration)}
                            if formal_left_duration is not None and formal_right_duration is not None else {}),
                         'dashed': item.get('dashed', item.get('type') != 'normal'),
                         **actual_duration_data,
                         'value': value, 'duration_value': value, 'source_value': source_value,
                         **({'display_value': display_value}
                            if hidden_drag else {}),
                         'insertion_value': kind != 'arcaea' and insertion_value is not None,
                         'color': note_color(display_value or '-'),
                         'delta_ms': float(timeline.ms_at_beat(beat))-reference})
    return editable


# Keep only the most recent interactive snapshot for each of four active charts.
@lru_cache(maxsize=4)
def _snapshot(job):
    return {}


_versions = count(1)


def _input_stamp(config):
    paths = (config.processed_path, config.chart_dir / 'config.txt', config.timing_path)
    if config.is_maimai:
        paths += (config.original_path,)
    return tuple((st.st_mtime_ns, st.st_size) for st in (p.stat() for p in paths if p.exists()))


def edit_inputs(job, config, payload):
    slot = _snapshot(job)
    previous = slot.get('data')
    if (previous and previous['preview_id'] == payload.get('preview_id')
            and previous['revision'] == payload.get('revision')
            and previous['source'] == payload['source']
            and slot.get('text') and slot['text'] == payload.get('timing_text')
            and slot.get('stamp') == _input_stamp(config)):
        return dict(entries=[row.copy() for row in slot['entries']],
                    available=list(slot['available']), context=slot['context'])
    return {}


def preview_response(job, data, base=None):
    slot = _snapshot(job)
    previous = slot.get('data')
    data['preview_id'] = next(_versions)
    slot['data'] = data
    if not previous or previous['preview_id'] != base:
        return data
    patch = {key: value for key, value in data.items()
             if key != 'editor_notes' and (key in ('version', 'volume') or previous.get(key) != value)}
    if 'notes' in patch:
        patch['hit_patch'] = _changed_range(previous['notes'], patch.pop('notes'))
    patch['row_patch'] = _changed_range(previous['editor_notes'], data['editor_notes'], indexed=True)
    return patch


def _changed_range(old, new, *, indexed=False):
    def equal(left, right, ignore_index=False):
        if not indexed or not ignore_index or left.get('index') is None or right.get('index') is None:
            return left == right
        if len(left)-('index' in left) != len(right)-('index' in right):
            return False
        return all(key == 'index' or key in right and right[key] == value
                   for key, value in left.items())

    first = 0
    while first < min(len(old), len(new)) and equal(old[first], new[first]):
        first += 1
    left, right = len(old), len(new)
    while left > first and right > first:
        if not equal(old[left-1], new[right-1], left != right):
            break
        left -= 1
        right -= 1
    return [first, left-first, new[first:right]]


def edited_preview(root, directory, chart, options, payload, job, saved, result):
    text = result.get('timing_text', payload.get('timing_text'))
    data = build_preview(root, directory, chart, options, text, interactive_notes=True, saved=saved, slot=_snapshot(job))
    base = payload.get('preview_id') if 'context' in saved else None
    return preview_response(job, data, base)


def live_preview(root, directory, chart, options, payload, job):
    with job.lock:
        if job.state['status'] == 'running':
            raise ValueError('当前谱面正在处理，完成后可继续预览')
        interactive = bool(payload.get('interactive_notes'))
        data = build_preview(root, directory, chart, options, payload.get('text'), interactive_notes=interactive,
                             slot=_snapshot(job) if interactive else None)
        return preview_response(job, data) if interactive else data


def build_preview(root, directory, chart, options, text=None, *, interactive_notes=False, saved=None, slot=None):
    rhythm = directory / f'rhythm_{chart}.txt'
    if not rhythm.exists():
        raise ValueError('请先依次完成「处理谱面」和「分析节奏」，再预览节奏条')
    rhythm_revision = revision(rhythm)
    if text is None:
        text = (directory / f'timing_{chart}.txt').read_text(encoding='utf-8-sig')
    document = parse_timing_text(text)
    config = replace(load_config(root / 'config.txt'), folder=directory.name, chart=chart,
                     source=options.get('source', 'auto'))
    timeline = document.timeline(config)
    if document.measure_start is not None or 'first_note_beat' not in options:
        first = chart_first_note_beat(config, document, timeline)
    else:
        first = Fraction(str(options['first_note_beat']))
    selected_config = replace(config, folder=directory.name, chart=chart,
                              **{**options, 'first_note_beat': first})
    selected_config = replace(selected_config, offset=document.offset, offset_position=document.offset_position,
                              first_note_beat_set=True)
    kind = source_kind(selected_config)
    if saved:
        entries = saved['entries']
        available = saved['available']
        bind_durations(entries, [item['time'] for item in available if item['type'] == 'normal'], available)
    else:
        entries, available = hydrate(selected_config, document, persist=kind != 'phi')
    planned_entries = None
    if not saved and kind == 'phi' and selected_config.timing_path.is_file():
        saved_document = read_timing(selected_config.timing_path)
        planned_entries, _, _, _, _ = phi_timing_rhythm_plan(
            selected_config, saved_document, document, entries)
        if planned_entries is not None:
            entries = planned_entries
    represented = {entry.get('source_id') for entry in entries if entry.get('source_id')}
    omitted = [item for item in available if item['id'] not in represented]
    previous = slot.get('data') if saved and slot and 'context' in saved else None
    normal_values, all_values = {}, {}
    beats = layout(selected_config, document, entries, timeline)
    phi_context = None
    if kind == 'phi' and interactive_notes:
        from rhythm_parser.games.phigros.insertion import build_context
        from rhythm_parser.games.phigros.phi import read
        from rhythm_parser.games.phigros.quantization import configured_fallback
        bpm, fit_notes = read(selected_config.phi_path)
        fallback = configured_fallback(selected_config)
        phi_context = build_context(selected_config, fit_notes, bpm, fallback_grid=fallback,
                                    entries=entries, timeline=timeline, baseline_layout=beats,
                                    timings=tuple(document.display_events()), offset=document.offset)

        normal_values, all_values = phi_preview_value_maps(
            phi_context['fit'], fit_notes, fallback, slot['all_values'] if previous else None)
    anchor = first_note_beat(selected_config, document, first, timeline)
    origin = measure_origin(first)
    ms_for_beat = timeline.ms_at_beat
    from rhythm_parser.chart.rhythm import visible_source_durations
    source_durations = visible_source_durations(entries)
    editor_notes = []
    old_rows = {n['source_id']: n for n in previous['editor_notes']} if previous else {}
    for index, (entry, beat) in enumerate(zip(entries, beats)):
        if entry.get('sentinel'):
            continue
        source_ms = entry.get('source_ms')
        reference = adjusted_time(selected_config, source_ms) if source_ms is not None else None
        original_ms = source_durations[index]
        reference_value = editor_value(entry, original_ms, normal_values, all_values)
        old = old_rows.get(entry.get('source_id'))
        if (old and old['source_ms'] == reference and old['duration_ms'] == original_ms
                and old['beat'] == beat and old['origin'] == entry.get('origin')
                and old['value'] == entry['value'].rstrip('!') and old['dashed'] == entry['value'].endswith('!')
                and (kind != 'phi' or reference_value == old['duration_value'])):
            editor_notes.append(dict(old, index=index))
            continue
        original_duration = (duration_metadata(timeline, reference, original_ms, kind)
                             if reference is not None else
                             duration_metadata(timeline, 0, None, kind))
        original_beats = original_duration['duration_beats']
        delta = float(ms_for_beat(beat))-reference if reference is not None else 0
        editor_notes.append(dict(index=index, beat=beat,
                                 value=entry['value'].rstrip('!'), dashed=entry['value'].endswith('!'),
                                 color=note_color(entry['value'].rstrip('!').strip('@')),
                                 selected=entry.get('visible', True), source_id=entry.get('source_id'),
                                 origin=entry.get('origin'),
                                 **original_duration,
                                 **({'source_value': reference_value or ''}
                                    if kind == 'phi' and entry.get('origin') == 'drag' else {}),
                                 duration_value=reference_value or source_note_value(original_beats, kind),
                                 delta_ms=delta, source_ms=reference))
    editable = preview_candidates(
        selected_config, kind, entries, available, omitted, timeline, beats, phi_context,
        normal_values=normal_values, all_values=all_values,
        anchor=anchor, origin=origin, interactive_notes=interactive_notes)
    hits = playback_hits(selected_config)
    audio = []
    audio_paths = []
    for name in (selected_config.note_audio_path.name,'base.ogg','base.mp3','base.wav'):
        path = directory/name
        if path.is_file():
            audio_paths.append(path)
            audio.append(dict(name=name,label='打击音' if name.startswith('note_') else '原曲',
                              kind='generated' if name.startswith('note_') else 'music',
                              url=f'/artifact?folder={quote(directory.name)}&chart={chart}&name={quote(name)}'))
    from rhythm_parser.render.media import audio_duration
    audio_ends = [audio_duration(path) for path in audio_paths]
    estimate = max([float(ms_for_beat(beats[-1]))/1000+2] + [end+2 for end in audio_ends]
                   + [time/1000+2 for time,_ in hits]
                   + [adjusted_time(selected_config, item['time'])/1000+2 for item in omitted])
    viewport_width = 400
    result = build_strip(selected_config, document, editor_notes, timeline=timeline,
                         entry_beats=beats, audio_end_ms=estimate*1000, viewport_width=viewport_width,
                         extra_beats=[item['beat'] for item in editable], anchor_beat=anchor)
    for item in editable:
        item['x'] += (result['drawing_origin']-origin)*48
    result.update(audio_ends=audio_ends, first_note_beat_value=float(first),
                audio=audio,volume=selected_config.volume,duration=estimate,folder=directory.name,chart=chart,source=kind,
                revision=rhythm_revision,notes=[[time,kind] for time,kind in hits],
                sounds={name:f'/sound?name={name}' for name in ('tap.wav','arc.wav','drag.ogg','flick.ogg','click.ogg')},
                candidates=editable)
    if slot is not None:
        slot.update(entries=entries, available=available, context=phi_context, text=text if planned_entries is None else None,
                    stamp=_input_stamp(selected_config), all_values=all_values)
    return result
