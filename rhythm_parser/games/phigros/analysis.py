from fractions import Fraction
from functools import lru_cache
from bisect import bisect_left, bisect_right

TIMING_EXACT_MIXED_GRID = {Fraction(0): Fraction(0), Fraction(4): Fraction(4),
                           Fraction(8): Fraction(8), Fraction(12): Fraction(12),
                           Fraction(16, 3): Fraction(16, 3),
                           Fraction(32, 3): Fraction(32, 3)}


def _timing_segments(timings):
    segments = []
    for event in timings or ():
        if hasattr(event, 'timestamp_ms'):
            start = Fraction(event.timestamp_ms)
            rate = Fraction(str(event.bpm)) * Fraction(event.speed)
        else:
            start = Fraction(str(event[0]))
            rate = Fraction(str(event[1])) * Fraction(str(event[4]))
        if segments and segments[-1][1] == rate:
            continue
        segments.append((start, rate))
    if not segments:
        return ()
    merged = [segments[0]]
    for start, rate in segments[1:]:
        if start == merged[-1][0] and rate == merged[-1][1]:
            continue
        merged.append((start, rate))
    return tuple(merged)


def timing_mapping_signature(timings, offset=0):
    segments = _timing_segments(timings)
    rates = tuple(rate for _, rate in segments)
    if not rates:
        return (), Fraction(str(offset))
    if len(set(rates)) == 1:
        return (rates[0],), Fraction(0)
    return segments, Fraction(str(offset))


def timing_map_is_main(timings, main_bpm):
    return all(rate == Fraction(main_bpm) for _, rate in _timing_segments(timings))


def _timing_axes(segments):
    starts = tuple(item[0] for item in segments)
    rates = tuple(item[1] * 32 / 60000 for item in segments)
    prefixes = [starts[0] * rates[0]]
    for index in range(1, len(starts)):
        prefixes.append(prefixes[-1] + (starts[index] - starts[index-1]) * rates[index-1])
    return starts, rates, tuple(prefixes)


def _tick_at_axis(source_ms, starts, rates, prefixes):
    index = bisect_right(starts, source_ms) - 1
    if index < 0:
        return source_ms * rates[0]
    return prefixes[index] + (source_ms - starts[index]) * rates[index]


def timing_mapped_fit(context, timings=None, offset=0):
    """Return target-axis positions and values while retaining the native fit."""
    coordinates, positions, graces = context['fit']
    segments = _timing_segments(timings)
    return _timing_mapped_fit_cached(tuple(coordinates), tuple(positions), tuple(graces),
                                     Fraction(context['main_bpm']), segments,
                                     Fraction(str(offset)))


@lru_cache(maxsize=16)
def _timing_mapped_fit_cached(coordinates, positions, graces, main_bpm, segments, offset):
    axes = _timing_axes(segments) if segments else None
    native_mapped_positions = (tuple(_tick_at_axis(position * 1875 / main_bpm - offset, *axes)
                                     for position in positions) if axes else tuple(positions))
    target_positions = native_mapped_positions
    if segments:
        main_rate = main_bpm * 32 / 60000
        source_offset = offset
        source_times = tuple(coordinate * 1875 - source_offset for coordinate in coordinates)
        mapped = list(target_positions)
        variable_ranges = []
        for segment_index, (start, bpm) in enumerate(segments):
            if bpm * 32 / 60000 == main_rate:
                continue
            end = segments[segment_index+1][0] if segment_index+1 < len(segments) else None
            first = bisect_left(source_times, start)
            last = bisect_left(source_times, end) if end is not None else len(source_times)
            if first < last:
                variable_ranges.append((first, last))
            indices = [index for index in range(first, last) if not graces[index]]
            if not indices:
                continue
            phase_origin = _tick_at_axis(start, *axes)
            raw_ticks = {}
            for index in indices:
                raw_tick = _tick_at_axis(coordinates[index] * 1875 - source_offset, *axes)
                raw_ticks[index] = raw_tick

            def exact_value(index):
                relative = raw_ticks[index] - phase_origin
                cycle, phase = divmod(relative, 16)
                if phase not in TIMING_EXACT_MIXED_GRID:
                    return None
                return phase_origin + cycle * 16 + TIMING_EXACT_MIXED_GRID[phase]

            whole_segment = {index: exact_value(index) for index in indices}
            if all(value is not None for value in whole_segment.values()):
                for index, value in whole_segment.items():
                    mapped[index] = value
                continue
            anchors = [index for index in indices
                       if (raw_ticks[index] - phase_origin) % 16 == 0]
            for left_index, right_index in zip(anchors, anchors[1:]):
                interval = indices[bisect_left(indices, left_index):
                                   bisect_right(indices, right_index)]
                exact = {index: exact_value(index) for index in interval}
                if exact and all(value is not None for value in exact.values()):
                    for index, value in exact.items():
                        mapped[index] = value
        target_positions = tuple(mapped)
        if any(right <= left for left, right in zip(target_positions, target_positions[1:])):
            fallback = list(target_positions)
            for index, (left, right) in enumerate(zip(target_positions, target_positions[1:])):
                if right > left:
                    continue
                for first, last in variable_ranges:
                    if first <= index + 1 and last > index:
                        fallback[first:last] = native_mapped_positions[first:last]
            target_positions = tuple(fallback)
            if any(right <= left for left, right in zip(target_positions, target_positions[1:])):
                target_positions = native_mapped_positions
    values = {}
    from rhythm_parser.chart.rhythm import convert_dotted
    for index, (left, right) in enumerate(zip(target_positions, target_positions[1:])):
        value = convert_dotted(str(Fraction(128, 1) / (right-left)))
        if graces[index]:
            value = '@' + value
        values[coordinates[index]] = value
    return dict(zip(coordinates, target_positions)), values


