from functools import lru_cache
import json
import math
from pathlib import Path
from urllib.parse import urlencode
from collections import OrderedDict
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


ARC_HALF = .9 / 17


TRACE_HALF = .15 / 17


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


def arc_bounds(event):
    if 'render_bounds' in event:
        return event['render_bounds']
    half = TRACE_HALF if event['kind'] == 'trace' else ARC_HALF
    return min(event['x'], event['x2']) - half, max(event['x'], event['x2']) + half


def _easing(t, kind):
    import numpy as np
    if kind == 'i':
        return np.sin(t * math.pi / 2)
    if kind == 'o':
        return 1 - np.cos(t * math.pi / 2)
    if kind == 'b':
        return 3 * t * t - 2 * t * t * t
    return t


def bake_arc(root, event, material, highlight=False):
    """Rasterize both mirrored prism faces using the pack's ArcBody UVs.

    Height affects the material's low/high color, even in an orthographic view.
    The resulting sprite is reused by Canvas and the exported video renderer.
    """
    import numpy as np
    from PIL import Image
    from PIL import ImageColor
    half = TRACE_HALF if event['kind'] == 'trace' else ARC_HALF
    left, right = arc_bounds(event)
    width = max(2, min(2048, math.ceil((right - left) * 768)))
    height = max(2, min(4096, math.ceil((event['end'] - event['time']) * .6)))
    texture = np.asarray(load_texture(root, material['assets']['arc_highlight' if highlight else 'arc']))
    t = 1 - (np.arange(height, dtype=np.float32) + .5) / height
    shape = event['curve']
    x_ease = 'i' if shape.startswith('si') else 'o' if shape.startswith('so') else shape
    y_ease = 'i' if shape.endswith('si') and len(shape) > 2 else 'o' if shape.endswith('so') and len(shape) > 2 else 'b' if shape == 'b' else 's'
    center = event['x'] + (event['x2'] - event['x']) * _easing(t, x_ease)
    arc_height = event.get('y', 0) + (event.get('y2', 0) - event.get('y', 0)) * _easing(t, y_ease)
    progress = t
    if event.get('mesh_points') and event['end'] > event['time'] and len(event['mesh_points']) > 1:
        points = np.asarray(event['mesh_points'], dtype=np.float64)
        times = event['time'] + t * (event['end'] - event['time'])
        center = np.interp(times, points[:, 0], points[:, 1])
        arc_height = np.interp(times, points[:, 0], points[:, 2])
        slots = np.clip(np.searchsorted(points[:, 0], times, side='right') - 1, 0, len(points) - 2)
        progress = (times - points[slots, 0]) / (points[slots + 1, 0] - points[slots, 0])
    x = left + (np.arange(width, dtype=np.float32) + .5) / width * (right - left)
    u = np.abs(x[None, :] - center[:, None]) / half
    tex_x = (np.clip(u, 0, 1) * (texture.shape[1] - 1)).astype(np.int32)
    tex_y = np.floor((1 - np.clip(progress, 0, 1)) * (texture.shape[0] - 1)).astype(np.int32)
    rgba = texture[tex_y[:, None], tex_x].copy()
    if event['kind'] == 'trace':
        low = high = np.array(ImageColor.getrgb(material['trace_color']), dtype=np.float32)
    else:
        low_color, high_color = material['arc_colors'][event['color'] if 0 <= event['color'] <= 2 else 3]
        low, high = np.array(ImageColor.getrgb(low_color)), np.array(ImageColor.getrgb(high_color))
    color = low + (high - low) * np.clip(np.abs(arc_height), 0, 1)[:, None]
    rgba[:, :, :3] = np.rint(rgba[:, :, :3] * color[:, None, :] / 255).astype(np.uint8)
    # Arcade's material alpha multiplies the PNG alpha once. Keep straight RGB:
    # Pillow/Canvas already premultiply when compositing onto the destination.
    opacity = material['arc_opacity'][event['kind']]
    alpha = np.floor(rgba[:, :, 3].astype(np.float32) * opacity + .5).astype(np.uint8)
    rgba[:, :, 3] = np.where(u <= 1, alpha, 0)
    return Image.fromarray(rgba, 'RGBA')


