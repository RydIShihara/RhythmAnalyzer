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


SOURCES = ('arcaea', 'phi', 'maimai')


def source_at(directory, chart):
    if (directory / 'maidata.txt').is_file():
        return 'maimai'
    return 'phi' if (directory / f'{chart}.json').is_file() else 'arcaea'


def chart_paths(directory, chart, source):
    if source == 'maimai':
        return directory / 'maidata.txt', directory / f'{chart}p.mai'
    if source == 'phi':
        return directory / f'{chart}.json', directory / f'{chart}p.phi'
    return directory / f'{chart}.aff', directory / f'{chart}p.aff'


def validate_chart(directory, chart, source=None):
    if source == 'maimai' or (directory / 'maidata.txt').is_file():
        from rhythm_parser.games.maimai.simai import summary
        if source not in (None, 'auto', 'maimai') or chart not in summary(directory):
            raise ValueError('请选择 maidata.txt 中已有的舞萌难度')
    elif chart not in (2, 3, 4):
        raise ValueError('难度编号必须为 2、3 或 4')


@dataclass(frozen=True)
class Config:
    root: Path
    folder: str
    chart: int
    version: int = 0
    speed: Fraction = Fraction(1)
    offset: int = 0
    offset_position: str = '0'
    volume: float = 0.7
    longchart: int = 0
    width: int = 1280
    source: str = 'auto'
    first_note_beat: Fraction = Fraction(0)
    first_note_beat_set: bool = False
    show_multi: int = 0
    show_flick: int = 0
    show_break: int = 1
    show_ex: int = 1
    show_sweep: int = 1
    render_workers: int = 0

    @property
    def ring_mask(self):
        mask = int(bool(self.show_multi))
        if self.is_maimai:
            return mask | (4 if self.show_break else 0) | (8 if self.show_ex else 0) | (16 if self.show_sweep else 0)
        return mask | (2 if self.show_flick and self.is_phi else 0)

    @property
    def game(self):
        return self.source if self.source != 'auto' else source_at(self.chart_dir, self.chart)

    @property
    def is_phi(self):
        return self.game == 'phi'

    @property
    def is_maimai(self):
        return self.game == 'maimai'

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
        return chart_paths(self.chart_dir, self.chart, self.game)[0]

    @property
    def processed_path(self):
        return chart_paths(self.chart_dir, self.chart, self.game)[1]

    @property
    def phi_path(self):
        return self.chart_dir / f'{self.chart}p.phi'

    @property
    def note_audio_path(self):
        return self.chart_dir / f'note_{self.chart}.ogg'

    @property
    def video_path(self):
        return self.chart_dir / f'output_{self.chart}.mp4'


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
    for key in ('folder', 'chart'):
        if not values.get(key):
            raise ValueError(f'{path}: 缺少配置 {key}')
    converters = dict(chart=int, version=int, speed=Fraction, show_multi=int, show_flick=int, render_workers=int,
                      show_break=int, show_ex=int, show_sweep=int,
                      volume=float, longchart=int, width=int, source=str,
                      first_note_beat=Fraction)
    converted = {'folder': values['folder']}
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
    if config.render_workers < 0:
        raise ValueError('render_workers 必须为非负整数')
    max_workers = os.cpu_count() or 1
    if config.render_workers > max_workers:
        config = replace(config, render_workers=max_workers)
    if config.source not in ('auto', *SOURCES):
        raise ValueError('未知谱面类型')
    # A saved default can point at a song that has since been archived.
    # Validate actual Simai slots at selection time, not at workbench startup.
    mai = config.is_maimai
    if config.chart not in (range(1, 8) if mai else (2, 3, 4)):
        raise ValueError(f'{path}: 谱面难度编号无效')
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
        clock = TimeMap(document.raw_events)
        value = clock.milliseconds(clock.quarter(0)+Fraction(raw[1:]))
    else:
        value = Fraction(raw)
    return int(value) if value.denominator==1 else float(value)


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
    import portalocker
    options = {'timeout': 10, 'check_interval': 0.05} if os.name == 'nt' else {'flags': portalocker.LOCK_EX}
    try:
        with portalocker.Lock(directory / '.config.lock', mode='a+b', **options):
            yield
    except portalocker.LockException as exc:
        raise OSError('无法锁定配置文件，请稍后重试') from exc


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
