from fractions import Fraction
import hashlib
import json
from pathlib import Path
from bisect import bisect_right
from rhythm_parser.chart.rhythm import (
    read_entries, duration, validate_value, save_entries, stacked_beats, revision, normalize_value,
    merge_hidden, source_note_value, preserve_markers
)
from rhythm_parser.chart.timing import read_timing, parse_timing_text, set_timing_metadata
from rhythm_parser.games.phigros.phi import read_phi, analysis_times
from rhythm_parser.games.arcaea.aff import note_times, unique_note_times
from rhythm_parser.chart.timing import match_time

def source_signature(config, available=None, *, legacy=False):
    if config.is_maimai:
        from rhythm_parser.games.maimai.mai import read
        read(config.processed_path)
        return revision(config.processed_path)
    if config.is_phi:
        from rhythm_parser.games.phigros.phi import candidates_from_notes, read
        notes = read(config.phi_path)[1]
        if available is None:
            available = candidates_from_notes(notes)
    elif available is None:
        available = available_candidates(config, legacy=legacy)
    semantic = [(str(item['id']), float(item['time']), item['type'])
                for item in available]
    if config.game == 'arcaea':
        semantic.append(('marked', [(float(time), bool(marked)) for time, marked in note_times(config.aff_path)[0]]))
    else:
        semantic.append(('notes', [(str(n.bpm), str(n.time), n.kind, str(n.duration), n.state)
                                    for n in notes]))
    return hashlib.sha256(json.dumps(semantic, separators=(',', ':')).encode('utf-8')).hexdigest()


def matches_source(config, record, available=None):
    signature = record.get('source')
    return signature == source_signature(config, available) or (
        config.game == 'arcaea' and not record.get('time_ids') and
        signature == source_signature(config, legacy=True))


def remember_sources(config, entries, *, record_timing=True, available=None):
    ordered = None
    if config.game == 'arcaea':
        ordered = available_candidates(config)
        if available is not None:
            available[:] = ordered
        by_time = {item['time']: item for item in ordered}
        for entry in entries:
            if entry.get('sentinel'):
                continue
            item = by_time.get(entry['source_ms'])
            if item is None:
                raise ValueError('AFF 更新后音符来源无法唯一匹配，编辑已回滚')
            entry['source_id'] = item['id']
            entry.pop('origin', None)
            if item['type'] != 'normal':
                entry['origin'] = 'arc'
    # 记录按业务行位置保存，读取与编辑按「行号+来源」定位，不因个别行重复
    # 来源拒绝整次保存；必须唯一的显隐与来源回写在各自操作处就地判断
    # （insertion.py 的 plan_visibility_change / apply_visibility_plan）。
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
    if config.game != 'arcaea' and available is not None:
        ordered = available_candidates(config)
        available[:] = ordered
    data = {'version': 2, 'source': source_signature(config, ordered),
            'rhythm': revision(config.rhythm_path),
            'values': [entry['value'] for entry in entries],
            'entries': [{key: value for key, value in entry.items()
                         if key in ('source_ms', 'source_id', 'origin', 'sentinel')} for entry in entries]}
    if config.game == 'arcaea':
        data['time_ids'] = True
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
    return config.game


def available_candidates(config, times=None, *, legacy=False):
    if config.is_maimai:
        from rhythm_parser.games.maimai.mai import candidates as mai_candidates
        return mai_candidates(config.processed_path)
    if config.is_phi:
        from rhythm_parser.games.phigros.phi import candidates as phi_candidates
        return phi_candidates(config.phi_path)
    path = config.aff_path
    extra = candidates(path) if path.exists() else []
    ordinary = [dict(id=f'note:{index}' if legacy else f'aff-ms:{int(time)}', time=time, type='normal', category='原谱面音符')
                for index, time in enumerate(source_times(config) if times is None else times)]
    if not legacy:
        for item in extra:
            item['id'] = f"aff-ms:{int(item['time'])}"
    return sorted(extra + ordinary, key=lambda item: item['time'])


