import json
from functools import lru_cache
import xml.etree.ElementTree as ET


def modification_time(path):
    return path.stat().st_mtime


@lru_cache(maxsize=128)
def mapped_edit(directory, chart, source, processed_time, rhythm_time, config_time, original_time):
    """A visibility edit can legitimately write the processed chart after rhythm."""
    from rhythm_parser.config import Config, read
    from rhythm_parser.chart.editing import source_signature
    from rhythm_parser.chart.rhythm import revision
    config = Config(directory.parent.parent, directory.name, chart, source=source)
    try:
        record = json.loads(read(directory).get(f'source_references_{chart}', '{}'))
        return (record.get('rhythm') == revision(config.rhythm_path)
                and record.get('source') == source_signature(config))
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


@lru_cache(maxsize=256)
def _svg_layout_attributes(path, stamp):
    try:
        with open(path, 'rb') as source:
            data = source.read(16384)
        start = data.find(b'<svg')
        end = data.find(b'>', start)
        if start < 0 or end < 0:
            return None
        root = ET.fromstring(data[start:end+1].removesuffix(b'>') + b'/>' )
        return (root.get('data-rhythm-layout-version'), root.get('data-render-version'),
                root.get('data-a192'), root.get('data-audio-source-signature'))
    except (OSError, ET.ParseError):
        return None


def svg_layout_changed(path, version, a192, audio_signature):
    try:
        stat = path.stat()
        stamp = (stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
    except OSError:
        return True
    attrs = _svg_layout_attributes(str(path), stamp)
    return attrs != ('3', str(int(version)), str(int(a192)), audio_signature)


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
    original = f'{chart}.{"json" if source == "phi" else "aff"}'
    extension = 'phi' if source == 'phi' else 'aff'
    processed = f'{chart}p.{extension}'
    rhythm, timing = f'rhythm_{chart}.txt', f'timing_{chart}.txt'
    original_status = check(processed, (original,))
    stamp = timestamp(processed)
    rhythm_stamp = timestamp(rhythm)
    changed = stamp is not None and rhythm_stamp is not None and stamp > rhythm_stamp
    analysis_inputs = (timing,) if source != 'phi' else ()
    timing_changed = source == 'phi' and phi_timing_changed(directory, chart)
    analyzed = check(rhythm, analysis_inputs, stale=original_status == 'stale' or stamp is None or
        timing_changed or
        (source != 'phi' and timestamp(timing) is None) or (
        changed and not mapped_edit(directory, chart, source, stamp, rhythm_stamp,
                                    timestamp('config.txt'), timestamp(original))))
    audio = f'note_{chart}.wav'
    audio_status = check(audio, (music, processed, timing))
    if config is None:
        from rhythm_parser.config import load_config
        config = load_config(directory.parent.parent/'config.txt')
    music_inputs = tuple(name for name in ('base.ogg','base.mp3','base.wav') if timestamp(name) is not None)
    from rhythm_parser.render.media import audio_source_signature
    audio_paths = (directory / audio, *(directory / ('base.'+ext) for ext in ('ogg','mp3','wav')))
    current_audio_signature = audio_source_signature(audio_paths)
    svg_files = (f'rhythm_{chart}.svg', f'default_{chart}.svg')
    svg_inputs = (rhythm, timing, *music_inputs, *((audio,) if timestamp(audio) is not None else ()))
    svg = [check(name, svg_inputs,
                 stale=analyzed == 'stale' or svg_layout_changed(
                     directory/name, config.version, config.a192, current_audio_signature))
           for name in svg_files]
    video = [check(f'output_{chart}.mp4', (*svg_files, timing, audio),
                   stale=analyzed == 'stale')]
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

    steps = dict(prepare=original_status, analyze=analyzed, svg=group(svg), video=group(video),
                 compose=composed, cover=group(cover))
    if source == 'phi':
        steps['audio'] = audio_status
    return steps, files


def completed_steps(directory, chart, source, config=None):
    return [step for step, status in output_status(directory, chart, source, config)[0].items()
            if status == 'current']
