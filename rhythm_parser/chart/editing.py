from fractions import Fraction
import hashlib
import json
import re
from pathlib import Path
from bisect import bisect_left, bisect_right
from rhythm_parser.chart.rhythm import (
    read_entries, duration, validate_value, save_entries, stacked_beats, revision, normalize_value,
    merge_hidden, source_note_value
)
from rhythm_parser.chart.timing import TimingIndex, read_timing, parse_timing_text, set_timing_metadata
from rhythm_parser.games.phigros.phi import read_phi, analysis_times
from rhythm_parser.games.arcaea.aff import note_times, unique_note_times
from rhythm_parser.chart.timing import match_time

def source_signature(config, available=None):
    if config.is_phi:
        from rhythm_parser.games.phigros.phi import candidates_from_notes, read
        notes = read(config.phi_path)[1]
        if available is None:
            available = candidates_from_notes(notes)
    elif available is None:
        available = available_candidates(config)
    semantic = [(str(item['id']), float(item['time']), item['type'])
                for item in available]
    if not config.is_phi:
        semantic.append(('marked', [(float(time), bool(marked)) for time, marked in note_times(config.aff_path)[0]]))
    else:
        semantic.append(('notes', [(str(n.bpm), str(n.time), n.kind, str(n.duration), n.state)
                                    for n in notes]))
    return hashlib.sha256(json.dumps(semantic, separators=(',', ':')).encode('utf-8')).hexdigest()


def remember_sources(config, entries, *, record_timing=True):
    ordered = None
    if not config.is_phi:
        ordered = available_candidates(config)
        times = [float(item['time']) for item in ordered]
        for entry in entries:
            if entry.get('sentinel'):
                continue
            time = float(entry['source_ms'])
            matches = [item for item in ordered[bisect_left(times, time-1e-6):bisect_right(times, time+1e-6)]
                       if abs(float(item['time'])-time) < 1e-6]
            matches = [item for item in matches if item['type'] == 'normal'] or matches
            if len(matches) != 1:
                raise ValueError('AFF 更新后音符来源无法唯一匹配，编辑已回滚')
            item = matches[0]
            entry['source_id'] = item['id']
            entry.pop('origin', None)
            if item['type'] != 'normal':
                entry['origin'] = 'arc'
    from rhythm_parser.config import read, write
    previous_timing_map = None
    if config.is_phi and not record_timing:
        previous = read(config.chart_dir).get(f'source_references_{config.chart}', '{}')
        try:
            previous = json.loads(previous)
        except (TypeError, ValueError):
            previous = {}
        if 'timing_map' in previous:
            previous_timing_map = previous['timing_map']
    data = {'version': 2, 'source': source_signature(config, ordered),
            'rhythm': revision(config.rhythm_path),
            'values': [entry['value'] for entry in entries],
            'entries': [{key: value for key, value in entry.items()
                         if key in ('source_ms', 'source_id', 'origin', 'sentinel')} for entry in entries]}
    if previous_timing_map is not None:
        data['timing_map'] = previous_timing_map
    if config.is_phi and record_timing and config.timing_path.is_file():
        from rhythm_parser.chart.timing import read_timing
        from rhythm_parser.games.phigros.analysis import timing_mapping_signature
        document = read_timing(config.timing_path)
        data['timing_map'] = repr(timing_mapping_signature(
            document.display_events(), document.offset))
    write(config.chart_dir, {f'source_references_{config.chart}': json.dumps(data, separators=(',', ':'))})
    return data['rhythm']


def source_kind(config):
    return 'phi' if config.is_phi else 'arcaea'


def available_candidates(config):
    if config.is_phi:
        from rhythm_parser.games.phigros.phi import candidates as phi_candidates
        return phi_candidates(config.phi_path)
    path = config.aff_path
    extra = candidates(path, 0, config.chart_dir / f'{config.chart}.aff') if path.exists() else []
    ordinary = [dict(id=f'note:{index}', time=time, type='normal', category='原谱面音符')
                for index, time in enumerate(source_times(config))]
    return sorted(extra + ordinary, key=lambda item: item['time'])


def source_times(config):
    if config.is_phi:
        return [float(time) for time in analysis_times(read_phi(config.phi_path, 0))]
    return [float(time) for time in unique_note_times(config.aff_path)]


def adjusted_time(config, raw_time):
    return float(raw_time) - (config.offset if config.is_phi else 0)


