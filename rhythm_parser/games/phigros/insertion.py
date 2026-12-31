from fractions import Fraction
from functools import lru_cache
from bisect import bisect_left, bisect_right

from rhythm_parser.chart.rhythm import convert_dotted, duration, normalize_value, preserve_markers, note_markers
from rhythm_parser.games.phigros.analysis import build_fit_context, fit_visibility_change, timing_mapped_fit


def build_context(config, notes, main_bpm, *, entries, timeline, baseline_layout,
                  fallback_grid=128, timings=None, offset=0):
    fit = build_fit_context(tuple(notes), main_bpm, fallback_grid=fallback_grid)
    target_positions, target_values = timing_mapped_fit(fit, timings, offset)
    fit = {**fit, 'values': target_values, 'target_positions': target_positions,
           'timings': tuple(timings or ()), 'timing_offset': offset}
    baseline_entries = tuple(entries)
    baseline_layout = tuple(baseline_layout)
    manual_coordinates = _manual_intervals(baseline_entries, target_values, target_positions)
    # Build once per chart. Reject ambiguity only for the row being edited.
    source_index, coordinate_index, duplicates = {}, {}, set()
    for index, entry in enumerate(baseline_entries):
        source_id = entry.get('source_id')
        if not source_id:
            continue
        if source_id in source_index:
            duplicates.add(source_id)
        source_index[source_id] = index
        coordinate = _coordinate(entry)
        if coordinate is not None:
            coordinate_index[coordinate] = index
    return {'config': config, 'timeline': timeline, 'fit': fit,
            'baseline_layout': baseline_layout, 'source_index': source_index,
            'coordinate_index': coordinate_index, 'duplicates': duplicates,
            'source_times': tuple(float(entry['source_ms']) if entry.get('source_ms') is not None else float('inf')
                                  for entry in _entries_without_sentinel(baseline_entries)),
            'manual_coordinates': manual_coordinates}


def _coordinate(entry):
    return _source_coordinate(entry.get('source_id') or '')


@lru_cache(maxsize=8192)
def _source_coordinate(source_id):
    return Fraction(source_id.removeprefix('phi:')) if source_id.startswith('phi:') else None


def coordinate_group(fit, coordinate):
    """All fitted notes at one native coordinate, in chart order."""
    return fit['notes_by_coordinate'].get(coordinate, ())


def is_drag_group(group):
    """A coordinate whose every note is a drag renders as a hidden drag row."""
    return bool(group) and all(note.kind == 'drag' for note in group)


def _entries_without_sentinel(entries):
    return [entry for entry in entries if not entry.get('sentinel')]


def _manual_intervals(entries, baseline_values, affected):
    manual = set()
    visible = _entries_without_sentinel(entries)
    for left, right in zip(visible, visible[1:]):
        left_coordinate = _coordinate(left)
        right_coordinate = _coordinate(right)
        if left_coordinate is None or right_coordinate is None:
            continue
        if left_coordinate not in affected and right_coordinate not in affected:
            continue
        formal = baseline_values.get(left_coordinate)
        if formal is not None and duration(left['value']) != duration(formal):
            manual.add(left_coordinate)
    if visible:
        last_coordinate = _coordinate(visible[-1])
        if (last_coordinate in affected and last_coordinate not in baseline_values
                and visible[-1]['value'].rstrip('!') != '-'):
            manual.add(last_coordinate)
    return manual


def _formal_markers(value, previous):
    base, formal_grace, formal_dashed = note_markers(value)
    _, old_grace, old_dashed = note_markers(previous)
    grace = old_grace or formal_grace
    dashed = old_dashed or formal_dashed
    return (('@' if grace == 'after' else '') + base + ('@' if grace == 'before' else '')
            + ('!' if dashed else ''))


def _formal_value(left_coordinate, right_coordinate, positions, graces):
    left = positions.get(left_coordinate)
    right = positions.get(right_coordinate)
    if left is None or right is None or right <= left:
        return None
    value = convert_dotted(str(Fraction(128, 1) / (right-left)))
    if graces.get(left_coordinate, False):
        value = '@' + value
    return value


class _FitMap:
    def __init__(self, baseline, updates, removed=()):
        self.baseline = baseline
        self.updates = updates
        self.removed = removed

    def get(self, key, default=None):
        if key in self.removed:
            return default
        return self.updates.get(key, self.baseline.get(key, default))

    def __contains__(self, key):
        return key not in self.removed and (key in self.updates or key in self.baseline)

    def __getitem__(self, key):
        value = self.get(key)
        if value is None:
            raise KeyError(key)
        return value


