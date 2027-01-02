"""Per-difficulty manual overrides for live and exported note labels."""
import json
import hashlib

from rhythm_parser.files import atomic_write

FIELDS = {'below_size': {4.8, 5.4, 5.7}, 'below_indent': {-1, 0, 1, 2}}


def _path(config):
    source = config.game
    return config.chart_dir / f'.note-display-{source}-{config.chart}.json'


def records(config):
    path = _path(config)
    if not path.is_file():
        return []
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return []
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def signature(config):
    path = _path(config)
    digest = hashlib.sha256(path.read_bytes() if path.is_file() else b'')
    if config.ring_mask or path.is_file():
        digest.update(b'outline-v3:' + bytes([config.ring_mask]))
    return digest.hexdigest()


def _match_record(saved, index, source_id, source_counts):
    exact = [item for item in saved if item.get('index') == index and item.get('source_id') == source_id]
    candidates = [item for item in saved if item.get('source_id') == source_id] if isinstance(source_id, str) else []
    if isinstance(source_id, str) and source_counts.get(source_id) == 1 and candidates:
        record = exact[-1] if exact else candidates[-1]
        merged = {}
        for item in candidates:
            merged.update(item.get('overrides') if isinstance(item.get('overrides'), dict) else {})
        return record, merged, candidates
    if exact:
        record = exact[-1]
        overrides = record.get('overrides') if isinstance(record.get('overrides'), dict) else {}
        return record, dict(overrides), exact
    return None, {}, []


def apply_to_notes(config, notes):
    saved = records(config)
    current = {}
    for note in notes:
        note.pop('display_override', None)
        source_id = note.get('source_id')
        if source_id:
            current[source_id] = current.get(source_id, 0) + 1
    for note in notes:
        source_id = note.get('source_id')
        _, overrides, _ = _match_record(saved, note.get('index'), source_id, current)
        if overrides:
            note['display_override'] = overrides


def save(config, items):
    from rhythm_parser.chart.editing import hydrate
    from rhythm_parser.chart.rhythm import note_markers
    from rhythm_parser.chart.timing import read_timing

    document = read_timing(config.timing_path)
    entries, _ = hydrate(config, document, persist=False)
    saved = records(config)
    source_counts = {}
    for entry in entries:
        source_id = entry.get('source_id')
        if isinstance(source_id, str):
            source_counts[source_id] = source_counts.get(source_id, 0) + 1
    for item in items:
        index = item.get('index')
        source_id = item.get('source_id')
        overrides = item.get('overrides')
        if (not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(entries)
                or entries[index].get('sentinel') or entries[index].get('source_id') != source_id
                or not isinstance(overrides, dict)):
            raise ValueError('音符位置已变化，请重新选择音符')
        record, merged, candidates = _match_record(saved, index, source_id, source_counts)
        grace = note_markers(entries[index]['value'])[1]
        if record is not None and isinstance(source_id, str) and source_counts.get(source_id) == 1:
            record['index'] = index
            record['overrides'] = merged
            for duplicate in candidates:
                if duplicate is not record:
                    saved.remove(duplicate)
        if record is None:
            record = {'index': index, 'source_id': source_id, 'overrides': {}}
            saved.append(record)
        for name, value in overrides.items():
            if grace and name in ('below_size', 'below_indent'):
                continue
            if name == 'tuplet':
                valid = value is None or (isinstance(value, int) and not isinstance(value, bool)
                                          and (value == 0 or 2 <= value <= 64))
            elif name == 'sweep' and config.is_maimai:
                valid = value is None or isinstance(value, bool)
            elif name == 'ring':
                valid = value is None or (type(value) is int and 0 <= value <= (3 if config.is_phi else 1))
            elif name in FIELDS:
                valid = value is None or (isinstance(value, (int, float)) and not isinstance(value, bool)
                                          and value in FIELDS[name])
            else:
                raise ValueError('未知的音符显示设置')
            if not valid:
                raise ValueError('音符显示设置无效')
            if value is None:
                record['overrides'].pop(name, None)
            else:
                record['overrides'][name] = value
        if not record['overrides']:
            saved.remove(record)
    path = _path(config)
    if saved:
        atomic_write(path, json.dumps(saved, ensure_ascii=False, separators=(',', ':')))
    else:
        path.unlink(missing_ok=True)
    return {'ok': True}
