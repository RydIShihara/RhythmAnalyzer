"""Build live rhythm previews without changing the chart outputs."""
from bisect import bisect_right
from dataclasses import dataclass, replace
from fractions import Fraction
from urllib.parse import quote

from rhythm_parser.config import load_config
from rhythm_parser.chart.timing import (
    parse_timing_text, read_timing, chart_first_note_beat, TimingIndex,
    first_note_beat, measure_origin
)
from rhythm_parser.chart.editing import (
    hydrate, layout, adjusted_time, source_kind, split_source_interval, source_interval_ratio,
    value_for_duration,
    is_normal_source
)
from rhythm_parser.chart.rhythm import (
    revision, duration, merge_hidden,
    source_note_value
)
from rhythm_parser.chart.grace import grace_display
from rhythm_parser.render.audio import playback_hits
from rhythm_parser.render.svg import render_svg, note_color


def phi_timing_rhythm_plan(config, old_document, document):
    """Return an in-memory rhythm update for a Phigros Timing change."""
    from dataclasses import replace
    from rhythm_parser.chart.editing import hydrate, preserve_markers
    from rhythm_parser.chart.rhythm import duration, note_markers
    from rhythm_parser.games.phigros.phi import read
    from rhythm_parser.games.phigros.analysis import analyze_phi_notes, timing_mapping_signature
    from rhythm_parser.games.phigros.quantization import configured_fallback

    old_timings, new_timings = old_document.display_events(), document.display_events()
    if timing_mapping_signature(old_timings, old_document.offset) == \
            timing_mapping_signature(new_timings, document.offset):
        return None, 0, 0, 0, 0
    main, notes = read(config.phi_path)
    fallback_grid = configured_fallback(config)
    old_coordinates, old_values = analyze_phi_notes(
        notes, main, fallback_grid=fallback_grid, timings=old_timings, offset=old_document.offset)
    new_coordinates, new_values = analyze_phi_notes(
        notes, main, fallback_grid=fallback_grid, timings=new_timings, offset=document.offset)
    old_auto = dict(zip(old_coordinates, old_values))
    new_auto = dict(zip(new_coordinates, new_values))
    old_config = replace(config, offset=old_document.offset,
                         offset_position=old_document.offset_position)
    entries, _ = hydrate(old_config, old_document, persist=False)
    updates = preserved = unchanged = unknown = 0
    source_entries = [entry for entry in entries if not entry.get('sentinel')]
    old_pairs = set(zip(old_coordinates, old_coordinates[1:]))
    for index, entry in enumerate(source_entries):
        if not entry.get('visible', True):
            continue
        source_id = entry.get('source_id', '')
        if not source_id.startswith('phi:'):
            unknown += 1
            continue
        coordinate = Fraction(source_id.removeprefix('phi:'))
        if index + 1 >= len(source_entries):
            continue
        next_id = source_entries[index + 1].get('source_id', '')
        if not next_id.startswith('phi:') or (coordinate, Fraction(next_id.removeprefix('phi:'))) not in old_pairs:
            unknown += 1
            continue
        old_value, new_value = old_auto.get(coordinate), new_auto.get(coordinate)
        if old_value is None or new_value is None:
            unknown += 1
            continue
        if duration(entry['value']) == duration(old_value):
            updated_value = preserve_markers(note_markers(new_value)[0], entry['value'])
            if updated_value != entry['value']:
                entry['value'] = updated_value
                updates += 1
            else:
                unchanged += 1
        else:
            preserved += 1
    return entries, updates, preserved, unchanged, unknown


def phi_value_parameters(config):
    from rhythm_parser.games.phigros.phi import read
    from rhythm_parser.games.phigros.quantization import configured_fallback
    bpm, notes = read(config.phi_path)
    return bpm, configured_fallback(config), tuple(notes)


def phi_preview_value_maps(parameters, available, *, need_normal, normal_context=None,
                           timings=None, offset=0):
    from rhythm_parser.games.phigros.analysis import build_fit_context, timing_mapped_fit
    bpm, fallback, notes = parameters
    all_context = build_fit_context(notes, bpm, fallback_grid=fallback, include_hidden=True)
    _, mapped_all_values = timing_mapped_fit(all_context, timings, offset)
    all_values = {float(coordinate*1875): value
                  for coordinate, value in mapped_all_values.items()}
    if not need_normal:
        return {}, all_values
    normal_notes = tuple(note for note in notes if note.state != 'hidden')
    if normal_notes == notes:
        return all_values, all_values
    normal_context = normal_context or build_fit_context(normal_notes, bpm, fallback_grid=fallback)
    _, mapped_normal_values = timing_mapped_fit(normal_context, timings, offset)
    normal_values = {float(coordinate*1875): value
                     for coordinate, value in mapped_normal_values.items()}
    return normal_values, all_values


