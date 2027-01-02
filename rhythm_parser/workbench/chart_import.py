from collections import defaultdict
from functools import lru_cache
from pathlib import Path, PurePosixPath
import re
from shutil import copyfileobj
from tempfile import TemporaryDirectory
from threading import Lock
from time import monotonic
import unicodedata
from urllib.parse import quote
from urllib.request import urlopen
from zipfile import BadZipFile, ZipFile

from rhythm_parser.config import write


MAX_ARCHIVE = 2 * 1024**3
MAX_AUDIO = 120 * 1024**2
MAX_CHART = 40 * 1024**2
PHI_SLOTS = {'IN': 2, 'AT': 3}
_publish_lock = Lock()
_arc_slots = {'pst': 0, 'prs': 1, 'ftr': 2, 'byd': 3, 'ins': 3, 'etr': 4}
_arc_difficulty = re.compile(r'(?:^|[_. -])([0-4]|pst|prs|ftr|byd|ins|etr)$', re.IGNORECASE)


def publish(staging, charts, title):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', title).strip(' .')[:100].rstrip(' .') or 'imported'
    if Path(name).is_reserved():
        name = '_' + name
    with _publish_lock:
        destination = charts / name
        serial = 2
        while destination.exists() or destination.is_symlink():
            destination = charts / f'{name}-{serial}'
            serial += 1
        staging.rename(destination)
    return destination.name


def audio_suffix(header):
    if header.startswith(b'OggS'):
        return '.ogg'
    if header.startswith(b'RIFF') and header[8:12] == b'WAVE':
        return '.wav'
    if header.startswith(b'ID3') or len(header) >= 2 and header[0] == 255 and header[1] & 224 == 224:
        return '.mp3'
    raise ValueError('无法识别音频格式')


def archive_directories(archive):
    directories = defaultdict(dict)
    for item in archive.infolist():
        path = PurePosixPath(item.filename.replace('\\', '/'))
        if item.is_dir() or path.is_absolute() or '..' in path.parts or not path.name:
            continue
        if any(part.startswith('.') or part == '__MACOSX' for part in path.parts):
            continue
        files = directories[path.parent]
        if path.name.casefold() in files:
            raise ValueError(f'压缩包含有重复文件名：{path}')
        files[path.name.casefold()] = (path, item)

    return directories


def arc_inventory(archive):
    for parent, files in archive_directories(archive).items():
        audio_files = [entry for entry in files.values() if entry[0].suffix.lower() in ('.ogg', '.mp3', '.wav')]
        groups = defaultdict(dict)
        folder_charts = {}
        for path, item in files.values():
            if path.suffix.lower() == '.aff':
                match = _arc_difficulty.search(path.stem)
                if match:
                    difficulty = match[1].lower()
                    slot = int(difficulty) if difficulty.isdigit() else _arc_slots[difficulty]
                    if slot in folder_charts:
                        raise ValueError(f'{parent} 中有多个难度编号为 {slot} 的 AFF')
                    folder_charts[slot] = item
            else:
                match = re.fullmatch(r'(.+)_([0-4])', path.name)
                if match and match[1].casefold() in files:
                    groups[match[1].casefold()][int(match[2])] = item
        if folder_charts and audio_files:
            named = [entry for entry in audio_files if entry[0].stem.casefold() == 'base']
            if not named:
                named = [entry for entry in audio_files if entry[0].stem.casefold() == parent.name.casefold()]
            audio = (named or audio_files)
            if len(audio) != 1:
                raise ValueError(f'{parent} 中有多首音频，无法确认谱面的配对')
            path, item = audio[0]
            yield parent.name or path.stem, item, folder_charts
        for key, charts in groups.items():
            path, item = files[key]
            yield path.name, item, charts


def copy_audio(archive, audio, stage):
    with archive.open(audio) as source:
        header = source.read(12)
        with (stage / ('base' + audio_suffix(header))).open('wb') as output:
            output.write(header)
            copyfileobj(source, output)


