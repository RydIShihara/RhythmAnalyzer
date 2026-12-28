from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
import json
import os
from rhythm_parser.files import resource_directory, atomic_write
from dataclasses import replace
from contextlib import contextmanager
from threading import RLock

from rhythm_parser import runtime

@dataclass(frozen=True)
class Config:
    root: Path
    folder: str
    chart: int
    version: int = 0
    speed: Fraction = Fraction(1)
    a192: int = 0
    offset: int = 0
    offset_position: str = '0'
    volume: float = 0.7
    longchart: int = 0
    width: int = 1280
    source: str = 'auto'
    first_note_beat: Fraction = Fraction(0)
    first_note_beat_set: bool = False

    @property
    def is_phi(self):
        return self.source == 'phi' or (self.source == 'auto' and (self.chart_dir / f'{self.chart}.json').exists())

    @property
    def assets_dir(self):
        return resource_directory(self.root)

    @property
    def chart_dir(self):
        return self.root / 'charts' / self.folder

    @property
    def timing_path(self):
        return self.chart_dir / f'timing_{self.chart}.txt'

    @property
    def rhythm_path(self):
        return self.chart_dir / f'rhythm_{self.chart}.txt'

    @property
    def aff_path(self):
        return self.chart_dir / f'{self.chart}p.aff'

    @property
    def original_path(self):
        return self.chart_dir / (f'{self.chart}.json' if self.is_phi else f'{self.chart}.aff')

    @property
    def processed_path(self):
        return self.chart_dir / (f'{self.chart}p.phi' if self.is_phi else f'{self.chart}p.aff')

    @property
    def phi_path(self):
        return self.chart_dir / f'{self.chart}p.phi'

    @property
    def rhythm_svg_path(self):
        return self.chart_dir / f'rhythm_{self.chart}.svg'

    @property
    def default_svg_path(self):
        return self.chart_dir / f'default_{self.chart}.svg'

    @property
    def note_audio_path(self):
        return self.chart_dir / f'note_{self.chart}.wav'

    @property
    def video_path(self):
        return self.chart_dir / f'output_{self.chart}.mp4'

    @property
    def topview_path(self):
        return self.chart_dir / f'topview_{self.chart}.mp4'

    @property
    def preview_path(self):
        return self.chart_dir / f'preview_{self.chart}.mp4'

    @property
    def final_path(self):
        return self.chart_dir / f'final_{self.chart}.mp4'


def load_config(path):
    path = Path(path).resolve()
    snapshot = getattr(runtime._task_context, 'config', None)
    if snapshot is not None and path == snapshot.root/'config.txt':
        return snapshot
    values = _read(path)
    # Web jobs pass their own settings without modifying config.txt.
    overrides = json.loads(os.environ.get('RHYTHM_CONFIG', '{}'))
    first_set = 'first_note_beat' in overrides
    values.pop('first_note_beat', None)
    values.update({key: str(value) for key, value in overrides.items()})
    if not values.get('chart'):
        raise ValueError(f'{path}: 缺少配置 chart')
    converters = dict(chart=int, version=int, speed=Fraction, a192=int,
                      volume=float, longchart=int, width=int, source=str,
                      first_note_beat=Fraction)
    converted = {'folder': values.get('folder', '')}
    for key, convert in converters.items():
        if key in values:
            try:
                converted[key] = convert(values[key])
            except (ValueError, ZeroDivisionError) as error:
                raise ValueError(f'{path}: {key} 的值无效: {values[key]}') from error
    raw_offset = values.get('offset','0')
    converted['offset'] = float(raw_offset) if ':' not in raw_offset else 0
    converted['offset_position'] = raw_offset
    config = Config(root=path.parent, first_note_beat_set=first_set, **converted)
    if config.chart not in (2, 3, 4):
        raise ValueError(f'{path}: chart 必须为 2、3 或 4')
    if config.source not in ('auto', 'arcaea', 'phi'):
        raise ValueError('source 必须为 auto、arcaea 或 phi')
    return config


def chart_config(config, *, folder, chart, source, **options):
    """Resolve timing-dependent settings for the selected chart only."""
    selected = replace(config, folder=folder, chart=chart, source=source, **options)
    if selected.timing_path.is_file():
        from rhythm_parser.chart.timing import read_timing
        document = read_timing(selected.timing_path)
        selected = replace(selected, offset=document.offset, offset_position=document.offset_position)
    return selected


def resolve_audio_offset(value, *, timing_path=None, text=None):
    raw = str(value).strip()
    if ':' in raw:
        if not raw.startswith(':'):
            raise ValueError('offset 只使用 :拍数，不使用小节')
        from rhythm_parser.chart.timing import parse_timing_text
        from rhythm_parser.chart.timing import TimeMap
        if text is None:
            if timing_path is None or not timing_path.exists():
                raise ValueError('请先建立 timing，再使用拍数音频偏移')
            text = timing_path.read_text(encoding='utf-8-sig')
        document = parse_timing_text(text)
        clock = TimeMap(document.raw_events,{})
        value = clock.milliseconds(clock.quarter(0)+Fraction(raw[1:]))
    else:
        value = Fraction(raw)
    return int(value) if value.denominator==1 else float(value)


def save_config(path, changes):
    """Preserve comments and unrelated options when the workbench selects a chart."""
    write(Path(path).parent, changes)


_write_lock = RLock()


def read(directory):
    return _read(directory / 'config.txt')


def song_title(directory, values=None):
    values = read(directory) if values is None else values
    return values.get('song_title') or values.get('cover_title') or directory.name


def clean_song_title(value):
    if not isinstance(value, str) or len(value.strip()) > 180 or len(value.splitlines()) > 1:
        raise ValueError('曲名须为单行，最多 180 字')
    return value.strip()


def _read(path):
    if not path.is_file():
        return {}
    return {key.strip(): value.strip() for line in path.read_text(encoding='utf-8-sig').splitlines()
            if not line.lstrip().startswith('#')
            for key, separator, value in [line.partition('=')] if separator}


def write(directory, values):
    with _write_lock, _config_file_lock(directory):
        _write(directory, values)


@contextmanager
def _config_file_lock(directory):
    """Serialize the read-modify-write across rendering processes."""
    with (directory / '.config.lock').open('a+b') as stream:
        stream.seek(0)
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == 'nt':
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream, fcntl.LOCK_UN)


def _write(directory, values):
    path = directory / 'config.txt'
    original = path.read_bytes().decode('utf-8-sig') if path.exists() else ''
    newline = '\r\n' if '\r\n' in original else '\n'
    lines = original.splitlines()
    pending = {key: None if value is None else str(value) for key, value in values.items()}
    result = []
    for line in lines:
        key = line.partition('=')[0].strip()
        if not line.lstrip().startswith('#') and key in pending:
            if pending[key] is not None:
                result.append(key + '=' + pending[key])
        else:
            result.append(line)
    existing = {line.partition('=')[0].strip() for line in lines if not line.lstrip().startswith('#')}
    result.extend(key+'='+value for key, value in pending.items() if key not in existing and value is not None)
    updated = newline.join(result)+newline
    if updated != original:
        atomic_write(path, updated)


def side(directory, default='dark'):
    value = read(directory).get('side', default)
    if value not in ('light', 'dark', 'colorless'):
        raise ValueError('侧必须为光侧、暗侧或消色侧')
    return value