def analyze_times(time_list, kinds=None, *, fallback_grid=128):
    from rhythm_parser.games.phigros.quantization import analyze
    return analyze(time_list, kinds, fallback_grid=fallback_grid)[0]


def analyze_segment(segment_times):
    return analyze_times(segment_times)[:-1]


def fit_bpm_positions(notes, main_bpm, *, fallback_grid=128, include_hidden=False):
    context = build_fit_context(notes, main_bpm, fallback_grid=fallback_grid,
                                include_hidden=include_hidden)
    coordinates, positions, graces = context['fit']
    return list(coordinates), list(positions), list(graces)


def _merge_proposals(proposals, main_bpm):
    coordinates = sorted(proposals)
    raw_positions = [coordinate * main_bpm for coordinate in coordinates]
    fitted_positions = []
    grace_flags = []
    for coordinate in coordinates:
        options = proposals[coordinate]
        main_options = [option for option in options if option[0] == main_bpm]
        if main_options:
            _, position, is_grace = main_options[0]
        else:
            raw_position = coordinate * main_bpm
            _, position, is_grace = min(options,
                                        key=lambda item: (abs(item[1]-raw_position), item[0]))
        fitted_positions.append(position)
        grace_flags.append(is_grace)
    restored = set()
    while True:
        conflicts = [index for index, (left, right) in
                     enumerate(zip(fitted_positions, fitted_positions[1:])) if right <= left]
        if not conflicts:
            break
        for index in conflicts:
            restored.update((index, index+1))
        for index in restored:
            fitted_positions[index] = raw_positions[index]
    return coordinates, fitted_positions, grace_flags