def is_normal_source(entry):
    source_id = entry.get('source_id', '')
    return source_id.startswith('note:') or (source_id.startswith('phi:') and not entry.get('origin'))


def hydrate(config, document, entries=None, *, persist=True, rebind=False, allow_missing=False):
    entries = read_entries(config.rhythm_path) if entries is None else [dict(item) for item in entries]
    actual = source_times(config)
    timings = document.display_timings()
    # Resolve authored intervals before removing hidden entries, so deletion cannot
    # shift a surviving row onto the next/previous source note.
    authored = [entry for entry in entries if not entry.get('sentinel')]
    if len(authored) == len(actual) and any(not entry.get('visible', True) or 'base_value' in entry for entry in authored):
        for entry, time in zip(authored, actual):
            entry.setdefault('source_ms', time)
    hidden_end = entries[-1]['value'].rstrip('!') == '-' and not entries[-1].get('visible', True) and not entries[-1].get('sentinel')
    entries = [entry for entry in merge_hidden(entries) if entry.get('visible', True) or entry.get('sentinel')]
    if hidden_end and entries:
        entries[-1]['value'] = '-' + ('!' if entries[-1]['value'].endswith('!') else '')
    for entry in entries:
        entry.pop('base_value', None)
        entry.pop('source_duration_ms', None)
    from rhythm_parser.config import read
    available = available_candidates(config)
    stored = read(config.chart_dir).get(f'source_references_{config.chart}')
    cached = None
    if stored:
        record = json.loads(stored)
        changed = record.get('source') != source_signature(config, available)
        same_revision = record.get('rhythm') == revision(config.rhythm_path)
        if changed and not rebind:
            raise ValueError('原谱音符来源已变化，请先重新分析再编辑')
        if not same_revision:
            # Ordinal identity cannot be proved for arbitrary value edits:
            # the same row count also permits replacement or reordering.
            # Accept serialization-only edits using persisted notation values.
            if [str(value).replace('@', '') for value in record.get('values', [])] != [entry['value'].replace('@', '') for entry in entries]:
                raise ValueError('rhythm 音符值或顺序已被外部修改，无法安全确认来源；请恢复匹配文件后通过编辑器修改')
        cached = record.get('entries')
        if not isinstance(cached, list) or len(cached) != len(entries):
            raise ValueError('音符来源映射损坏或不兼容')
        if changed:
            rebound = []
            for reference in cached:
                if reference.get('sentinel'):
                    rebound.append(dict(reference))
                    continue
                matches = [item for item in available
                           if abs(float(item['time'])-float(reference['source_ms'])) < 1e-6]
                matches = [item for item in matches if item['type'] == 'normal'] or matches
                if not matches and allow_missing:
                    rebound.append(dict(reference))
                    continue
                if len(matches) != 1:
                    raise ValueError('原谱已改变，现有编辑音符无法按原始时间唯一匹配，原输出已保留')
                item = matches[0]
                rebound.append({'source_ms': item['time'], 'source_id': item['id'],
                                **({'origin': 'drag' if config.is_phi else 'arc'}
                                   if item['type'] != 'normal' else {})})
            cached = rebound
    if cached is not None:
        for entry, reference in zip(entries, cached):
            entry.update(reference)
    else:
        resolved = [item for item in available if item['type'] == 'normal']
        sentinel = len(entries) == len(resolved)+1 and entries[-1]['value'] == '-'
        if len(entries) != len(resolved) and not sentinel:
            raise ValueError('缺少可靠的音符来源映射，无法安全恢复隐藏或移动音符；请先重新分析节奏')
        for entry, item in zip(entries, resolved):
            entry.update(source_ms=item['time'], source_id=item['id'])
            if item['type'] != 'normal':
                entry['origin'] = 'drag' if config.is_phi else 'arc'
        if sentinel:
            entries[-1]['sentinel'] = True
    pool = sorted(set(actual + [item['time'] for item in available]))
    for entry in entries:
        if 'source_duration_ms' not in entry:
            duration_pool = actual if is_normal_source(entry) else pool
            index = bisect_right(duration_pool, entry['source_ms']+5) if entry.get('source_ms') is not None else len(duration_pool)
            next_time = duration_pool[index] if index < len(duration_pool) else None
            entry['source_duration_ms'] = max(0, next_time-float(entry['source_ms'])) if next_time is not None and entry.get('source_ms') is not None else None
    if persist and (not stored or changed or not same_revision):
        remember_sources(config, entries)
    return entries, available