def _split_manual(total, left, right):
    if left is not None and right is not None and left + right == total:
        return left, right
    if left is not None and 0 < left < total:
        return left, total-left
    if right is not None and 0 < right < total:
        return total-right, right
    return total / 2, total / 2


def _local_fit(context, coordinate, visible):
    """Map only the changed native positions and their immediate neighbours."""
    baseline_positions = context['fit']['target_positions']
    changed_notes, changed_fit, touched = fit_visibility_change(context['fit'], coordinate, visible)
    all_coordinates = context['fit']['fit'][0]
    affected = set(touched) | {coordinate}
    for value in tuple(affected):
        index = bisect_left(all_coordinates, value)
        if index:
            affected.add(all_coordinates[index-1])
        if index < len(all_coordinates) and all_coordinates[index] == value:
            index += 1
        if index < len(all_coordinates):
            affected.add(all_coordinates[index])
    mapping_coordinates = (affected | set(changed_fit['positions'])) - set(changed_fit['removed'])
    native_positions, native_graces = context['fit']['fit_maps']
    local_native_positions = {}
    for value in mapping_coordinates:
        position = changed_fit['positions'].get(value, native_positions.get(value))
        if position is not None:
            local_native_positions[value] = position
    from rhythm_parser.games.phigros.analysis import timing_map_is_main, timing_mapped_fit
    fit = context['fit']
    if timing_map_is_main(fit['timings'], fit['main_bpm']):
        shift = -Fraction(str(fit['timing_offset'])) * fit['main_bpm'] * 32 / 60000
        mapped = {value: position+shift for value, position in local_native_positions.items()}
    else:
        coordinates = tuple(sorted(local_native_positions))
        positions = tuple(local_native_positions[value] for value in coordinates)
        graces = tuple(changed_fit['graces'].get(value, native_graces.get(value, False))
                       for value in coordinates)
        local = {'main_bpm': fit['main_bpm'], 'fit': (coordinates, positions, graces)}
        mapped, _ = timing_mapped_fit(local, fit['timings'], fit['timing_offset'], local=True)
    mapped_updates = {key: pos for key, pos in mapped.items() if baseline_positions.get(key) != pos}
    changed_positions = _FitMap(baseline_positions, mapped_updates, changed_fit['removed'])
    changed_graces = _FitMap(native_graces, changed_fit['graces'], changed_fit['removed'])
    local_indices = []
    for value in affected:
        position = bisect_left(all_coordinates, value)
        if position < len(all_coordinates) and all_coordinates[position] == value:
            local_indices.append(position)
    local = set(changed_fit['positions'])
    if local_indices:
        local.update(all_coordinates[max(0, min(local_indices)-1):max(local_indices)+2])
    ordered = sorted(local.difference(changed_fit['removed']))
    values = {}
    for left, right in zip(ordered, ordered[1:]):
        value = _formal_value(left, right, changed_positions, changed_graces)
        if value:
            values[left] = value
    return changed_notes, affected, changed_positions, changed_graces, values