def _merge_proposal_delta(proposal_updates, context, changed_coordinates):
    coordinates = context['fit'][0]
    baseline_positions, baseline_graces = context['fit_maps']
    local = set()
    for coordinate in changed_coordinates:
        index = bisect_left(coordinates, coordinate)
        local.update(coordinates[row] for row in (index-1, index, index+1)
                     if 0 <= row < len(coordinates))
        options = proposal_updates.get(coordinate, context['proposals'].get(coordinate))
        if options:
            local.add(coordinate)
    removed = {coordinate for coordinate in changed_coordinates
               if coordinate in baseline_positions and not proposal_updates.get(
                   coordinate, context['proposals'].get(coordinate))}

    def options_for(coordinate):
        return proposal_updates.get(coordinate, context['proposals'].get(coordinate))

    def choose(coordinate):
        options = options_for(coordinate)
        main_options = [option for option in options if option[0] == context['main_bpm']]
        if main_options:
            _, position, grace = main_options[0]
        else:
            raw = coordinate * context['main_bpm']
            _, position, grace = min(options, key=lambda item: (abs(item[1]-raw), item[0]))
        return position, grace

    restored = set()
    while True:
        local_coordinates = sorted(local)
        active = [coordinate for coordinate in local_coordinates if options_for(coordinate)]
        position_updates = {}
        grace_updates = {}
        for coordinate in active:
            if coordinate in restored:
                position_updates[coordinate] = coordinate * context['main_bpm']
                grace_updates[coordinate] = baseline_graces.get(coordinate, False)
            elif coordinate in proposal_updates or coordinate not in baseline_positions:
                position_updates[coordinate], grace_updates[coordinate] = choose(coordinate)
            else:
                position_updates[coordinate] = baseline_positions[coordinate]
                grace_updates[coordinate] = baseline_graces[coordinate]
        conflicts = [(index, active[index], active[index+1])
                     for index in range(len(active)-1)
                     if position_updates[active[index+1]] <= position_updates[active[index]]]
        if not conflicts:
            break
        for index, left, right in conflicts:
            restored.update((left, right))
            if index == 0:
                boundary = bisect_left(coordinates, left)
                boundary -= 1
                while boundary >= 0 and not options_for(coordinates[boundary]):
                    boundary -= 1
                if boundary >= 0:
                    local.add(coordinates[boundary])
            if index == len(active)-2:
                boundary = bisect_right(coordinates, right)
                while boundary < len(coordinates) and not options_for(coordinates[boundary]):
                    boundary += 1
                if boundary < len(coordinates):
                    local.add(coordinates[boundary])
    for coordinate in active:
        if coordinate in baseline_positions and position_updates[coordinate] == baseline_positions[coordinate]:
            position_updates.pop(coordinate, None)
        if coordinate in baseline_graces and grace_updates[coordinate] == baseline_graces[coordinate]:
            grace_updates.pop(coordinate, None)
    return position_updates, grace_updates, removed, set(changed_coordinates) | restored


def build_fit_context(notes, main_bpm, *, fallback_grid=128, include_hidden=False):
    """Build one reusable baseline for regional visibility previews and edits."""
    notes = tuple(notes)
    participants = tuple(note for note in notes if include_hidden or note.state != 'hidden')
    context = _build_fit_context_cached(participants, Fraction(main_bpm), fallback_grid)
    if notes == participants:
        return context
    notes_by_coordinate = {}
    for note in notes:
        notes_by_coordinate.setdefault(note.coordinate, []).append(note)
    return {**context, 'notes': notes, 'notes_by_coordinate': notes_by_coordinate}


@lru_cache(maxsize=8)
def _build_fit_context_cached(notes, main_bpm, fallback_grid):
    from rhythm_parser.games.phigros.quantization import fit_native_region, main_indices_without_graces
    groups = {}
    for note in notes:
        time_kinds = groups.setdefault(note.bpm, {})
        time_kinds.setdefault(note.time, set()).add(note.kind)
    proposals = {}
    native = {}
    ordered = {}
    anchors = {}
    main_indices_by_bpm = {}
    for bpm, time_kinds in groups.items():
        times = sorted(time_kinds)
        ordered[bpm] = tuple(times)
        fitted, graces = fit_native_region(times, [time_kinds[time] for time in times],
                                              fallback_grid=fallback_grid)
        main_indices, _ = main_indices_without_graces(times, [time_kinds[time] for time in times])
        main_indices_by_bpm[bpm] = tuple(main_indices)
        anchors[bpm] = tuple(times[index] for index in main_indices
                             if times[index].denominator == 1 and times[index].numerator % 16 == 0)
        native[bpm] = {time: (position, grace)
                       for time, position, grace in zip(times, fitted, graces)}
        for time, position, grace in zip(times, fitted, graces):
            proposals.setdefault(time / bpm, []).append((bpm, position * main_bpm / bpm, grace))
    coordinates, positions, graces = _merge_proposals(proposals, main_bpm) if proposals else ([], [], [])
    baseline_coordinates = tuple(coordinates)
    baseline_positions = tuple(positions)
    baseline_graces = tuple(graces)
    notes_by_coordinate = {}
    for note in notes:
        notes_by_coordinate.setdefault(note.coordinate, []).append(note)
    value_map = {}
    if coordinates:
        from rhythm_parser.chart.rhythm import convert_dotted
        for index, (left, right) in enumerate(zip(positions, positions[1:])):
            value = convert_dotted(str(Fraction(128)/(right-left)))
            if graces[index]:
                value = '@' + value
            value_map[coordinates[index]] = value
    return {'notes': notes, 'participants': notes, 'notes_by_coordinate': notes_by_coordinate,
            'main_bpm': main_bpm, 'fallback_grid': fallback_grid,
            'groups': groups, 'native': native,
            'ordered': ordered, 'anchors': anchors,
            'main_indices': main_indices_by_bpm,
            'proposals': {coordinate: tuple(options) for coordinate, options in proposals.items()},
            'fit': (baseline_coordinates, baseline_positions, baseline_graces),
            'values': value_map,
            'fit_maps': (dict(zip(baseline_coordinates, baseline_positions)),
                         dict(zip(baseline_coordinates, baseline_graces)))}