def layout(config, document, entries, timeline=None):
    timeline = timeline or TimingIndex(document.display_timings())
    first = entries[0].get('source_ms')
    start = timeline.beat_at_ms(adjusted_time(config, first)) if first is not None else timeline.beat_at_ms(document.start)
    return stacked_beats(entries, start + float(document.rhythm_lead))


def preserve_markers(value, previous):
    from rhythm_parser.chart.rhythm import note_markers
    base, kind, dashed = note_markers(previous)
    return ('@' if kind == 'after' else '') + value + ('@' if kind == 'before' else '') + ('!' if dashed else '')


def value_for_duration(beats):
    beats = Fraction(str(beats)).limit_denominator(1000000)
    if beats <= 0:
        raise ValueError('插入音符的间隔必须大于 0')
    return normalize_value(str(Fraction(4)/beats))


def split_source_interval(config, total, ratio):
    raw_left = total * ratio
    if config.is_phi:
        return raw_left, total-raw_left
    snapped = duration(source_note_value(raw_left, source_kind(config)))
    left = snapped if 0 < snapped < total else raw_left
    return left, total-left


def source_interval_ratio(config, timeline, time, previous, following):
    point = Fraction(str(timeline.beat_at_ms(adjusted_time(config, time))))
    left = Fraction(str(timeline.beat_at_ms(adjusted_time(config, previous['source_ms']))))
    right = Fraction(str(timeline.beat_at_ms(adjusted_time(config, following['source_ms']))))
    span = right-left
    ratio = (point-left)/span if span > 0 else Fraction(1,2)
    return max(Fraction(1,1000000), min(Fraction(999999,1000000), ratio))


def insert_candidate(config, document, entries, candidate, timeline=None):
    sentinel = entries.pop() if entries[-1].get('sentinel') else None
    time = float(candidate['time'])
    index = next((index for index, entry in enumerate(entries) if entry.get('source_ms', float('inf')) > time + 1e-4), len(entries))
    mark = ('!' if candidate.get('dashed', candidate.get('type') != 'normal') else '')
    new = {'value': '-'+mark, 'visible': True, 'source_ms': time, 'source_id': candidate['id'],
           'source_duration_ms': None}
    if mark:
        new['origin'] = 'drag' if config.is_phi else 'arc'
    timeline = timeline or TimingIndex(document.display_timings())
    if index == 0:
        gap = timeline.beat_at_ms(adjusted_time(config, entries[0]['source_ms'])) - timeline.beat_at_ms(adjusted_time(config, time))
        if config.is_phi:
            new['value'] = value_for_duration(gap) + mark
        else:
            new['value'] = source_note_value(gap, source_kind(config)) + mark
        new['source_duration_ms'] = entries[0]['source_ms']-time
    elif index == len(entries):
        previous = entries[-1]
        if config.is_phi:
            raw_gap = timeline.beat_at_ms(adjusted_time(config, time))-timeline.beat_at_ms(adjusted_time(config, previous['source_ms']))
            previous['value'] = preserve_markers(value_for_duration(raw_gap), previous['value'])
        else:
            gap = timeline.beat_at_ms(adjusted_time(config, time))-timeline.beat_at_ms(adjusted_time(config, previous['source_ms']))
            previous['value'] = source_note_value(gap, source_kind(config))+('!' if previous['value'].endswith('!') else '')
        previous['source_duration_ms'] = time-previous['source_ms']
    else:
        previous, following = entries[index-1], entries[index]
        ratio = source_interval_ratio(config, timeline, time, previous, following)
        left, right = split_source_interval(config, duration(previous['value']), ratio)
        left_value = value_for_duration(left)
        previous['value'] = (preserve_markers(left_value, previous['value']) if config.is_phi
                             else left_value + ('!' if previous['value'].endswith('!') else ''))
        new['value'] = value_for_duration(right) + mark
        previous['source_duration_ms'] = time-previous['source_ms']
        new['source_duration_ms'] = following['source_ms']-time
    entries.insert(index, new)
    if sentinel is not None and entries[-1]['value'].rstrip('!') != '-':
        entries.append(sentinel)
    return index