def import_maimai(root, stream):
    from rhythm_parser.games.maimai.simai import fields, kind, slots
    from rhythm_parser.config import clean_song_title
    from rhythm_parser.render.cover import decoded_cover_image

    ready = []
    total = 0
    with ZipFile(stream) as archive, TemporaryDirectory(prefix='.chart-import-', dir=root) as tmp:
        for folder, files in archive_directories(archive).items():
            if 'maidata.txt' not in files:
                continue
            raw = files['maidata.txt'][1]
            tracks = [files[name][1] for name in ('track.mp3', 'track.ogg', 'track.wav') if name in files]
            if not tracks:
                raise ValueError(f'{folder} 缺少 track.mp3、track.ogg 或 track.wav')
            audio = tracks[0]
            art = next((files[n][1] for n in ('bg.png', 'bg.jpg', 'bg.jpeg', 'cover.png', 'cover.jpg')
                        if n in files), None)
            total += audio.file_size + raw.file_size + (art.file_size if art else 0)
            if (total > MAX_ARCHIVE or audio.file_size > MAX_AUDIO or raw.file_size > MAX_CHART
                    or (art and art.file_size > 16 * 1024**2)):
                raise ValueError(f'{folder} 曲包或单个文件过大')
            content = archive.read(raw)
            try:
                data = fields(content.decode('utf-8-sig'))
            except UnicodeDecodeError as error:
                raise ValueError(f'{folder} 的 maidata.txt 需要使用 UTF-8') from error
            levels = slots(data)
            if not levels:
                raise ValueError(f'{folder} 的 maidata.txt 缺少有效 &inote_N 谱面')
            title = clean_song_title(data.get('title') or folder.name or 'maimai')
            mode = kind(data, folder.name)
            stage = Path(tmp) / str(len(ready))
            stage.mkdir()
            (stage / 'maidata.txt').write_bytes(content)
            copy_audio(archive, audio, stage)
            if art:
                raw_image = archive.read(art)
                image = decoded_cover_image(raw_image)
                if raw_image.startswith(b'\xff\xd8\xff'):
                    (stage / 'base.jpg').write_bytes(raw_image)
                else:
                    image.save(stage / 'base.png')
            write(stage, dict(song_title=title))
            suffix = f' [{mode}]'
            name = title if title.lower().endswith(suffix.lower()) else title + suffix
            ready.append((stage, name, levels))
        if not ready:
            raise ValueError('曲包中没有找到 maidata.txt，请选择 ZIP 格式的舞萌曲包')
        charts = root / 'charts'
        charts.mkdir(exist_ok=True)
        return [dict(folder=publish(stage, charts, name), charts=levels) for stage, name, levels in ready]


def import_arc(root, stream):
    charts = root / 'charts'
    try:
        archive = ZipFile(stream)
    except BadZipFile as error:
        raise ValueError('请选择 ZIP 格式的 Arcaea 压缩包') from error
    with archive, TemporaryDirectory(prefix='.chart-import-', dir=root) as temporary:
        songs = [song for song in arc_inventory(archive) if any(slot >= 2 for slot in song[2])]
        if not songs:
            raise ValueError('压缩包中没有找到成对的音频与带难度编号的谱面')
        if sum(audio.file_size + sum(item.file_size for item in tracks.values())
               for _, audio, tracks in songs) > MAX_ARCHIVE:
            raise ValueError('解压后的谱面与音频超过 2 GiB')
        ready = []
        for name, audio, tracks in songs:
            if audio.file_size > MAX_AUDIO or any(item.file_size > MAX_CHART for item in tracks.values()):
                raise ValueError(f'{name} 的单个文件过大')
            stage = Path(temporary) / str(len(ready))
            stage.mkdir()
            copy_audio(archive, audio, stage)
            for slot, item in tracks.items():
                data = archive.read(item)
                if not re.search(r'^\s*timing\s*\(', data.decode('utf-8-sig', errors='replace'), re.MULTILINE):
                    raise ValueError(f'{item.filename} 缺少 AFF timing')
                (stage / f'{slot}.aff').write_bytes(data)
            ready.append((stage, name, sorted(tracks)))
        charts.mkdir(exist_ok=True)
        return [dict(folder=publish(stage, charts, name), charts=slots) for stage, name, slots in ready]