def source_times(config):
    if config.is_maimai:
        from rhythm_parser.games.maimai.mai import read
        return [e['time'] for e in read(config.processed_path)['events'] if not e.get('hidden')]
    if config.is_phi:
        return [float(time) for time in analysis_times(read_phi(config.phi_path, 0))]
    return [float(time) for time in unique_note_times(config.aff_path)]


def adjusted_time(config, raw_time):
    return float(raw_time) - (config.offset if config.game != 'arcaea' else 0)


def is_normal_source(entry):
    source_id = entry.get('source_id', '')
    return source_id.startswith(('aff-ms:', 'phi:', 'mai:')) and not entry.get('origin')


def hydrate(config, document, *, persist=True):
    entries = read_entries(config.rhythm_path)
    actual = source_times(config)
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
    available = available_candidates(config, actual)
    stored = read(config.chart_dir).get(f'source_references_{config.chart}')
    cached = None
    if stored:
        record = json.loads(stored)
        changed = not matches_source(config, record, available)
        migrate = config.game == 'arcaea' and not record.get('time_ids')
        same_revision = record.get('rhythm') == revision(config.rhythm_path)
        if changed:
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
        if migrate and not changed:
            for reference in cached:
                if not reference.get('sentinel'):
                    reference['source_id'] = f"aff-ms:{int(reference['source_ms'])}"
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
    bind_durations(entries, actual, available)
    if persist and (not stored or changed or migrate or not same_revision):
        remember_sources(config, entries)
    return entries, available


def bind_durations(entries, actual, available):
    pool = sorted(set(actual + [item['time'] for item in available]))
    for entry in entries:
        duration_pool = actual if is_normal_source(entry) else pool
        index = bisect_right(duration_pool, entry['source_ms']+5) if entry.get('source_ms') is not None else len(duration_pool)
        next_time = duration_pool[index] if index < len(duration_pool) else None
        entry['source_duration_ms'] = max(0, next_time-float(entry['source_ms'])) if next_time is not None and entry.get('source_ms') is not None else None


def layout(config, document, entries, timeline=None):
    timeline = timeline or document.timeline(config)
    first = entries[0].get('source_ms')
    start = timeline.beat_at_ms(adjusted_time(config, first)) if first is not None else timeline.beat_at_ms(document.start)
    return stacked_beats(entries, start + float(document.rhythm_lead))


def value_for_duration(beats):
    beats = Fraction(str(beats)).limit_denominator(1000000)
    if beats <= 0:
        raise ValueError('插入音符的间隔必须大于 0')
    return normalize_value(str(Fraction(4)/beats))


def split_source_interval(config, total, ratio):
    raw_left = total * ratio
    if config.game != 'arcaea':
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


def candidate_split(config, timeline, previous, following, time):
    ratio = source_interval_ratio(config, timeline, time, previous, following)
    left, right = split_source_interval(config, duration(previous['value']), ratio)
    return left, right, ratio


def candidate_gap_value(config, timeline, time, other_ms, *, before):
    """Shared insert value for the gap against one neighbour row.

    ``before=True`` is the leading gap (candidate before the neighbour),
    otherwise the trailing gap.  The grid choice — Phigros
    ``value_for_duration`` vs Arcaea ``source_note_value`` — is made once
    here for both the mutating insert and the full preview; the offset is
    applied exactly once to each endpoint.
    """
    time_beat = timeline.beat_at_ms(adjusted_time(config, time))
    other_beat = timeline.beat_at_ms(adjusted_time(config, other_ms))
    gap = other_beat-time_beat if before else time_beat-other_beat
    return value_for_duration(gap) if config.game != 'arcaea' else source_note_value(gap, source_kind(config))