def bake_arc_connector(root, event, material, highlight=False):
    """A zero-ms solid Arc is a complete colored line, not a squeezed ribbon."""
    import numpy as np
    from PIL import Image
    from PIL import ImageColor
    low_color, high_color = material['arc_colors'][event['color'] if 0 <= event['color'] <= 2 else 3]
    low, high = np.array(ImageColor.getrgb(low_color)), np.array(ImageColor.getrgb(high_color))
    width, height = 256, 32
    texture = np.asarray(load_texture(root, material['assets']['arc_highlight' if highlight else 'arc']))
    fraction = (np.arange(width, dtype=np.float32) + .5) / width
    if event['x2'] < event['x']:
        fraction = 1 - fraction
    heights = np.clip(np.abs(event['y'] + (event['y2'] - event['y']) * fraction), 0, 1)
    u = np.abs(2 * (np.arange(height, dtype=np.float32) + .5) / height - 1)
    tx = np.floor(u * (texture.shape[1] - 1)).astype(np.int32)
    ty = np.floor((1 - fraction) * (texture.shape[0] - 1)).astype(np.int32)
    rgba = texture[ty[None, :], tx[:, None]].copy()
    tint = low + (high - low) * heights[:, None]
    rgba[:, :, :3] = np.floor(rgba[:, :, :3] * tint[None, :, :] / 255 + .5).astype(np.uint8)
    rgba[:, :, 3] = np.floor(rgba[:, :, 3] * material['arc_opacity']['arc'] + .5).astype(np.uint8)
    return Image.fromarray(rgba, 'RGBA')


def bake_arc_head(root, event, material, highlight=False):
    """Arcade-plus BuildHead mesh projected from above (two textured faces)."""
    import numpy as np
    from PIL import Image
    from PIL import ImageColor
    width, height = 82, 41
    texture = np.asarray(load_texture(root, material['assets']['arc_highlight' if highlight else 'arc']))
    # Mesh vertices: center/base UV(0,0), right/base(1,0), tip(1,1),
    # left/base(1,1). The point extends +0.9 world units toward the judge line.
    q = ((np.arange(width) + .5) / width * 2 - 1)[None, :]
    f = ((np.arange(height) + .5) / height)[:, None]
    u = np.clip(f + np.abs(q), 0, 1)
    v = np.where(q >= 0, f, u)
    tx = np.floor(u * (texture.shape[1] - 1)).astype(int)
    ty = np.floor((1 - v) * (texture.shape[0] - 1)).astype(int)
    rgba = texture[ty, tx].copy()
    low_color, high_color = material['arc_colors'][event['color'] if 0 <= event['color'] <= 2 else 3]
    low, high = np.array(ImageColor.getrgb(low_color)), np.array(ImageColor.getrgb(high_color))
    tint = low + (high - low) * min(1, abs(event['y']))
    rgba[:, :, :3] = np.rint(rgba[:, :, :3] * tint / 255).astype(np.uint8)
    alpha = np.floor(rgba[:, :, 3].astype(np.float32) * material['arc_opacity']['arc'] + .5).astype(np.uint8)
    rgba[:, :, 3] = np.where(f + np.abs(q) <= 1, alpha, 0)
    return Image.fromarray(rgba, 'RGBA')