# The downloader reads these branches from the Phigros_Resource repository.
def resource(branch, path, limit):
    repo = '7aGiven/Phigros_Resource'
    path = quote(path, safe='/')
    urls = (f'https://raw.githubusercontent.com/{repo}/refs/heads/{branch}/{path}',
            f'https://cdn.jsdelivr.net/gh/{repo}@{branch}/{path}')
    for url in urls:
        try:
            with urlopen(url, timeout=15) as response:
                data = response.read(limit + 1)
            if len(data) > limit:
                raise ValueError('Phigros 资源超过导入大小上限')
            return data
        except OSError as error:
            last_error = error
    raise ValueError(f'无法下载 Phigros 资源 {path}：{last_error}') from last_error


def tsv(data):
    return (line.split('\t') for line in data.decode('utf-8-sig').splitlines() if line.strip())


@lru_cache(maxsize=1)
def phi_catalog(period):
    difficulties = {row[0]: dict(zip(('EZ', 'HD', 'IN', 'AT'), row[1:]))
                    for row in tsv(resource('info', 'difficulty.tsv', 2 * 1024**2))}
    songs = {}
    for row in tsv(resource('info', 'info.tsv', 2 * 1024**2)):
        if len(row) < 2 or not row[0] or row[0] in ('.', '..') or '/' in row[0] or '\\' in row[0]:
            continue
        song_id, title = row[:2]
        levels = {key: difficulties.get(song_id, {}).get(key, '') for key in PHI_SLOTS}
        levels = {key: value for key, value in levels.items() if value.strip()}
        if levels:
            songs[song_id] = dict(id=song_id, title=title, artist=row[2] if len(row) > 2 else '', levels=levels)
    return songs


def search_phi(query):
    def normalize(value):
        return ''.join(ch for ch in unicodedata.normalize('NFKC', value).casefold() if ch.isalnum())

    query = normalize(query)
    if not query:
        return []
    hits = []
    for song in phi_catalog(int(monotonic() // 600)).values():
        title, artist, song_id = (normalize(song[key]) for key in ('title', 'artist', 'id'))
        if query in title or query in artist or query in song_id:
            rank = 0 if title == query else 1 if title.startswith(query) else 2
            hits.append((rank, title, song['id'], song))
    return [item[-1] for item in sorted(hits)[:50]]


def import_phi(root, song_id, difficulties):
    from rhythm_parser.games.phigros.phi import import_json

    song = phi_catalog(int(monotonic() // 600)).get(song_id)
    if not song or not isinstance(difficulties, list) or not difficulties or any(
        not isinstance(difficulty, str) or difficulty not in song['levels'] for difficulty in difficulties
    ):
        raise ValueError('请选择搜索结果中可用的 Phigros 难度')
    slots = sorted({PHI_SLOTS[diff] for diff in difficulties})
    with TemporaryDirectory(prefix='.chart-import-', dir=root) as temporary:
        stage = Path(temporary) / 'song'
        stage.mkdir()
        for difficulty in dict.fromkeys(difficulties):
            data = resource('chart', f'{song_id}.0/{difficulty}.json', MAX_CHART)
            path = stage / f'{PHI_SLOTS[difficulty]}.json'
            path.write_bytes(data)
            try:
                import_json(path)
            except (ValueError, KeyError, TypeError) as error:
                raise ValueError(f'{song["title"]} 的 {difficulty} 谱面无法读取') from error
        audio = resource('music', f'{song_id}.ogg', MAX_AUDIO)
        (stage / ('base' + audio_suffix(audio[:12]))).write_bytes(audio)
        write(stage, {'song_title': song['title']})
        charts = root / 'charts'
        charts.mkdir(exist_ok=True)
        return [dict(folder=publish(stage, charts, f'phi-{song["title"]}'), charts=slots)]
