"""Timing 保存业务：持久化 Timing 文本，并在 Phigros 来源下尝试同步节奏映射。

调用方必须持有对应任务的 job.lock；锁覆盖忙碌检查、旧 Timing 读取、解析、
映射计划与全部写盘，与原 do_POST /api/timing 分支的锁边界一致。
"""
from dataclasses import replace

from rhythm_parser.config import load_config
from rhythm_parser.files import atomic_write, file_transaction
from rhythm_parser.chart.timing import (
    canonical_note_start, chart_first_note_beat, format_fraction,
    normalize_timing_text, parse_timing_text, read_timing
)
from rhythm_parser.chart.rhythm import save_entries
from rhythm_parser.chart.editing import remember_sources, phi_timing_rhythm_plan


def save_timing(root, directory, chart, payload, job):
    if job.state['status'] == 'running':
        raise ValueError('请先等待任务完成，再保存 timing')
    path = directory / f'timing_{chart}.txt'
    try:
        old_document = read_timing(path) if path.is_file() else None
    except ValueError:
        old_document = None
    text = normalize_timing_text(payload['text'])
    document = parse_timing_text(text, path)
    text = canonical_note_start(document)
    document = parse_timing_text(text, path)
    source = payload.get('source', 'arcaea')
    rhythm_path = directory / f'rhythm_{chart}.txt'
    updates = 0
    preserved = 0
    unknown = 0
    timing_notice = ''
    config = replace(load_config(root / 'config.txt'),
                     folder=directory.name, chart=chart, source=source,
                     offset=document.offset, offset_position=document.offset_position)
    entries = None
    mapping_record_only = False
    if source == 'phi' and old_document is None and rhythm_path.is_file():
        timing_notice = 'Timing 已保存，旧 Timing 无法可靠解析，节奏未自动改写。可手动重新分析。'
    if (source == 'phi' and old_document is not None and rhythm_path.is_file()
            and config.phi_path.is_file()):
        try:
            entries, updates, preserved, unchanged, unknown = phi_timing_rhythm_plan(
                config, old_document, document)
            if not updates and entries is not None:
                if unknown:
                    timing_notice = (f'Timing 已保存，保留 {preserved} 个手动间隔，'
                                     f'{unknown} 个来源无法确认。可手动重新分析。')
                elif preserved:
                    timing_notice = (f'Timing 已保存，保留 {preserved} 个手动间隔，'
                                     '其余来源已确认并记录新 Timing 映射。')
                else:
                    timing_notice = 'Timing 已保存，自动时值在新 Timing 下保持不变。'
                mapping_record_only = not unknown
            elif preserved or unknown:
                timing_notice = (f'Timing 已保存，自动更新 {updates} 个间隔，'
                                 f'保留 {preserved} 个手动间隔，{unknown} 个来源无法确认。')
        except (ValueError, TypeError, KeyError, OSError):
            entries, updates, preserved = None, 0, 0
            timing_notice = 'Timing 已保存，但现有节奏来源无法可靠匹配，未自动改写。可手动重新分析。'
    value = chart_first_note_beat(load_config(root / 'config.txt'), document)
    paths = [path]
    if entries is not None and (updates or mapping_record_only):
        paths.extend((rhythm_path, directory / 'config.txt'))
    with file_transaction(paths):
        atomic_write(path, text)
        if entries is not None and updates:
            save_entries(rhythm_path, entries)
        if entries is not None and (updates or mapping_record_only):
            remember_sources(config, entries, record_timing=not unknown)
    return {'ok': True, 'text': text, 'first_note_beat': format_fraction(value),
            'rhythm_updates': updates, 'rhythm_preserved': preserved,
            'timing_notice': timing_notice}