def edit_note(config, payload, *, candidate=False):
    paths = {config.rhythm_path, config.timing_path}
    paths.add(config.phi_path if config.is_phi else config.aff_path)
    from rhythm_parser.files import file_transaction
    with file_transaction(paths):
        return _edit_note(config, payload, candidate=candidate)


def _phi_visibility_plan(config, document, entries, timeline, coordinate, visible):
    from rhythm_parser.games.phigros.phi import read
    from rhythm_parser.games.phigros.insertion import build_context, plan_visibility_change, apply_visibility_plan
    from rhythm_parser.games.phigros.quantization import configured_fallback

    main, notes = read(config.phi_path)
    context = build_context(config, document, notes, main,
                            fallback_grid=configured_fallback(config), entries=entries,
                            timeline=timeline, timings=document.display_events(),
                            offset=config.offset)
    plan = plan_visibility_change(context, entries, coordinate, visible)
    updated_entries, index = apply_visibility_plan(entries, plan)
    return plan, updated_entries, index, context


def _simple_graphics(values):
    from rhythm_parser.chart.rhythm import tuplet_number
    return all('@' not in value and
               (value.rstrip('!') == '-' or re.fullmatch(r'\d{1,2}\.?!?', value) is not None) and
               (value.rstrip('!').rstrip('.') == '-' or
                tuplet_number(value.rstrip('!').rstrip('.')) == 1)
               for value in values)


def _local_note_update(entry, **changes):
    return {'source_id': entry.get('source_id'), 'value': entry['value'], **changes}


def _edit_note(config, payload, *, candidate=False):
    expected = payload.get('revision')
    if expected and expected != revision(config.rhythm_path):
        raise ValueError('谱面已改变，请重新打开预览再编辑')
    document = parse_timing_text(payload['timing_text']) if payload.get('timing_text') else read_timing(config.timing_path)
    if config.is_phi and config.offset != document.offset:
        from dataclasses import replace
        config = replace(config, offset=document.offset, offset_position=document.offset_position)
    timeline = TimingIndex(document.display_timings())
    entries, available = hydrate(config, document)
    lead_update = None
    context = None
    visibility_plan = None
    if candidate:
        item = next((item for item in available if item['id'] == str(payload.get('id', ''))), None)
        if item is None:
            raise ValueError('找不到该候选音符')
        index = next((index for index, entry in enumerate(entries) if entry.get('source_id') == item['id']), None)
        if index is None:
            if payload.get('selected') is False and not any(key in payload for key in ('solid', 'value')):
                return
            if config.is_phi and item['type'] == 'hidden':
                coordinate = Fraction(item['id'].removeprefix('phi:'))
                visibility_plan, entries, index, context = _phi_visibility_plan(
                    config, document, entries, timeline, coordinate, True)
                lead_update = visibility_plan['lead_update']
            else:
                old_first = layout(config, document, entries, timeline)[0]
                index = insert_candidate(config, document, entries, item, timeline)
                if index == 0:
                    new_source = timeline.beat_at_ms(adjusted_time(config, entries[0]['source_ms']))
                    lead_update = (Fraction(str(old_first))-duration(entries[0]['value'])-Fraction(str(new_source))).limit_denominator(1000000)
    else:
        source_id = payload.get('source_id')
        if source_id:
            index = next((position for position, item in enumerate(entries)
                          if item.get('source_id') == source_id), -1)
        else:
            index = int(payload.get('index', -1))
        if not 0 <= index < len(entries) or entries[index].get('sentinel'):
            raise ValueError('音符位置无效')
    entry = entries[index]
    old_entry_value = entry['value']
    if (visibility_plan is None and config.is_phi and 'selected' in payload
            and bool(payload['selected']) != bool(entry.get('visible', True))):
        coordinate = Fraction(str(entry['source_id'].removeprefix('phi:')))
        visibility_plan, entries, index, context = _phi_visibility_plan(
            config, document, entries, timeline, coordinate, bool(payload['selected']))
        lead_update = visibility_plan['lead_update']
    move_step, lead_update = _apply_changes(config, document, timeline, entries, index, entry,
                                            payload, visibility_plan, lead_update)
    result = _save_changes(config, document, entries, entry, payload, candidate, lead_update)
    try:
        if visibility_plan is not None:
            patch = None
            if lead_update is None and not visibility_plan.get('manual_intervals'):
                patch = _visibility_update(context, entries, index, visibility_plan, payload)
        elif not candidate and index < len(entries):
            patch = _ordinary_update(config, timeline, entries, index, available, payload,
                                     old_entry_value, move_step)
        else:
            patch = None
        if patch is not None:
            result['local_update'] = dict(patch, revision=result['revision'])
    except Exception as error:
        # 保存和来源记录都已完成。保留首音 Timing，让前端只恢复预览。
        result.update(saved=True, refresh_error=str(error) or '编辑已保存，无法生成局部响应')
    return result