@dataclass
class PreviewValues:
    revision: str
    entries: list
    available: list
    omitted: list
    parameters: tuple | None
    timings: tuple | None = None
    offset: int = 0

    def maps(self, normal_context=None):
        if self.parameters is None:
            return {}, {}
        need_normal = (any(item['type'] == 'normal' for item in self.omitted) or
                       any(is_normal_source(entry) for entry in self.entries))
        return phi_preview_value_maps(self.parameters, self.available, need_normal=need_normal,
                                      normal_context=normal_context, timings=self.timings,
                                      offset=self.offset)

    def calculate(self):
        from rhythm_parser.chart.rhythm import visible_source_durations
        normal, all_values = self.maps()
        source_durations = visible_source_durations(self.entries)
        return dict(revision=self.revision,
                    editor={i: value for i, entry in enumerate(self.entries)
                            if (value := editor_value(entry, source_durations[i],
                                                      normal, all_values))},
                    candidates={item['id']: [value, note_color(value)] for item in self.omitted
                                if (value := candidate_value(item, normal, all_values))})


def editor_value(entry, original_ms, normal, all_values):
    if original_ms != entry.get('source_duration_ms'):
        return None
    pool = normal if is_normal_source(entry) else all_values
    return pool.get(entry.get('source_ms'))


def candidate_value(item, normal, all_values):
    return (normal if item['type'] == 'normal' else all_values).get(item['time'])