def insert_candidate(config, document, entries, candidate, timeline=None):
    sentinel = entries.pop() if entries[-1].get('sentinel') else None
    time = float(candidate['time'])
    # source_ms 缺失或为 None 的行不能参与时间比较：按 +inf 处理（排在候选
    # 之后），避免在定位插入点时就抛裸 TypeError；缺来源时间的邻居在下方
    # 各分支显式拒绝。
    index = next((index for index, entry in enumerate(entries)
                  if (float('inf') if entry.get('source_ms') is None else entry['source_ms']) > time + 1e-4), len(entries))
    mark = ('!' if candidate.get('dashed', candidate.get('type') != 'normal') else '')
    new = {'value': '-'+mark, 'visible': True, 'source_ms': time, 'source_id': candidate['id'],
           'source_duration_ms': None}
    if mark and not config.is_maimai:
        new['origin'] = 'drag' if config.is_phi else 'arc'
    timeline = timeline or document.timeline(config)
    if index == 0:
        if entries[0].get('source_ms') is None:
            raise ValueError('候选缺少来源时间，无法计算拍位')
        new['value'] = candidate_gap_value(config, timeline, time, entries[0]['source_ms'], before=True) + mark
        new['source_duration_ms'] = entries[0]['source_ms']-time
    elif index == len(entries):
        previous = entries[-1]
        if previous.get('source_ms') is None:
            raise ValueError('候选缺少来源时间，无法计算拍位')
        gap_value = candidate_gap_value(config, timeline, time, previous['source_ms'], before=False)
        if config.game != 'arcaea':
            previous['value'] = preserve_markers(gap_value, previous['value'])
        else:
            previous['value'] = gap_value + ('!' if previous['value'].endswith('!') else '')
        previous['source_duration_ms'] = time-previous['source_ms']
    else:
        previous, following = entries[index-1], entries[index]
        if previous.get('source_ms') is None or following.get('source_ms') is None:
            raise ValueError('候选缺少来源时间，无法计算拍位')
        left, right, _ = candidate_split(config, timeline, previous, following, time)
        left_value = value_for_duration(left)
        previous['value'] = (preserve_markers(left_value, previous['value']) if config.game != 'arcaea'
                             else left_value + ('!' if previous['value'].endswith('!') else ''))
        new['value'] = value_for_duration(right) + mark
        previous['source_duration_ms'] = time-previous['source_ms']
        new['source_duration_ms'] = following['source_ms']-time
    entries.insert(index, new)
    if sentinel is not None and entries[-1]['value'].rstrip('!') != '-':
        entries.append(sentinel)
    return index


def edit_note(config, payload, *, candidate=False, saved=None):
    paths = {config.rhythm_path, config.timing_path}
    paths.add(config.processed_path)
    from rhythm_parser.files import file_transaction
    with file_transaction(paths):
        return _edit_note(config, payload, candidate=candidate, saved=saved)