@lru_cache(maxsize=256)
def _fit_visibility_region(times, kinds, fallback_grid):
    from rhythm_parser.games.phigros.quantization import fit_native_region
    positions, graces = fit_native_region(times, [set(group) for group in kinds],
                                           fallback_grid=fallback_grid)
    return tuple(positions), tuple(graces)


def fit_visibility_change(context, coordinate, visible):
    """Refit only target BPM regions, then use the formal BPM merge rules."""
    from rhythm_parser.games.phigros.quantization import main_indices_without_graces, fit_native_region
    coordinate = Fraction(coordinate)
    from rhythm_parser.games.phigros.phi import update_note_states
    coordinate_notes = tuple(context['notes_by_coordinate'].get(coordinate, ()))
    changed_notes = update_note_states(coordinate_notes, coordinate, visible=visible)
    target_bpms = {note.bpm for note in coordinate_notes}
    proposal_updates = {}
    touched = set()
    for bpm in target_bpms:
        old_group = context['groups'].get(bpm, {})
        target_times = {note.time for note in coordinate_notes if note.bpm == bpm}
        ordered_times = context['ordered'].get(bpm, ())
        if not ordered_times:
            if visible:
                new_kinds = {}
                for note in changed_notes:
                    if note.bpm == bpm and note.state != 'hidden':
                        new_kinds.setdefault(note.time, set()).add(note.kind)
                new_times = tuple(sorted(new_kinds))
                if new_times:
                    positions, graces = fit_native_region(
                        new_times, [new_kinds[time] for time in new_times],
                        fallback_grid=context['fallback_grid'])
                    for time, position, grace in zip(new_times, positions, graces):
                        merged_coordinate = time / bpm
                        touched.add(merged_coordinate)
                        options = list(proposal_updates.get(
                            merged_coordinate, context['proposals'].get(merged_coordinate, ())) or ())
                        options.append((bpm, position * context['main_bpm'] / bpm, grace))
                        proposal_updates[merged_coordinate] = tuple(options)
            continue
        stable_anchors = context['anchors'].get(bpm, ())
        lower_target, upper_target = min(target_times), max(target_times)
        anchor_start = max(0, bisect_left(ordered_times, lower_target)-3)
        anchor_end = min(len(ordered_times), bisect_right(ordered_times, upper_target)+3)
        anchor_times = ordered_times[anchor_start:anchor_end]
        old_anchor_kinds = {time: set(context['groups'][bpm][time]) for time in anchor_times}
        new_anchor_kinds = {time: set(kinds) for time, kinds in old_anchor_kinds.items()}
        for note in coordinate_notes:
            if note.bpm == bpm and note.time in new_anchor_kinds:
                new_anchor_kinds[note.time].discard(note.kind)
                if not new_anchor_kinds[note.time]:
                    del new_anchor_kinds[note.time]
        for note in changed_notes:
            if note.bpm == bpm and note.state != 'hidden':
                new_anchor_kinds.setdefault(note.time, set()).add(note.kind)
        old_anchor_main, _ = main_indices_without_graces(
            anchor_times, [old_anchor_kinds[time] for time in anchor_times])
        new_anchor_times = tuple(sorted(new_anchor_kinds))
        new_anchor_main, _ = main_indices_without_graces(
            new_anchor_times, [new_anchor_kinds[time] for time in new_anchor_times])
        old_local_anchors = {anchor_times[index] for index in old_anchor_main
                             if 0 < index < len(anchor_times)-1
                             and anchor_times[index].denominator == 1 and anchor_times[index].numerator % 16 == 0}
        new_local_anchors = {new_anchor_times[index] for index in new_anchor_main
                             if 0 < index < len(new_anchor_times)-1
                             and new_anchor_times[index].denominator == 1 and new_anchor_times[index].numerator % 16 == 0}
        replaced_times = set(anchor_times[1:-1]) | set(new_anchor_times[1:-1])
        stable_local_anchors = old_local_anchors & new_local_anchors
        left_anchor_index = bisect_left(stable_anchors, lower_target)-1
        while left_anchor_index >= 0 and stable_anchors[left_anchor_index] in replaced_times:
            left_anchor_index -= 1
        local_left = max((anchor for anchor in stable_local_anchors if anchor < lower_target),
                         default=None)
        previous_anchor = stable_anchors[left_anchor_index] if left_anchor_index >= 0 else None
        if local_left is not None and (previous_anchor is None or local_left > previous_anchor):
            previous_anchor = local_left
        right_anchor_index = bisect_right(stable_anchors, upper_target)
        while right_anchor_index < len(stable_anchors) and stable_anchors[right_anchor_index] in replaced_times:
            right_anchor_index += 1
        local_right = min((anchor for anchor in stable_local_anchors if anchor > upper_target),
                          default=None)
        next_anchor = stable_anchors[right_anchor_index] if right_anchor_index < len(stable_anchors) else None
        if local_right is not None and (next_anchor is None or local_right < next_anchor):
            next_anchor = local_right
        lower = previous_anchor if previous_anchor is not None else min(ordered_times[0], lower_target)
        upper = next_anchor if next_anchor is not None else max(ordered_times[-1], upper_target)
        region_start = max(0, bisect_left(ordered_times, lower)-1)
        region_end = min(len(ordered_times), bisect_right(ordered_times, upper)+1)
        region_times = tuple(sorted(set(ordered_times[region_start:region_end]) |
                                    {time for time in target_times if lower <= time <= upper}))
        new_group = {time: set(old_group[time]) for time in region_times if time in old_group}
        for note in coordinate_notes:
            if note.bpm == bpm and note.time in new_group:
                new_group[note.time].discard(note.kind)
                if not new_group[note.time]:
                    del new_group[note.time]
        for note in changed_notes:
            if note.bpm == bpm and note.state != 'hidden' and lower <= note.time <= upper:
                new_group.setdefault(note.time, set()).add(note.kind)

        def fit_group(time_kinds):
            times = [time for time in region_times if time in time_kinds]
            if not times:
                return {}
            times = tuple(times)
            kinds = tuple(tuple(sorted(time_kinds[time])) for time in times)
            positions, graces = _fit_visibility_region(times, kinds, context['fallback_grid'])
            return {time: (position, grace) for time, position, grace in zip(times, positions, graces)}

        fitted_new = fit_group(new_group)
        affected_times = tuple(time for time in region_times if lower <= time <= upper)
        for time in affected_times:
            merged_coordinate = time / bpm
            touched.add(merged_coordinate)
            current_options = proposal_updates.get(
                merged_coordinate, context['proposals'].get(merged_coordinate, ()))
            options = [option for option in (current_options or ()) if option[0] != bpm]
            if time in fitted_new:
                position, grace = fitted_new[time]
                options.append((bpm, position * context['main_bpm'] / bpm, grace))
            if options:
                proposal_updates[merged_coordinate] = tuple(options)
            else:
                proposal_updates[merged_coordinate] = None

    position_updates, grace_updates, removed, merged_touched = _merge_proposal_delta(
        proposal_updates, context, touched)
    touched.update(merged_touched)
    return (changed_notes, {'positions': position_updates, 'graces': grace_updates,
                            'removed': removed}, touched)


def analyze_phi_notes(notes, main_bpm, *, fallback_grid=128, include_hidden=False,
                      timings=None, offset=0):
    context = build_fit_context(notes, main_bpm, fallback_grid=fallback_grid,
                                include_hidden=include_hidden)
    coordinates = context['fit'][0]
    _, mapped_values = timing_mapped_fit(context, timings, offset)
    values = [mapped_values[coordinate] for coordinate in coordinates[:-1]]
    if coordinates:
        values.append('-')
    return coordinates, values