def build_preview(root, directory, chart, options, text=None, *, interactive_notes=False, defer_values=False,
                  values_only=False, reuse_background=False, snapshot_only=False):
    rhythm = directory / f'rhythm_{chart}.txt'
    if not rhythm.exists():
        raise ValueError('Please analyze the chart before previewing')
    rhythm_revision = revision(rhythm)
    text = text if text is not None else (directory / f'timing_{chart}.txt').read_text(encoding='utf-8-sig')
    document = parse_timing_text(text)
    timings = document.display_timings()
    fit_timings = tuple(document.display_events())
    timeline = TimingIndex(timings) if not values_only else None
    anchor_timeline = timeline
    config = load_config(root / 'config.txt')
    if values_only:
        first = Fraction(0)
    elif document.measure_start is not None or 'first_note_beat' not in options:
        first = chart_first_note_beat(config, document, timeline)
    else:
        first = Fraction(str(options['first_note_beat']))
    selected_config = replace(config, folder=directory.name, chart=chart,
                              **{**options, 'first_note_beat': first})
    selected_config = replace(selected_config, offset=document.offset, offset_position=document.offset_position,
                              first_note_beat_set=True)
    kind = source_kind(selected_config)
    entries, available = hydrate(selected_config, document,
                                 persist=not values_only and kind != 'phi')
    if kind == 'phi' and selected_config.timing_path.is_file():
        saved_document = read_timing(selected_config.timing_path)
        planned_entries, _, _, _, _ = phi_timing_rhythm_plan(
            selected_config, saved_document, document)
        if planned_entries is not None:
            entries = planned_entries
    pending_values = kind == 'phi' and interactive_notes and defer_values
    represented = {entry.get('source_id') for entry in entries if entry.get('source_id')}
    omitted = [item for item in available if item['id'] not in represented]
    parameters = (phi_value_parameters(selected_config)
                  if kind == 'phi' and (values_only or (interactive_notes and not pending_values)) else None)
    values = PreviewValues(rhythm_revision, entries, available, omitted, parameters,
                           fit_timings, document.offset)
    if values_only:
        return values if snapshot_only else values.calculate()

    beats = layout(selected_config, document, entries, timeline)
    phi_context = None
    if kind == 'phi' and interactive_notes:
        from rhythm_parser.games.phigros.insertion import build_context
        bpm, fallback, fit_notes = parameters or phi_value_parameters(selected_config)
        phi_context = build_context(selected_config, document, fit_notes, bpm, fallback_grid=fallback,
                                    entries=entries, timeline=timeline, baseline_layout=beats,
                                    timings=fit_timings, offset=document.offset)

    normal_values, all_values = values.maps(phi_context['fit'] if phi_context else None)
    anchor = first_note_beat(selected_config, document, first, anchor_timeline)
    origin = measure_origin(first)
    ms_for_beat = timeline.ms_at_beat
    from rhythm_parser.chart.rhythm import duration_metadata, visible_source_durations
    source_durations = visible_source_durations(entries)
    editor_notes = []
    displayed = merge_hidden(entries) if interactive_notes else []
    display_plan = grace_display(displayed) if displayed else []
    for index, (entry, beat) in enumerate(zip(displayed, beats)):
        if entry.get('sentinel'):
            continue
        source_ms = entry.get('source_ms')
        reference = adjusted_time(selected_config, source_ms) if source_ms is not None else None
        original_ms = source_durations[index]
        original_duration = (duration_metadata(timeline, reference, original_ms, kind)
                             if reference is not None else
                             duration_metadata(timeline, 0, None, kind))
        original_beats = original_duration['duration_beats']
        reference_value = editor_value(entry, original_ms, normal_values, all_values)
        delta = float(ms_for_beat(beat))-reference if reference is not None else 0
        editor_notes.append(dict(index=index, beat=beat, x=(origin+beat-anchor)*48,
                                 display_x=(origin+beat-anchor)*48, display_y=12,
                                 grace=display_plan[index]['grace'],
                                 value=entry['value'].rstrip('!'), dashed=entry['value'].endswith('!'),
                                 color=note_color(entry['value'].rstrip('!').rstrip('.')),
                                 selected=entry.get('visible', True), source_id=entry.get('source_id'),
                                 origin=entry.get('origin'),
                                 **original_duration,
                                 **({'source_value': reference_value or '', 'display_source_value': True}
                                    if kind == 'phi' and entry.get('origin') == 'drag' else {}),
                                  duration_value=(reference_value or
                                                  (entry['value'].rstrip('!') if pending_values else
                                                   source_note_value(original_beats, kind))),
                                  saved_value=bool(pending_values and not reference_value),
                                 delta_ms=delta, source_ms=reference))
    editable = []
    source_entries = entries[:-1] if entries[-1].get('sentinel') else entries
    source_beats = beats[:len(source_entries)]
    source_times = [entry.get('source_ms', float('inf')) for entry in source_entries]
    all_times = [item['time'] for item in available]
    normal_times = [item['time'] for item in available if item['type'] == 'normal']
    for item in sorted(omitted, key=lambda candidate: float(candidate['time'])) if interactive_notes else []:
        raw = float(item['time'])
        index = bisect_right(source_times, raw+1e-4)
        reference = adjusted_time(selected_config, raw)
        insertion_value = None
        coordinate = Fraction(item['id'].removeprefix('phi:')) if kind == 'phi' else None
        if kind == 'phi' and item['type'] == 'hidden':
            from rhythm_parser.games.phigros.insertion import plan_visibility_change
            planned = plan_visibility_change(
                phi_context, entries, coordinate, True, preview_only=True)
            beat = float(planned['candidate_beat'])
            planned_value = planned['candidate_value']
            if planned_value and planned_value.rstrip('!') != '-':
                insertion_value = planned_value.rstrip('!')
        else:
            if index == 0:
                gap = timeline.beat_at_ms(adjusted_time(selected_config, source_entries[0]['source_ms']))-timeline.beat_at_ms(reference)
                insertion_value = value_for_duration(gap) if kind == 'phi' else source_note_value(gap, kind)
                beat = source_beats[0]-float(duration(insertion_value))
            elif index == len(source_entries):
                gap = timeline.beat_at_ms(reference)-timeline.beat_at_ms(adjusted_time(selected_config, source_entries[-1].get('source_ms', raw)))
                insertion_value = value_for_duration(gap) if kind == 'phi' else source_note_value(gap, kind)
                beat = source_beats[-1]+float(duration(insertion_value))
            else:
                previous, following = source_entries[index-1], source_entries[index]
                ratio = source_interval_ratio(
                    selected_config, timeline, raw, previous, following)
                left_duration, right_duration = split_source_interval(
                    selected_config, duration(previous['value']), ratio)
                if kind == 'phi':
                    insertion_value = value_for_duration(right_duration)
                beat = source_beats[index-1]+float(left_duration)
        duration_times = normal_times if item['type'] == 'normal' else all_times
        following = bisect_right(duration_times, raw+5)
        next_time = duration_times[following] if following < len(duration_times) else None
        actual_duration = max(0,next_time-raw) if next_time is not None else None
        actual_duration_data = duration_metadata(timeline, reference, actual_duration, kind)
        actual_beats = actual_duration_data['duration_beats']
        coordinate_notes = phi_context['fit']['notes_by_coordinate'].get(coordinate, ()) if kind == 'phi' else ()
        hidden_drag = (kind == 'phi' and item['type'] == 'hidden' and bool(coordinate_notes) and
                       all(note.kind == 'drag' for note in coordinate_notes))
        source_value = candidate_value(item, normal_values, all_values) or ''
        if not source_value and not pending_values and not hidden_drag:
            source_value = source_note_value(actual_beats, kind) or ''
        value = insertion_value if kind == 'phi' and insertion_value else source_value
        display_value = (source_value if hidden_drag else value) or ''
        editable.append({**item, 'time': reference, 'beat': beat, 'x': (origin+beat-anchor)*48,
                         'dashed': item.get('dashed', item.get('type') != 'normal'),
                         **actual_duration_data,
                         'value': value, 'duration_value': value, 'source_value': source_value,
                         **({'display_value': display_value, 'display_source_value': True}
                            if hidden_drag else {}),
                         'insertion_value': kind == 'phi' and insertion_value is not None,
                         'color': note_color(display_value or '-'),
                         'delta_ms': float(ms_for_beat(beat))-reference})
    audio = []
    audio_paths = []
    for name in (f'note_{chart}.wav','base.ogg','base.mp3','base.wav'):
        path = directory/name
        if path.is_file():
            audio_paths.append(path)
            audio.append(dict(name=name,label='打击音' if name.startswith('note_') else '原曲',
                              kind='generated' if name.startswith('note_') else 'music',
                              url=f'/artifact?folder={quote(directory.name)}&chart={chart}&name={quote(name)}'))
    hits = playback_hits(selected_config)
    from rhythm_parser.render.media import audio_duration
    audio_ends = [audio_duration(path) for path in audio_paths]
    estimate = max([float(ms_for_beat(beats[-1]))/1000+2] + [end+2 for end in audio_ends]
                   + [time/1000+2 for time,_ in hits]
                   + [adjusted_time(selected_config, item['time'])/1000+2 for item in omitted])
    viewport_width = 400
    rhythm_svg, default_svg, measures, geometry = render_svg(
        selected_config, document, entries, annotate_deviations=True,
        include_background=not reuse_background, timeline=timeline,
        anchor_timeline=anchor_timeline, entry_beats=beats, audio_end_ms=estimate*1000,
        viewport_width=viewport_width, extra_beats=[item['beat'] for item in editable],
        prepared_grace_plan=display_plan if displayed else None, return_grace_positions=True)
    drawing_origin = geometry['origin']
    display_positions = geometry.pop('_display_positions')
    for note in editor_notes:
        note['x'] = (drawing_origin+note['beat']-anchor)*48
        note['display_x'], note['display_y'] = display_positions[note['index']]
    for item in editable:
        item['x'] += (drawing_origin-origin)*48
    if geometry['width'] > 8192:
        from rhythm_parser.render.svg import svg_tiles
        images = {'rhythm_tiles': svg_tiles(rhythm_svg)}
        if default_svg is not None:
            images['default_tiles'] = svg_tiles(default_svg)
    else:
        images = {'rhythm': rhythm_svg}
        if default_svg is not None:
            images['default'] = default_svg
    first_coordinate = origin if document.measure_start is not None else origin + beats[0] - anchor
    measure_base = bisect_right(measures, first_coordinate+1e-6)
    display_events = document.display_timings()
    return dict(**images,events=[list(event[:2])+[float(event[4]),float(timeline.beats[index])]
                                  for index,event in enumerate(display_events)],
                audio=audio,volume=selected_config.volume,duration=estimate,folder=directory.name,chart=chart,source=kind,
                first_note_beat=float(anchor),first_note_beat_value=float(first),measure_origin=origin,
                drawing_origin=drawing_origin,viewport_width=viewport_width, canvas_width=geometry['width'],measures=measures,measure_base=measure_base,
                revision=rhythm_revision,values_pending=pending_values,notes=[[time,kind] for time,kind in hits],
                sounds={name:f'/sound?name={name}' for name in ('tap.wav','arc.wav','drag.ogg','flick.ogg','click.ogg')},
                candidates=editable if interactive_notes else [],editor_notes=editor_notes if interactive_notes else [],
                selected=[],solid=[],warnings=[])
