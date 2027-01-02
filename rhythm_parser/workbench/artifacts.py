import json
from dataclasses import replace
from functools import lru_cache
from rhythm_parser.config import chart_paths


def modification_time(path):
    return path.stat().st_mtime


@lru_cache(maxsize=128)
def mapped_edit(directory, chart, source, processed_time, rhythm_time, config_time, original_time):
    """A visibility edit can legitimately write the processed chart after rhythm."""
    from rhythm_parser.config import Config, read
    from rhythm_parser.chart.editing import matches_source
    from rhythm_parser.chart.rhythm import revision
    config = Config(directory.parent.parent, directory.name, chart, source=source)
    try:
        record = json.loads(read(directory).get(f'source_references_{chart}', '{}'))
        return (record.get('rhythm') == revision(config.rhythm_path)
                and matches_source(config, record))
    except (ValueError, TypeError, OSError):
        return False


def phi_timing_changed(directory, chart):
    from rhythm_parser.config import read
    from rhythm_parser.chart.timing import read_timing
    from rhythm_parser.games.phigros.analysis import timing_mapping_signature
    try:
        record = json.loads(read(directory).get(f'source_references_{chart}', '{}'))
        document = read_timing(directory / f'timing_{chart}.txt')
        current = repr(timing_mapping_signature(document.display_events(), document.offset))
        return record.get('timing_map') != current
    except (ValueError, TypeError, OSError):
        return True


def rhythm_render_changed(directory, chart, config, audio_signature, source=None):
    """Videos rendered before the direct renderer carry no record and are stale.

    The per-chart rhythm_render_<chart> record replaces the old SVG root
    attributes (renderer layout version, render version, audio source
    signature). It is compared by value, never by config.txt timestamps, and a
    missing or unreadable record only makes the existing video regenerable.
    """
    from rhythm_parser.config import read
    from rhythm_parser.render.media import RENDERER_VERSION
    try:
        record = json.loads(read(directory).get(f'rhythm_render_{chart}', '{}'))
    except (ValueError, TypeError, OSError):
        return True
    if not isinstance(record, dict):
        return True
    # RENDERER_VERSION lives in the lightweight media module (no PIL, numpy
    # or strip imports), so the state query never loads the heavy video
    # module while staying in sync with video.py.
    from rhythm_parser.workbench.note_display import signature as display_signature
    if source is not None:
        config = replace(config, folder=directory.name, chart=chart, source=source)
    return (record.get('renderer') != RENDERER_VERSION
            or record.get('version') != int(config.version)
            or record.get('audio') != audio_signature
            or record.get('display') != display_signature(config))


def output_status(directory, chart, source, config=None):
    times, files = {}, {}

    def timestamp(name):
        if name not in times:
            try:
                path = directory / name
                times[name] = path.stat().st_mtime_ns if path.is_file() else None
            except FileNotFoundError:
                times[name] = None
        return times[name]

    def check(name, inputs=(), *, stale=False):
        time = timestamp(name)
        files[name] = ('missing' if time is None else 'stale' if stale or any(
            timestamp(item) is None or timestamp(item) > time or files.get(item) == 'stale'
            for item in inputs) else 'current')
        return files[name]

    music = next((name for name in ('base.ogg', 'base.mp3', 'base.wav') if timestamp(name) is not None), 'base.ogg')
    original, processed = (path.name for path in chart_paths(directory, chart, source))
    rhythm, timing = f'rhythm_{chart}.txt', f'timing_{chart}.txt'
    original_status = check(processed, (original,))
    if source == 'maimai' and original_status == 'stale':
        # One maidata.txt contains all difficulties. Only the edited slots need rebuilding.
        from rhythm_parser.games.maimai.mai import read
        try:
            read(directory / processed)
        except (ValueError, OSError):
            pass
        else:
            original_status = files[processed] = 'current'
    stamp = timestamp(processed)
    rhythm_stamp = timestamp(rhythm)
    changed = stamp is not None and rhythm_stamp is not None and stamp > rhythm_stamp
    # Simai intervals come from the original beat fractions. Timing edits only affect rendering.
    analysis_inputs = (timing,) if source == 'arcaea' else ()
    timing_changed = source == 'phi' and phi_timing_changed(directory, chart)
    analyzed = check(rhythm, analysis_inputs, stale=original_status == 'stale' or stamp is None or
        timing_changed or
        (source != 'phi' and timestamp(timing) is None) or (
        changed and not mapped_edit(directory, chart, source, stamp, rhythm_stamp,
                                    timestamp('config.txt'), timestamp(original))))
    audio = f'note_{chart}.ogg'
    audio_status = check(audio, (music, processed, timing))
    if config is None:
        from rhythm_parser.config import load_config
        config = load_config(directory.parent.parent/'config.txt')
    music_inputs = tuple(name for name in ('base.ogg','base.mp3','base.wav') if timestamp(name) is not None)
    from rhythm_parser.render.media import audio_source_signature
    audio_paths = (directory / audio, *(directory / ('base.'+ext) for ext in ('ogg','mp3','wav')))
    current_audio_signature = audio_source_signature(audio_paths)
    video = [check(f'output_{chart}.mp4', (rhythm, timing, audio, *music_inputs),
                   stale=analyzed == 'stale'
                   or rhythm_render_changed(directory, chart, config, current_audio_signature, source))]
    compose_inputs = [f'output_{chart}.mp4', f'preview_{chart}.mp4']
    if source == 'arcaea':
        topview = f'topview_{chart}.mp4'
        video.append(check(topview, (original, music)))
        compose_inputs.append(topview)
    composed = check(f'final_{chart}.mp4', compose_inputs,
                     stale=any(files.get(name) == 'stale' for name in compose_inputs))
    cover = [check(f'cover_{ratio}.png') for ratio in ('4_3', '16_9')]

    def group(states):
        return 'missing' if 'missing' in states else 'stale' if 'stale' in states else 'current'

    steps = dict(prepare=original_status, analyze=analyzed, video=group(video),
                 compose=composed, cover=group(cover))
    if source in ('phi', 'maimai'):
        steps['audio'] = audio_status
    return steps, files


def completed_steps(directory, chart, source, config=None):
    return [step for step, status in output_status(directory, chart, source, config)[0].items()
            if status == 'current']