def save_note_rows(config, payload):
    """Persist final editor row values without hydrating or laying out the chart."""
    from rhythm_parser.config import read, write
    from rhythm_parser.files import atomic_write, file_transaction

    expected = payload.get('revision')
    rows = payload.get('rows')
    if not isinstance(rows, list) or not rows:
        raise ValueError('请选择要保存的音符行')
    if not isinstance(expected, str):
        raise ValueError('谱面版本缺失，请重新打开预览再编辑')
    source_path = config.processed_path
    record_key = f'source_references_{config.chart}'
    current_revision = revision(config.rhythm_path)
    if expected != current_revision:
        raise ValueError('谱面已改变，请重新打开预览再编辑')
    entries = read_entries(config.rhythm_path)
    values = read(config.chart_dir)
    try:
        record = json.loads(values[record_key])
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError('音符来源映射缺失或损坏，请重新分析谱面') from error
    references = record.get('entries')
    if (record.get('version') != 2 or not isinstance(references, list)
            or len(references) != len(entries) or record.get('rhythm') != current_revision):
        raise ValueError('音符来源映射与谱面行不匹配，请重新分析谱面')

    if config.is_maimai and not matches_source(config, record):
        raise ValueError('舞萌原谱音符来源已变化，请先重新分析再编辑')
    seen, source_changes = set(), {}
    sentinel_added = False
    for item in rows:
        if not isinstance(item, dict):
            raise ValueError('音符行数据无效')
        index = item.get('index')
        if (not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(entries)
                or references[index].get('sentinel')):
            raise ValueError('音符位置无效')
        if index in seen or item.get('source_id') != references[index].get('source_id'):
            raise ValueError('音符位置或来源已改变，请重新打开预览再编辑')
        seen.add(index)
        entry = entries[index]
        old_value = entry['value']
        if 'value' in item:
            raw = item['value']
            if not isinstance(raw, str) or raw.endswith('!') or raw.rstrip('!') == '-':
                raise ValueError('音符时值无效')
            value = validate_value(raw)
        else:
            value = old_value.rstrip('!')
        if 'solid' in item:
            if not isinstance(item['solid'], bool):
                raise ValueError('音符实虚状态无效')
            dashed = not item['solid']
            value = value.rstrip('!') + ('!' if dashed else '')
            if dashed != old_value.endswith('!'):
                source_id = references[index].get('source_id')
                source_ms = references[index].get('source_ms')
                if not isinstance(source_id, str):
                    raise ValueError('音符来源无效')
                if source_id in source_changes and source_changes[source_id][1] != dashed:
                    raise ValueError('同一原谱音符不能同时设置为实音和虚音')
                source_changes[source_id] = (source_ms, dashed)
        else:
            value += '!' if old_value.endswith('!') else ''
        entry['value'] = value
        if old_value.rstrip('!') == '-' and value.rstrip('!') != '-':
            entries.append({'value': '-', 'visible': False, 'sentinel': True})
            references.append({'sentinel': True, 'visible': False})
            sentinel_added = True

    timing_text = None
    if 'lead_delta' in payload:
        from rhythm_parser.chart.timing import read_timing
        document = read_timing(config.timing_path)
        lead = Fraction(str(document.rhythm_lead)) + Fraction(str(payload['lead_delta']))
        timing_text = set_timing_metadata(document.text, {'rhythm_lead': str(lead)})

    paths = {config.rhythm_path}
    if source_changes:
        paths.add(source_path)
    if timing_text is not None:
        paths.add(config.timing_path)
    with file_transaction(paths):
        if revision(config.rhythm_path) != current_revision:
            raise ValueError('谱面已改变，请重新打开预览再编辑')
        if source_changes:
            if config.is_maimai:
                from rhythm_parser.games.maimai.mai import edit
                edit(source_path, {key: {'dashed': dashed} for key, (_, dashed) in source_changes.items()})
            elif config.is_phi:
                from rhythm_parser.games.phigros.phi import edit
                for source_id, (_, dashed) in source_changes.items():
                    if not source_id.startswith('phi:'):
                        raise ValueError('Phigros 音符来源无效')
                    edit(source_path, source_id.removeprefix('phi:'), dashed=dashed)
            else:
                from rhythm_parser.games.arcaea.aff import set_dashed
                for source_id, (source_ms, dashed) in source_changes.items():
                    if source_ms is None:
                        raise ValueError('Arcaea 音符来源时间无效')
                    set_dashed(source_path, source_ms, dashed)
        if timing_text is not None:
            atomic_write(config.timing_path, timing_text)
        record['values'] = save_entries(config.rhythm_path, entries)
        saved_revision = revision(config.rhythm_path)
        record['rhythm'] = saved_revision
        if sentinel_added:
            record['entries'] = references
        if source_changes:
            record['source'] = source_signature(config)
        write(config.chart_dir, {record_key: json.dumps(record, separators=(',', ':'))})

    result = {'revision': saved_revision}
    if timing_text is not None:
        result.update(timing_text=timing_text, timing_saved_text=timing_text)
    return result