class TextureSampler:
    """Bounded premultiplied copies of reusable object textures."""
    def __init__(self, budget=64*1024*1024):
        self.budget = budget
        self.images = OrderedDict()
        self.bytes = 0

    def sample(self, texture, source, size, cache):
        from PIL import Image
        key = id(texture)
        if cache and key in self.images:
            _, prepared = self.images[key]
            self.images.move_to_end(key)
        else:
            prepared = texture.convert('RGBa')
            cost = texture.width*texture.height*8
            if cache and cost <= self.budget:
                while self.images and self.bytes+cost > self.budget:
                    _, (old, _) = self.images.popitem(last=False)
                    self.bytes -= old.width*old.height*8
                self.images[key] = (texture, prepared)
                self.bytes += cost
        x0, y0 = math.floor(source[0])-2, math.floor(source[1])-2
        x1, y1 = math.ceil(source[2])+2, math.ceil(source[3])+2
        cropped = prepared.crop((x0,y0,x1,y1))
        return cropped.resize(size, Image.Resampling.BICUBIC,
                              box=(source[0]-x0,source[1]-y0,source[2]-x0,source[3]-y0)).convert('RGBA')


def blit(canvas, texture, box, clip, projection=None, placement=None, sampler=None, cache=False):
    """Scale only the visible sprite region, clipping before any allocation."""
    from PIL import Image
    if placement is not None:
        scale, offset = placement
        box = (box[0]*scale+offset, box[1], box[2]*scale+offset, box[3])
        clip = (clip[0]*scale+offset, clip[1], clip[2]*scale+offset, clip[3])
        if projection is not None:
            projection = (projection[0]*scale, projection[1], projection[2])
    x0, y0, x1, y1 = box
    if x1 <= x0 or y1 <= y0:
        return
    if projection is not None:
        shear, depth, pivot = projection
        if abs(depth) < 1e-8:
            return
        # Clip consumed material before projection, preserving original sprite UVs.
        visible_bottom = min(y1, pivot)
        if visible_bottom <= y0:
            return
        corners = [(x + shear * (y - pivot), pivot + depth * (y - pivot))
                   for x in (x0, x1) for y in (y0, visible_bottom)]
        left = max(0, clip[0], math.floor(min(x for x, _ in corners)))
        top = max(0, clip[1], math.floor(min(y for _, y in corners)))
        right = min(canvas.width, clip[2], math.ceil(max(x for x, _ in corners)))
        bottom = min(canvas.height, clip[3], math.ceil(max(y for _, y in corners)))
        left, top, right, bottom = map(int, (left, top, right, bottom))
        if right <= left or bottom <= top:
            return
        sx, sy = texture.width / (x1 - x0), texture.height / (y1 - y0)
        a, b = sx, -shear / depth * sx
        c = (shear * pivot / depth - x0) * sx + a * left + b * top
        d, e = 0, sy / depth
        f = (pivot - pivot / depth - y0) * sy + e * top
        transformed = texture.transform((right - left, bottom - top), Image.Transform.AFFINE,
                                        (a, b, c, d, e, f), Image.Resampling.BICUBIC)
        canvas.alpha_composite(transformed, (left, top))
        return
    left, top = max(0, clip[0], math.floor(x0)), max(0, clip[1], math.floor(y0))
    right, bottom = min(canvas.width, clip[2], math.ceil(x1)), min(canvas.height, clip[3], math.ceil(y1))
    left, top, right, bottom = map(int, (left, top, right, bottom))
    if right <= left or bottom <= top:
        return
    if (x0 == math.floor(x0) and y0 == math.floor(y0)
            and x1 - x0 == texture.width and y1 - y0 == texture.height):
        canvas.alpha_composite(texture, (left, top),
                               (int(left-x0), int(top-y0), int(right-x0), int(bottom-y0)))
        return
    source = ((left - x0) / (x1 - x0) * texture.width, (top - y0) / (y1 - y0) * texture.height,
              (right - x0) / (x1 - x0) * texture.width, (bottom - y0) / (y1 - y0) * texture.height)
    cropped = (sampler.sample(texture, source, (right-left,bottom-top), cache) if sampler else
               texture.transform((right-left,bottom-top), Image.Transform.EXTENT, source, Image.Resampling.BICUBIC))
    canvas.alpha_composite(cropped, (left, top))