def _apply_changes(config, document, timeline, entries, index, entry, payload, visibility_plan, lead_update):
    move_step = None
    if 'move' in payload:
        direction = Fraction(str(payload['move']))
        count = Fraction(str(payload.get('move_count') or '1'))
        if direction not in (-1, 1) or count <= 0:
            raise ValueError('移动方向必须为前或后，移动份数必须大于 0')
        step = duration(validate_value(payload.get('move_value') or '96')) * count * direction
        move_step = step
        previous = entries[index-1] if index else None
        before = duration(previous['value']) + step if previous else None
        after = duration(entry['value']) - step if entry['value'].rstrip('!') != '-' else None
        if (before is not None and before <= 0) or (after is not None and after <= 0):
            raise ValueError('移动后不能与相邻音符重合或越过相邻音符，请减小移动长度')
        if previous:
            previous['value'] = preserve_markers(value_for_duration(before), previous['value'])
        else:
            lead_update = document.rhythm_lead + step
        if after is not None:
            entry['value'] = preserve_markers(value_for_duration(after), entry['value'])
    if 'value' in payload:
        value = validate_value(payload['value'])
        was_end = entry['value'].rstrip('!') == '-'
        entry['value'] = value if '@' in value else preserve_markers(value.rstrip('!'), entry['value'])
        if was_end:
            entries.append({'value': '-', 'visible': False, 'sentinel': True})
    if 'grace' in payload:
        from rhythm_parser.chart.rhythm import note_markers
        base, _, dashed = note_markers(entry['value'])
        kind = payload['grace']
        if kind not in ('before', 'after', 'normal'):
            raise ValueError('未知倚音类型')
        entry['value'] = ('@' if kind == 'after' else '') + base + ('@' if kind == 'before' else '') + ('!' if dashed else '')
    if payload.get('selected') is False and visibility_plan is None:
        from rhythm_parser.chart.rhythm import grace_groups
        owners = grace_groups(entries)
        if owners[index] != index or any(i != index and owner == index for i, owner in enumerate(owners)):
            raise ValueError('请先取消该音符及依附音符的倚音标记，再隐藏音符')
    if 'selected' in payload:
        entry['visible'] = bool(payload['selected'])
    if 'solid' in payload:
        entry['value'] = entry['value'].rstrip('!') + ('' if payload['solid'] else '!')
    if not entry.get('visible', True) and visibility_plan is None:
        if len([item for item in entries if not item.get('sentinel')]) <= 1:
            raise ValueError('至少需要保留一个音符')
        if index > 0:
            previous = entries[index-1]
            if entry['value'].rstrip('!') == '-':
                previous['value'] = '-' + ('!' if previous['value'].endswith('!') else '')
            else:
                merged_duration = duration(previous['value'])+duration(entry['value'])
                if config.is_phi:
                    previous['value'] = preserve_markers(value_for_duration(merged_duration), previous['value'])
                else:
                    previous['value'] = value_for_duration(merged_duration) + ('!' if previous['value'].endswith('!') else '')
        else:
            old_positions = layout(config, document, entries, timeline)
            next_source = timeline.beat_at_ms(adjusted_time(config, entries[1]['source_ms']))
            lead_update = (Fraction(str(old_positions[1])) - Fraction(str(next_source))).limit_denominator(1000000)
        entries.pop(index)
    return move_step, lead_update