def phi_timing_rhythm_plan(config, old_document, document, entries=None):
    """Return an in-memory rhythm update for a Phigros Timing change."""
    from dataclasses import replace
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
    # Preview already binds the saved rows to the source chart. Reuse those rows
    # instead of repeating source discovery and row binding for the old Timing.
    entries = ([dict(entry) for entry in entries] if entries is not None else
               hydrate(old_config, old_document, persist=False)[0])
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


def _phi_visibility_plan(config, document, entries, timeline, coordinate, visible, context=None):
    from rhythm_parser.games.phigros.phi import read
    from rhythm_parser.games.phigros.insertion import build_context, plan_visibility_change, apply_visibility_plan
    from rhythm_parser.games.phigros.quantization import configured_fallback

    if context is None:
        main, notes = read(config.phi_path)
        baseline_layout=layout(config,document,entries,timeline)
        context = build_context(config, notes, main,
                                fallback_grid=configured_fallback(config), entries=entries,
                                baseline_layout=baseline_layout, timeline=timeline, timings=document.display_events(),
                                offset=config.offset)
    plan = plan_visibility_change(context, entries, coordinate, visible)
    updated_entries, index = apply_visibility_plan(entries, plan, duplicates=context['duplicates'])
    return plan, updated_entries, index


def _edit_note(config, payload, *, candidate=False, saved=None):
    expected = payload.get('revision')
    if expected and expected != revision(config.rhythm_path):
        raise ValueError('谱面已改变，请重新打开预览再编辑')
    document = parse_timing_text(payload['timing_text']) if payload.get('timing_text') else read_timing(config.timing_path)
    if config.game != 'arcaea' and config.offset != document.offset:
        from dataclasses import replace
        config = replace(config, offset=document.offset, offset_position=document.offset_position)
    timeline = document.timeline(config)
    context = None
    if saved:
        entries, available, context = saved['entries'], saved['available'], saved['context']
    else:
        entries, available = hydrate(config, document)
    lead_update = None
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
                visibility_plan, entries, index = _phi_visibility_plan(
                    config, document, entries, timeline, coordinate, True, context)
                lead_update = visibility_plan['lead_update']
            else:
                first_ms = entries[0].get("source_ms")
                index = insert_candidate(config, document, entries, item, timeline)
                if index == 0:
                    first_ms = adjusted_time(config, first_ms) if first_ms is not None else document.start
                    first_beat = timeline.beat_at_ms(first_ms) + float(document.rhythm_lead)
                    new_source = timeline.beat_at_ms(adjusted_time(config, entries[0]['source_ms']))
                    lead_update = (Fraction(str(first_beat))-duration(entries[0]['value'])-Fraction(str(new_source))).limit_denominator(1000000)
    else:
        # 保存目标由前端以「业务行 index + 来源 source_id」唯一确认后同送
        # （player.js commit：同源多行时先按当前业务行+来源确认，确认不了
        # 就拒绝保存）。后端必须按该业务行精确定位：行号处的来源必须与
        # source_id 一致才命中；不得用 next() 取同源第一行静默改错音符。
        source_id = payload.get('source_id')
        index = int(payload.get('index', -1))
        if (not 0 <= index < len(entries) or entries[index].get('sentinel')
                or (source_id and entries[index].get('source_id') != source_id)):
            raise ValueError('音符位置无效')
    entry = entries[index]
    if (visibility_plan is None and config.is_phi and 'selected' in payload
            and bool(payload['selected']) != bool(entry.get('visible', True))):
        coordinate = Fraction(str(entry['source_id'].removeprefix('phi:')))
        visibility_plan, entries, index = _phi_visibility_plan(
            config, document, entries, timeline, coordinate, bool(payload['selected']), context)
        lead_update = visibility_plan['lead_update']
    lead_update = _apply_changes(config, document, timeline, entries, index, entry,
                                 payload, visibility_plan, lead_update, candidate)
    result = _save_changes(config, document, entries, entry, payload, candidate, lead_update, available)
    if saved is not None:
        saved.update(entries=entries, available=available)
    if payload.get('selected') is not False:
        result['edited_index'] = index
    return result


