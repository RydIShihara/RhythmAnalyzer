from functools import lru_cache
import json
from pathlib import Path
from urllib.parse import urlencode
from rhythm_parser.files import resource_directory

TRACKS = {
    'auto': '跟随 Side', 'TrackWhite': '光侧 · 标准', 'TrackDark': '暗侧 · 标准',
    'TrackLightColorless': '消色侧', 'TrackBlack': '黑色轨道', 'TrackDarkNijuusei': '二重生',
    'TrackRei': 'Rei', 'TrackTempestissimo': 'Tempestissimo',
}


TRACK_FILES = {
    'TrackWhite': 'track', 'TrackDark': 'track_dark',
    'TrackLightColorless': 'track_colorless', 'TrackBlack': 'track_black',
    'TrackDarkNijuusei': 'track_dark_nijuusei', 'TrackRei': 'track_rei',
    'TrackTempestissimo': 'track_tempestissimo',
}


TRACK_VERTICAL_COMPRESSION = .6


def asset_path(root, name):
    """Only texture files in the copied pack are public, never arbitrary files."""
    from pathlib import PurePosixPath
    relative = PurePosixPath(str(name).replace('\\', '/'))
    if (relative.is_absolute() or '..' in relative.parts or relative.suffix.lower() != '.png'
            or len(relative.parts) != 2 or relative.parts[0] not in ('notes', 'track')):
        raise ValueError('无效的材质路径')
    base = (resource_directory(root) / 'skin').resolve()
    path = (base / str(relative)).resolve()
    if not path.is_relative_to(base) or not path.is_file():
        raise ValueError('材质文件不存在，请检查 assets/skin/notes 和 assets/skin/track')
    return path


def catalogue(root):
    result = [{'id': 'arcaea:auto', 'name': '材质包 · 跟随 Side'}]
    for name, label in TRACKS.items():
        if name != 'auto' and (resource_directory(root) / 'skin' / 'track' / f'{TRACK_FILES[name]}.png').is_file():
            result.append({'id': f'arcaea:{name}', 'name': f'材质包 · {label}'})
    return result


def specification(root, side, skin):
    config_path = resource_directory(root) / 'skin' / 'Arcade-editor-skin.json'
    config = json.loads(config_path.read_text(encoding='utf-8-sig'))
    note_side = 'conflict' if side == 'dark' else 'light'
    note = config['note'][note_side]
    theme = config['theme'][{'dark': 'conflict', 'light': 'light', 'colorless': 'colorless'}[side]]
    track = theme['track']
    if skin.startswith('arcaea:'):
        selected = skin.split(':', 1)[1]
        if selected not in TRACKS:
            raise ValueError('未知的材质包轨道')
        if selected != 'auto':
            track = selected
    assets = {
        'track': f'track/{TRACK_FILES[track]}.png', 'divider': 'track/track_lane_divider.png',
        'line': f"track/{theme['track-critical-line']}.png",
        'tap': f"notes/{note['tapnote']}.png", 'hold': f"notes/{note['holdnote']}.png",
        'arctap': f"notes/{note['arctap']}.png", 'arc': 'notes/arc_body.png',
        'hold_highlight': f"notes/{note['holdnote-highlight']}.png", 'arc_highlight': 'notes/arc_body_hi.png',
    }
    for name in assets.values():
        asset_path(root, name)
    layout = json.loads((resource_directory(root) / 'skin' / 'topview-layout.json').read_text(encoding='utf-8'))
    track_image = load_texture(root, assets['track'])
    border = layout['track_border_pixels']
    usable = track_image.width - border['left'] - border['right']
    if usable <= 0:
        raise ValueError('轨道贴图边框配置无效')
    colors = [(note[f'arc-{name}-low'], note[f'arc-{name}-high']) for name in ('blue', 'red', 'green', 'gray')]
    return dict(assets=assets, urls={key: '/skin-texture?' + urlencode({'name': name}) for key, name in assets.items()},
                arc_colors=colors, trace_color=note['arc-void'],
                arc_opacity={'arc': .9, 'trace': .45},
                source='assets/skin/Arcade-editor-skin.json',
                layout={**layout, 'track_source_width': track_image.width, 'track_usable_width': usable})


@lru_cache(maxsize=64)
def _load_image(path, mtime, size):
    from PIL import Image
    with Image.open(path) as image:
        texture = image.convert('RGBA')
    if Path(path).stem.startswith('note_hold'):
        # Arcade/HoldNote samples RGB only and applies its own 220/255 alpha.
        # HoldNote.prefab flips the sprite horizontally.
        texture = texture.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        texture.putalpha(220)
    return texture


@lru_cache(maxsize=64)
def _texture_png(path, mtime, size):
    from io import BytesIO
    output = BytesIO()
    _load_image(path, mtime, size).save(output, format='PNG')
    return output.getvalue()


def texture_png(root, name):
    path = asset_path(root, name)
    stat = path.stat()
    return _texture_png(str(path), stat.st_mtime_ns, stat.st_size)


def load_texture(root, name):
    path = asset_path(root, name)
    stat = path.stat()
    return _load_image(str(path), stat.st_mtime_ns, stat.st_size)


def average_track_color(path, left=0, right=0):
    path = Path(path).resolve()
    stat = path.stat()
    return _average_track_color(str(path), stat.st_mtime_ns, stat.st_size, left, right)


@lru_cache(maxsize=64)
def _average_track_color(path, mtime, size, left, right):
    from PIL import ImageStat
    image = _load_image(path, mtime, size)
    # The track body renders opaque; average the same RGB pixels, excluding rails.
    body = image.crop((left, 0, image.width - right, image.height)).convert('RGB')
    channels = ImageStat.Stat(body).mean
    return '#' + ''.join(f'{int(value + .5):02x}' for value in channels)