def _save_changes(config, document, entries, entry, payload, candidate, lead_update):
    from rhythm_parser.files import atomic_write
    state_path = config.phi_path if config.is_phi else config.aff_path
    result = {}
    if config.is_phi and ('selected' in payload or 'solid' in payload or candidate):
        from rhythm_parser.games.phigros.phi import edit
        coordinate = entry['source_id'].removeprefix('phi:')
        edit(state_path, coordinate, visible=payload.get('selected', True) if candidate else payload.get('selected'),
             dashed=(not payload['solid']) if 'solid' in payload else None)
    else:
        if 'selected' in payload:
            from rhythm_parser.games.arcaea.aff import set_visibility
            time = entry['source_ms']
            set_visibility(config.aff_path, visible_ms=[time] if payload['selected'] else [],
                           hidden_ms=[] if payload['selected'] else [time])
    if (not config.is_phi and entry in entries and entry.get('source_ms') is not None
            and ('solid' in payload or candidate)):
        from rhythm_parser.games.arcaea.aff import set_dashed
        set_dashed(config.aff_path, entry['source_ms'], entry['value'].endswith('!'))
    if lead_update is not None:
        saved_text = set_timing_metadata(document.text, {'rhythm_lead': str(lead_update)})
        atomic_write(config.timing_path, saved_text)
        result.update(timing_text=saved_text, timing_saved_text=saved_text)
    save_entries(config.rhythm_path, entries)
    # 最后在曲目配置锁内原子写入来源，避免回滚时覆盖其他难度的配置。
    result['revision'] = remember_sources(config, entries)
    return result


def _interval_fields(config, timeline, source_ms, gap):
    from rhythm_parser.chart.rhythm import duration_metadata
    start = adjusted_time(config, source_ms)
    end = adjusted_time(config, source_ms + gap) if gap is not None else None
    return duration_metadata(timeline, start, gap, 'phi', end_ms=end)


def _removed_candidate(context, plan, source_id, payload):
    from rhythm_parser.render.svg import note_color
    config, timeline = context['config'], context['timeline']
    coordinate = Fraction(source_id.removeprefix('phi:'))
    entry = context['entry_by_id'].get(source_id)
    beat = plan['candidate_layout_updates'].get(source_id)
    value = context['fit']['values'].get(coordinate)
    if entry is None or beat is None or not value or not re.fullmatch(r'\d{1,2}\.?!?', value):
        return None
    time = float(entry['source_ms'])
    times = context['all_source_times']
    following = bisect_right(times, time + 5)
    gap = times[following] - time if following < len(times) else None
    group = context['fit']['notes_by_coordinate'].get(coordinate, ())
    drag = bool(group) and all(note.kind == 'drag' for note in group)
    display = (payload.get('display_value') or '') if drag else value.rstrip('!')
    return dict(source_id=source_id, beat=float(beat), value=value,
                duration_value=value.rstrip('!'), source_value=display,
                insertion_value=value.rstrip('!') != '-', dashed=drag,
                color=note_color(display or '-'),
                delta_ms=float(timeline.ms_at_beat(beat))-adjusted_time(config, time),
                **({'display_value': display, 'display_source_value': True} if drag else {}),
                **_interval_fields(config, timeline, time, gap))


def _visibility_update(context, entries, index, plan, payload):
    from rhythm_parser.chart.rhythm import visible_source_durations
    from rhythm_parser.render.audio import playback_hits
    from rhythm_parser.render.svg import note_color
    config, timeline = context['config'], context['timeline']
    removed_id = plan['removed']
    removed = _removed_candidate(context, plan, removed_id, payload) if removed_id else None
    if removed_id and removed is None:
        return None
    if not _simple_graphics(e['value'] for e in entries[max(0,index-2):index+3]):
        return None
    changed = {e['source_id'] for e in plan['updates']}
    positions = plan['layout_updates']
    inserted_id = (plan['inserted'] or {}).get('source_id')
    affected = changed | positions.keys()
    if inserted_id:
        affected.add(inserted_id)
    gaps = visible_source_durations(entries)
    updates, inserted = [], []
    for row, entry in enumerate(entries):
        key = entry.get('source_id')
        if key not in affected:
            continue
        raw = entry['value']
        if not _simple_graphics((raw,)):
            return None
        value = raw.rstrip('!')
        time = float(entry['source_ms'])
        fields = _interval_fields(config, timeline, time, gaps[row] if value != '-' else None)
        update = _local_note_update(entry, color=note_color(value), **fields)
        if key in changed or key == inserted_id:
            update.update(duration_value=value, saved_value=False, insertion_value=key == inserted_id)
        if key == inserted_id:
            update.update(index=row, beat=float(plan['candidate_beat']), selected=True,
                          source_ms=adjusted_time(config, time))
            inserted.append(update)
        else:
            if key in positions:
                update['beat'] = positions[key]
            updates.append(update)
    return dict(updated_notes=updates, inserted_notes=inserted,
                removed_ids=[removed_id] if removed_id else [], removed_candidate=removed,
                candidate_updates=[dict(source_id=key, beat=beat)
                                   for key, beat in plan['candidate_layout_updates'].items()
                                   if key not in (removed_id, inserted_id)],
                audio_updates=playback_hits(config))