def _apply_changes(config, document, timeline, entries, index, entry, payload, visibility_plan, lead_update,
                   candidate=False):
    if candidate and 'solid' in payload:
        entry['value'] = entry['value'].rstrip('!') + ('' if payload['solid'] else '!')
    if payload.get('selected') is False and visibility_plan is None:
        from rhythm_parser.chart.rhythm import grace_groups
        owners = grace_groups(entries)
        if owners[index] != index or any(i != index and owner == index for i, owner in enumerate(owners)):
            raise ValueError('请先取消该音符及依附音符的倚音标记，再隐藏音符')
    if 'selected' in payload:
        entry['visible'] = bool(payload['selected'])
    if not entry.get('visible', True) and visibility_plan is None:
        if len([item for item in entries if not item.get('sentinel')]) <= 1:
            raise ValueError('至少需要保留一个音符')
        if index > 0:
            previous = entries[index-1]
            if entry['value'].rstrip('!') == '-':
                previous['value'] = '-' + ('!' if previous['value'].endswith('!') else '')
            else:
                merged_duration = duration(previous['value'])+duration(entry['value'])
                if config.game != 'arcaea':
                    previous['value'] = preserve_markers(value_for_duration(merged_duration), previous['value'])
                else:
                    previous['value'] = value_for_duration(merged_duration) + ('!' if previous['value'].endswith('!') else '')
        else:
            old_positions = layout(config, document, entries, timeline)
            next_source = timeline.beat_at_ms(adjusted_time(config, entries[1]['source_ms']))
            lead_update = (Fraction(str(old_positions[1])) - Fraction(str(next_source))).limit_denominator(1000000)
        entries.pop(index)
    return lead_update


def _save_changes(config, document, entries, entry, payload, candidate, lead_update, available):
    from rhythm_parser.files import atomic_write
    state_path = config.processed_path
    result = {}
    if config.is_maimai:
        from rhythm_parser.games.maimai.mai import edit
        change = {'hidden': not payload.get('selected', True)}
        if 'solid' in payload:
            change['dashed'] = not payload['solid']
        edit(state_path, {entry['source_id']: change})
    elif config.is_phi and ('selected' in payload or candidate):
        from rhythm_parser.games.phigros.phi import edit
        coordinate = entry['source_id'].removeprefix('phi:')
        edit(state_path, coordinate, visible=payload.get('selected', True) if candidate else payload.get('selected'),
             dashed=(not payload['solid']) if candidate and 'solid' in payload else None)
    else:
        if candidate and 'solid' in payload:
            from rhythm_parser.games.arcaea.aff import set_visibility_and_dashed
            time = entry['source_ms']
            set_visibility_and_dashed(
                config.aff_path,
                visible_ms=[time] if payload.get('selected') is True else [],
                hidden_ms=[time] if payload.get('selected') is False else [],
                dashed_ms=[time], dashed=entry['value'].endswith('!'))
        elif 'selected' in payload:
            from rhythm_parser.games.arcaea.aff import set_visibility
            time = entry['source_ms']
            set_visibility(config.aff_path, visible_ms=[time] if payload['selected'] else [],
                           hidden_ms=[] if payload['selected'] else [time])
    if lead_update is not None:
        saved_text = set_timing_metadata(document.text, {'rhythm_lead': str(lead_update)})
        atomic_write(config.timing_path, saved_text)
        result.update(timing_text=saved_text, timing_saved_text=saved_text)
    save_entries(config.rhythm_path, entries)
    # 最后在曲目配置锁内原子写入来源，避免回滚时覆盖其他难度的配置。
    result['revision'] = remember_sources(config, entries, available=available)
    return result


def candidates(path):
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