def plan_visibility_change(context, entries, coordinate, visible, *, preview_only=False):
    """Use the same fitted window for a candidate and the subsequent edit."""
    coordinate = Fraction(coordinate)
    target_source_id = f'phi:{coordinate}'
    if target_source_id in context['duplicates']:
        raise ValueError('该坐标存在多行同源音符，无法唯一确认显隐目标；请重新分析节奏后再编辑')
    changed_notes, affected, changed_positions, changed_graces, changed_values = _local_fit(
        context, coordinate, visible)
    indices = context['coordinate_index']
    global_indices = {indices[value] for value in affected if value in indices}
    if not global_indices:
        global_indices = {context['source_index'][target_source_id]} if target_source_id in context['source_index'] else {0}
    window_start = max(0, min(global_indices)-1)
    window_end = min(len(entries), max(global_indices)+2)
    original_entries = entries[window_start:window_end]
    working = [dict(entry) for entry in original_entries]
    visible_entries = _entries_without_sentinel(working)
    manual = context.get('manual_coordinates', set()) & affected
    global_target_index = context['source_index'].get(target_source_id)
    index = global_target_index-window_start if global_target_index is not None else None
    empty_plan = {'updates': (), 'inserted': None, 'removed': None, 'index': index,
                  'lead_update': None, 'candidate_beat': None, 'candidate_value': None}
    inserted_at = None
    removed_at = None
    candidate_formal_left = candidate_formal_right = None
    changed_by_coordinate = [note for note in changed_notes if note.coordinate == coordinate]

    if visible and index is None:
        source_ms = float(coordinate * 1875)
        dashed = bool(changed_by_coordinate) and all(note.state == 'dashed' for note in changed_by_coordinate)
        is_drag = bool(changed_by_coordinate) and all(note.kind == 'drag' for note in changed_by_coordinate)
        item = {'value': '-', 'visible': True, 'source_ms': source_ms, 'source_id': target_source_id,
                'source_duration_ms': None}
        if dashed:
            item['value'] = '-!'
        if is_drag:
            item['origin'] = 'drag'
        source_times = context.get('source_times', ())
        index = bisect_right(source_times, source_ms + 1e-4)-window_start
        inserted_at = index
        left_entry = visible_entries[index-1] if index else None
        right_entry = visible_entries[index] if index < len(visible_entries) else None
        if left_entry is not None:
            left_entry['source_duration_ms'] = source_ms - float(left_entry['source_ms'])
        if right_entry is not None:
            item['source_duration_ms'] = float(right_entry['source_ms']) - source_ms
        working.insert(index, item)
        visible_entries = _entries_without_sentinel(working)

        if index == 0:
            value = changed_values.get(coordinate)
            if value:
                item['value'] = value + ('!' if dashed else '')
        elif index == len(visible_entries)-1:
            if left_entry is not None and _coordinate(left_entry) not in manual:
                value = changed_values.get(_coordinate(left_entry))
                if value:
                    left_entry['value'] = preserve_markers(value, left_entry['value'])
        else:
            left_coordinate = _coordinate(left_entry)
            right_coordinate = _coordinate(right_entry)
            formal_left = _formal_value(left_coordinate, coordinate, changed_positions, changed_graces)
            formal_right = _formal_value(coordinate, right_coordinate, changed_positions,
                                         changed_graces)
            candidate_formal_left = duration(formal_left) if formal_left else None
            candidate_formal_right = duration(formal_right) if formal_right else None
            old_total = duration(left_entry['value'])
            left_duration, right_duration = _split_manual(
                old_total,
                candidate_formal_left,
                candidate_formal_right)
            left_entry['value'] = preserve_markers(normalize_value(str(Fraction(4, 1)/left_duration)),
                                           left_entry['value'])
            item['value'] = (('@' if formal_right and formal_right.startswith('@') else '')
                             + normalize_value(str(Fraction(4, 1)/right_duration))
                             + ('!' if dashed else ''))

    elif not visible and index is not None:
        if len(visible_entries) <= 1:
            raise ValueError('至少需要保留一个音符')
        target = working[index]
        removed_at = index
        from rhythm_parser.chart.rhythm import grace_groups
        owners = grace_groups(visible_entries)
        if owners[index] != index or any(i != index and owner == index for i, owner in enumerate(owners)):
            raise ValueError('请先取消该音符及依附音符的倚音标记，再隐藏音符')
        left_entry = visible_entries[index-1] if index else None
        right_entry = visible_entries[index+1] if index+1 < len(visible_entries) else None
        working.remove(target)
        visible_entries = _entries_without_sentinel(working)
        if right_entry is None and left_entry is not None:
            if _coordinate(target) in manual:
                total = duration(left_entry['value']) + duration(target['value'])
                merged = normalize_value(str(Fraction(4, 1)/total))
                left_entry['value'] = preserve_markers(merged, left_entry['value'])
            else:
                left_entry['value'] = '-' + ('!' if left_entry['value'].endswith('!') else '')
        elif left_entry is not None and right_entry is not None:
            total = duration(left_entry['value']) + duration(target['value'])
            left_entry['value'] = preserve_markers(normalize_value(str(Fraction(4, 1)/total)), left_entry['value'])
    else:
        return empty_plan

    original = _entries_without_sentinel(original_entries)
    if not original:
        return empty_plan
    _apply_formal_runs(original, visible_entries, context['manual_coordinates'], affected,
                       changed_positions, changed_values)
    lead_update = None
    baseline = context['baseline_layout']
    if window_start + index == 0:
        first = visible_entries[0]
        reference = float(first['source_ms']) - context['config'].offset
        source_beat = Fraction(str(context['timeline'].beat_at_ms(reference)))
        before, after = _coordinate(original[0]), _coordinate(first)
        positions = context['fit']['target_positions']
        if (visible or not manual) and before in positions and after in changed_positions:
            first_beat = Fraction(str(baseline[0])) + (changed_positions[after]-positions[before])/32
        elif visible:
            first_beat = Fraction(str(baseline[0])) - duration(first['value'])
        else:
            first_beat = Fraction(str(baseline[1]))
        lead_update = first_beat - source_beat


    candidate_beat = candidate_value = None
    if visible:
        candidate_value = working[index]['value']
        if window_start + index == 0:
            candidate_beat = first_beat
        elif index == 0:
            candidate_beat = Fraction(str(baseline[window_start])) - duration(candidate_value)
        else:
            # 前面的间隔也可能被重拟合，必须从窗口起点累加。
            candidate_beat = Fraction(str(baseline[window_start])) + sum(
                (duration(item['value']) for item in working[:index]), Fraction(0))
    if preview_only:
        return {'candidate_beat': candidate_beat, 'candidate_value': candidate_value,
                'formal_left_duration': candidate_formal_left,
                'formal_right_duration': candidate_formal_right}

    removed = target_source_id if removed_at is not None else None
    inserted = dict(working[inserted_at]) if inserted_at is not None else None
    updates = []
    for row, item in enumerate(visible_entries):
        key = item.get('source_id')
        previous_index = context['source_index'].get(key)
        previous = entries[previous_index] if previous_index is not None else None
        if previous is None or _coordinate(item) not in affected:
            continue
        if row+1 < len(visible_entries):
            item['source_duration_ms'] = float(visible_entries[row+1]['source_ms'])-float(item['source_ms'])
        if item != previous:
            updates.append(item)
    return {'updates': tuple(updates), 'inserted': inserted, 'removed': removed,
            'index': window_start + index, 'lead_update': lead_update}