def _ordinary_update(config, timeline, entries, index, available, payload, old_value, step):
    from rhythm_parser.render.svg import note_color
    fields = set(payload) - {'folder', 'chart', 'source', 'timing_text', 'display_beat',
                             'source_id', 'display_value', 'index', 'revision'}
    entry = entries[index]
    if fields == {'value'} and entry['value'].rstrip('!') != '-':
        return _value_update(config, timeline, entries, index, available, payload, old_value)
    if not _simple_graphics(e['value'] for e in entries[max(0,index-2):index+3]):
        return None
    if fields == {'solid'} and entry['value'].rstrip('!') != '-':
        from rhythm_parser.render.audio import playback_hits
        return _local_note_update(entry, index=index, audio_updates=playback_hits(config))
    if (step is None or fields - {'move', 'move_value', 'move_count'} or index == 0
            or index+1 >= len(entries) or entries[index+1].get('sentinel')):
        return None
    left, right = entries[index-1]['source_ms'], entries[index+1]['source_ms']
    represented = {item.get('source_id') for item in entries}
    if any(left <= item['time'] <= right and item['id'] not in represented for item in available):
        return None
    updates = []
    for row in (index-1, index):
        item = entries[row]
        value = item['value'].rstrip('!')
        updates.append(_local_note_update(item, index=row, duration_value=value,
                                          position_shift=float(step) if row == index else 0,
                                          color=note_color(value)))
    if payload.get('display_beat') is not None:
        moved = timeline.ms_at_beat(Fraction(str(payload['display_beat'])) + step)
        updates[-1]['delta_ms'] = float(moved)-adjusted_time(config, entry['source_ms'])
    return {'updated_notes': updates}


def _value_update(config, timeline, entries, index, available, payload, old_value):
    from rhythm_parser.render.svg import note_color
    entry = entries[index]
    end = len(entries) - 1 - int(bool(entries[-1].get('sentinel')))
    if not _simple_graphics(entries[row]['value'] for row in range(index, end+1)):
        return None
    total = duration(entry['value'])
    shift = total-duration(old_value)
    start = float(entry.get('source_ms') or 0)
    following = entries[index+1] if index < end else None
    stop = float(following['source_ms']) if following else None
    beat = payload.get('display_beat')
    represented = {e.get('source_id') for e in entries}
    candidates = []
    for item in available:
        time = float(item['time'])
        if time <= start or item['id'] in represented:
            continue
        if stop is not None and time < stop:
            if config.is_phi or beat is None:
                return None
            ratio = source_interval_ratio(config, timeline, time, entry, following)
            left, _ = split_source_interval(config, total, ratio)
            candidates.append(dict(source_id=item['id'], beat=float(Fraction(str(beat))+left)))
        elif shift:
            candidates.append(dict(source_id=item['id'], position_shift=float(shift)))
    value = entry['value'].rstrip('!')
    note = _local_note_update(entry, index=index, duration_value=value, saved_value=True,
                              color=note_color(value))
    move = (dict(start_index=index+1, end_index=end, shift=float(shift))
            if shift and index < end else None)
    return dict(updated_notes=[note], position_shift_range=move, candidate_updates=candidates)


def candidates(path, offset_ms=0, original_path=None):
    path = Path(path)
    if path.suffix.lower() == '.aff':
        from rhythm_parser.games.arcaea.aff import hidden_candidates
        from rhythm_parser.games.arcaea.aff import note_times
        ordinary, _ = note_times(path)
        normal_times = [float(item[0]) for item in ordinary]
        omitted = [item for item in hidden_candidates(path) if match_time(normal_times, float(item['time']), 5) is None]
        unique = []
        for item in sorted(omitted, key=lambda value: (value['time'], value['id'])):
            if not unique or abs(item['time']-unique[-1]['time']) > 1:
                unique.append(item)
        return unique
    raise ValueError("AFF candidates require an .aff file")