def apply_visibility_plan(entries, plan, *, duplicates):
    """Apply the same insertion index used to compute the candidate position."""
    updates = {entry['source_id']: entry for entry in plan['updates']}
    removed = plan['removed']
    # updates 按 source_id 回写、removed 按来源整行过滤：涉及来源若在基线中
    # 有多行，字典会静默覆盖并让所有同源行共用同一条更新，歧义时拒绝整个计划。
    affected = updates.keys() | ({removed} if removed is not None else set())
    duplicated = affected & duplicates
    if duplicated:
        raise ValueError('存在多行同源音符，无法唯一回写显隐结果；请重新分析节奏后再编辑')
    result = [updates.get(entry.get('source_id'), entry) for entry in entries
              if not entry.get('sentinel') and (removed is None or entry.get('source_id') != removed)]
    if plan['inserted'] is not None:
        result.insert(plan['index'], plan['inserted'])
    if not result or result[-1]['value'].rstrip('!') != '-':
        sentinel = entries[-1] if entries and entries[-1].get('sentinel') else None
        result.append(sentinel or {'value': '-', 'visible': False, 'sentinel': True})
    return result, plan['index']


def _apply_formal_runs(original, final, manual, affected, positions, values):
    final_index_by_coordinate = {}
    for row, entry in enumerate(final):
        final_index_by_coordinate.setdefault(_coordinate(entry), row)
    # Check the full local window, including its unchanged boundary intervals.
    index, end_limit = 0, len(original)-1
    while index < end_limit:
        left_coordinate = _coordinate(original[index])
        if left_coordinate in manual:
            index += 1
            continue
        start = index
        while index < end_limit and _coordinate(original[index]) not in manual:
            index += 1
        end = index
        run_coordinates = [_coordinate(original[row]) for row in range(start, end+1)]
        run_coordinate_set = set(run_coordinates)
        if not run_coordinate_set.intersection(affected):
            continue
        first_coordinate, last_coordinate = run_coordinates[0], run_coordinates[-1]
        if first_coordinate not in positions or last_coordinate not in positions:
            continue
        first_index = min((final_index_by_coordinate[value] for value in run_coordinate_set
                           if value in final_index_by_coordinate), default=None)
        if first_index is None:
            continue
        first_coordinate = _coordinate(final[first_index])
        if first_coordinate not in positions:
            continue
        original_first = next((row for row in range(start, end+1)
                               if _coordinate(original[row]) == first_coordinate), start)
        actual_total = sum((duration(original[row]['value'])
                            for row in range(original_first, end)), Fraction(0))
        formal_total = (positions[last_coordinate]-positions[first_coordinate])/32
        if actual_total != formal_total:
            continue
        last_index = final_index_by_coordinate.get(last_coordinate)
        if last_index is None or last_index <= first_index:
            continue
        for row in range(first_index, last_index):
            coordinate = _coordinate(final[row])
            formal = values.get(coordinate) if coordinate in affected else None
            if formal:
                final[row]['value'] = _formal_markers(formal, final[row]['value'])
