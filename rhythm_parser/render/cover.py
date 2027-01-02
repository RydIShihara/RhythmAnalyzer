import base64
from io import BytesIO
from itertools import groupby
import json
import math
import os
from pathlib import Path
import re
from statistics import median
import subprocess
from urllib.parse import quote
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps
import rhythm_parser.config as song_config
from rhythm_parser.files import atomic_write, resource_directory
from rhythm_parser.render.media import FPS

FORMATS = {'4_3': (1440, 1080), '16_9': (1920, 1080)}


DIFFICULTIES = {'arcaea': {'ftr': 2, 'byd': 3, 'ins': 3, 'etr': 4},
                'phi': {'in': 2, 'at': 3},
                'maimai': {'easy': 1, 'basic': 2, 'advanced': 3, 'expert': 4,
                           'master': 5, 're:master': 6, 'utage': 7, 'left': 5, 'right': 6}}


IMAGE_SUFFIXES = {'.jpg', '.jpeg', '.png', '.webp'}
IMPORTED_JACKET = 'cover-jacket.png'
LOCAL_BACKGROUND = '@local'
IMPORTED_BACKGROUND = 'cover-background.png'


def background_directory(root):
    return resource_directory(root) / 'background'


def local_background(directory):
    return next((directory / name for name in (IMPORTED_BACKGROUND, 'background.png', 'background.jpg', 'background.jpeg')
                 if (directory / name).is_file()), None)


def backgrounds(root, chart_directory=None):
    directory = background_directory(root)
    directory.mkdir(parents=True, exist_ok=True)
    shared = [p.name for p in sorted(directory.iterdir(), key=lambda p: p.name.casefold())
              if p.is_file() and p.suffix.lower() in IMAGE_SUFFIXES]
    return [LOCAL_BACKGROUND, *shared] if chart_directory and local_background(chart_directory) else shared


def background_path(root, name, chart_directory=None):
    if name == LOCAL_BACKGROUND:
        path = local_background(chart_directory) if chart_directory else None
        if path is None or path.resolve().parent != chart_directory.resolve():
            raise ValueError('当前谱面文件夹没有可用的背景')
        return path
    directory = background_directory(root).resolve()
    path = (directory / str(name)).resolve()
    if path.parent != directory or path.suffix.lower() not in IMAGE_SUFFIXES or not path.is_file():
        raise ValueError('请选择 assets/background 中的有效背景图片')
    return path


def jacket_path(directory):
    for name in (IMPORTED_JACKET, 'base.jpg', 'base.png', 'base.jpeg'):
        path = directory / name
        if path.is_file():
            return path
    raise ValueError('请将曲绘命名为 base.jpg 或 base.png，放在当前谱面文件夹中')


def output_files():
    return [f'cover_{ratio}.png' for ratio in FORMATS]


def artifact_url(directory, chart, name):
    return f'/artifact?folder={quote(directory.name)}&chart={chart}&name={quote(name)}'


def metadata(root, directory, chart, source):
    from rhythm_parser.render.media import probe
    axes = song_config.read(directory)
    available = backgrounds(root, directory) if source == 'arcaea' else []
    selected_background = axes.get('cover_background')
    if available and (available[0] == LOCAL_BACKGROUND or selected_background not in available):
        selected_background = available[0]
    choices = DIFFICULTIES[source]
    slots = (2, 3, 4)
    defaults = {}
    if source == 'maimai':
        from rhythm_parser.games.maimai.simai import fields, kind, summary
        data = fields((directory/'maidata.txt').read_text(encoding='utf-8-sig'))
        slots = tuple(summary(directory))
        if kind(data, directory.name) == '宴':
            choices = {'left': 5, 'right': 6} if 5 in slots and 6 in slots else {'utage': chart}
        else:
            choices = {k: n for k, n in choices.items() if n in slots and k not in ('left', 'right')}
        selected = [k for k, n in choices.items() if chart == n]
        defaults = {k: level for k, n in choices.items()
                    if re.fullmatch(r'\d{1,2}(?:\.\d)?\+?', level := data.get(f'lv_{n}', ''))}
    else:
        completed = [n for n in (2, 3, 4) if (directory/f'final_{n}.mp4').is_file()]
        selected = ['in' if source == 'phi' else 'ftr'] if 2 in completed else []
        advanced = [n for n in completed if n > 2]
        if advanced:
            selected.append('at' if source == 'phi' else ('etr' if max(advanced) == 4 else axes.get('difficulty_3', 'byd')))
    levels = json.loads(axes.get('cover_levels', '{}'))
    if 'cover_levels' in axes:
        selected = [key for key in levels if key in choices]
    video_chart = int(axes.get('cover_video_chart', chart))
    videos = [dict(chart=n, **probe(directory/f'output_{n}.mp4'),
                   url=artifact_url(directory, n, f'output_{n}.mp4'))
              for n in slots if (directory/f'output_{n}.mp4').is_file()]
    if videos and video_chart not in [v['chart'] for v in videos]:
        video_chart = videos[-1]['chart']
    try:
        jacket = jacket_path(directory).name
    except ValueError:
        jacket = None
    return dict(source=source, difficulty_choices=choices, level_defaults=defaults, backgrounds=available, jacket=jacket,
                jacket_url=artifact_url(directory, chart, jacket) if jacket else None,
                ready=bool(videos), videos=videos,
                options=dict(title=song_config.song_title(directory, axes),
                             side=song_config.side(directory, 'dark' if source == 'arcaea' else 'light'),
                             background=(selected_background or '') if available else '',
                             difficulties=[dict(id=key, level=levels.get(key, defaults.get(key, ''))) for key in selected],
                             video_chart=video_chart,
                             strip_seconds=int(axes.get('cover_strip_seconds', 6)),
                             strip_frame=int(axes.get('cover_strip_frame', 0))),
                files=[dict(name=name, url=artifact_url(directory, chart, name))
                       for name in output_files() if (directory/name).is_file()])


def options(payload):
    source = payload.get('source', 'arcaea')
    if source not in DIFFICULTIES:
        raise ValueError('未知谱面类型')
    title = ' '.join(str(payload.get('title', '')).splitlines()).strip()
    if not title or len(title) > 180:
        raise ValueError('请输入曲名（最多 180 字）')
    side = payload.get('side', 'dark')
    if side not in ('light', 'dark', 'colorless'):
        raise ValueError('请选择光侧、暗侧或消色侧')
    seconds, frame = float(payload.get('strip_seconds', 6)), float(payload.get('strip_frame', 0))
    if not all(math.isfinite(v) and v >= 0 and v == int(v) for v in (seconds, frame)):
        raise ValueError('截取位置请填写非负整数秒和该秒内的帧号')
    video_chart = int(payload.get('video_chart', payload.get('chart', 3)))
    if video_chart not in (range(1, 8) if source == 'maimai' else (2, 3, 4)):
        raise ValueError('截取视频的难度编号无效')
    selected = payload.get('difficulties', [])
    if not isinstance(selected, list) or len(selected) > 2:
        raise ValueError('难度选择无效')
    difficulties, seen = [], set()
    for item in selected:
        key, level = str(item['id']), str(item.get('level', '')).strip()
        if key not in DIFFICULTIES[source] or key in seen:
            raise ValueError('请从当前游戏的难度中选择，不能重复')
        if level and not re.fullmatch(r'\d{1,2}(?:\.\d)?\+?', level):
            raise ValueError('难度等级请填写数字，可带小数或 +，如 10+')
        difficulties.append(dict(id=key, level=level))
        seen.add(key)
    if len(seen & {'byd', 'ins', 'etr'}) > 1:
        raise ValueError('BYD、INS、ETR 三者互斥，FTR 可与其中一项组合')
    return dict(source=source, title=title, side=side, background=str(payload.get('background', '')) if source == 'arcaea' else '',
                difficulties=difficulties, video_chart=video_chart,
                strip_seconds=int(seconds), strip_frame=int(frame))


def save_settings(directory, settings):
    values = dict(song_title=settings['title'],
                  cover_background=settings['background'] if settings['source'] == 'arcaea' else None,
                  cover_levels=json.dumps({item['id']: item['level'] for item in settings['difficulties']}),
                  cover_video_chart=settings['video_chart'],
                  cover_strip_seconds=settings['strip_seconds'], cover_strip_frame=settings['strip_frame'])
    if settings['source'] == 'arcaea':
        values['side'] = settings['side']
    for item in settings['difficulties']:
        if item['id'] in ('byd', 'ins'):
            values['difficulty_3'] = item['id']
    song_config.write(directory, values)


def decoded_cover_image(raw):
    try:
        with Image.open(BytesIO(raw)) as source:
            if source.width * source.height > 40_000_000:
                raise ValueError('图片尺寸过大')
            return ImageOps.exif_transpose(source).convert('RGB')
    except (OSError, Image.DecompressionBombError, ValueError) as error:
        raise ValueError('无法读取图片，请使用不超过 4000 万像素的有效图片') from error


def image_bytes(image):
    buffer = BytesIO()
    image.save(buffer, format='PNG')
    return buffer.getvalue()


def import_jacket(directory, raw):
    atomic_write(directory / IMPORTED_JACKET, image_bytes(decoded_cover_image(raw)))
    return IMPORTED_JACKET


def import_local_background(root, directory, raw):
    atomic_write(directory / IMPORTED_BACKGROUND, image_bytes(decoded_cover_image(raw)))
    return {'name': LOCAL_BACKGROUND, 'backgrounds': backgrounds(root, directory)}


def import_background(root, name, encoded):
    return save_background(root, name, base64.b64decode(encoded, validate=True))


def save_background(root, name, raw):
    image = decoded_cover_image(raw)
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', Path(name).stem).strip(' .')[:100] or 'background'
    directory = background_directory(root)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f'{stem}.png'
    index = 2
    while path.exists():
        path = directory / f'{stem}_{index}.png'
        index += 1
    atomic_write(path, image_bytes(image))
    return dict(name=path.name, backgrounds=backgrounds(root))


def rhythm_frame(directory, chart, seconds):
    path = directory / f'output_{chart}.mp4'
    if not path.is_file():
        raise ValueError('请先在“渲染素材”中生成滚动节奏视频，用于封面底部节奏条')
    try:
        result = subprocess.run(['ffmpeg', '-v', 'error', '-ss', str(seconds), '-i', str(path),
                                 '-frames:v', '1', '-f', 'image2pipe', '-vcodec', 'png', 'pipe:1'],
                                capture_output=True, timeout=30,
                                creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ValueError('无法截取节奏条，请确认 FFmpeg 可用') from error
    if result.returncode or not result.stdout:
        raise ValueError('无法截取节奏条，请确认截取时间没有超过节奏视频时长')
    with Image.open(BytesIO(result.stdout)) as image:
        return image.convert('RGBA')


def font(root, name, size):
    face = ImageFont.truetype(str(resource_directory(root) / 'fonts' / name), max(1, round(size)))
    if name == 'Exo-VariableFont_wght.ttf':
        face.set_variation_by_axes([400])
    return face


def fit_text(root, text, name, size, width):
    face = font(root, name, size)
    while face.getlength(text) > width and size > 12:
        size -= 1
        face = font(root, name, size)
    return face


def fit_title(root, text, *, phi, size, width):
    primary_name = 'Exo-VariableFont_wght.ttf' if phi else 'Kazesawa-Regular.ttf'
    probe = font(root, primary_name, 48)

    def mask_of(char):
        mask = probe.getmask(char)
        return mask.size, bytes(mask)

    missing = mask_of(chr(0x10FFFF))
    chunks = [(fallback, ''.join(chars))
              for fallback, chars in groupby(text, key=lambda char: mask_of(char) == missing)]
    needs_fallback = any(fallback for fallback, _ in chunks)

    def runs_at(point_size):
        primary = font(root, primary_name, point_size)
        if phi:
            primary.set_variation_by_axes([500])
        fallback_face = None
        if needs_fallback:
            fallback_face = font(root, 'NotoSansSC.ttf', point_size)
            fallback_face.set_variation_by_axes([500 if phi else 400])
        return [(chunk, fallback_face if fallback else primary) for fallback, chunk in chunks]

    runs = runs_at(size)
    fitted_width = sum(face.getlength(chunk) for chunk, face in runs)
    while fitted_width > width and size > 12:
        size = max(12, min(size - 1, math.floor(size * width / fitted_width)))
        runs = runs_at(size)
        fitted_width = sum(face.getlength(chunk) for chunk, face in runs)
    return runs


def centered_text(image, text, face, center, color='white', stroke=0, stroke_fill='#20202c'):
    centered_runs(image, [(text, face)], center, color, stroke, stroke_fill)


def centered_runs(image, runs, center, color='white', stroke=0, stroke_fill='#20202c'):
    positioned = []
    x = 0
    for text, face in runs:
        left, top, right, bottom = face.getbbox(text, anchor='ls', stroke_width=stroke)
        positioned.append((x, text, face, (x+left, top, x+right, bottom)))
        x += face.getlength(text)
    bounds = [entry[3] for entry in positioned]
    left = math.floor(min(bound[0] for bound in bounds))
    top = min(bound[1] for bound in bounds)
    right = math.ceil(max(bound[2] for bound in bounds))
    bottom = max(bound[3] for bound in bounds)
    layer = Image.new('RGBA', (right-left+16, bottom-top+16))
    draw = ImageDraw.Draw(layer)
    for x, text, face, _ in positioned:
        draw.text((8+x-left, 8-top), text, font=face, anchor='ls', fill=color,
                  stroke_width=stroke, stroke_fill=stroke_fill)
    layer = layer.crop(layer.getbbox())
    x, y = round(center[0]-layer.width/2), round(center[1]-layer.height/2)
    shadow = Image.new('RGBA', layer.size, (0, 0, 0, 150))
    shadow.putalpha(layer.getchannel('A').point(lambda a: round(a*.6)))
    padding = 8
    expanded = Image.new('RGBA', (layer.width+2*padding, layer.height+2*padding))
    expanded.alpha_composite(shadow, (padding, padding))
    image.alpha_composite(expanded.filter(ImageFilter.GaussianBlur(2)), (x+3-padding, y+4-padding))
    image.alpha_composite(layer, (x, y))


def title_image(root, four):
    name = 'title_4_3.png' if four else 'title_16_9.png'
    with Image.open(resource_directory(root) / 'cover' / name) as image:
        return image.convert('RGBA')


def diamond_center(badge):
    """Locate the diamond's widest cross-section above the English label."""
    alpha = badge.getchannel('A').point(lambda a: 255 if a >= 64 else 0)
    rows = []
    for y in range(round(badge.height*.72)):
        bounds = alpha.crop((0, y, badge.width, y+1)).getbbox()
        if bounds:
            rows.append((bounds[2]-bounds[0], (bounds[0]+bounds[2]-1)/2, y))
    widest = max(row[0] for row in rows)
    middle = [row for row in rows if row[0] >= widest-1]
    return median(row[1] for row in middle), median(row[2] for row in middle)


def draw_cover(root, size, settings, background, jacket, strip):
    # Original PPT geometry, in EMU. The 4:3 page is the central crop of
    # its slide, not the full slide including the white margins.
    width, height = size
    four = width/height < 1.5
    mai = settings.get('source') == 'maimai'
    use_jacket = settings.get('source') in ('phi', 'maimai')
    crop_x = 1536735 if four else 0
    scale = height/6858000
    def point(x, y):
        return round((x-crop_x)*scale), round(y*scale)
    def box(x, y, w, h):
        return (*point(x, y), round(w*scale), round(h*scale))
    image = Image.new('RGBA', size, '#25163a' if settings['side'] == 'dark' else '#dddddd')
    backdrop = ImageOps.fit(jacket if use_jacket else background, size, method=Image.Resampling.LANCZOS)
    if use_jacket:
        backdrop = backdrop.filter(ImageFilter.GaussianBlur(height/36))
    image.alpha_composite(backdrop)
    rect = (2476503, 1116333, 3197543, 3197543) if four else (1635762, 775337, 3679191, 3679191)
    if use_jacket:
        rect = (2489363,1129192,3171823,3171823) if four else (1586231,915037,3679191,3679191)
    art_x, art_y, jacket_size, _ = box(*rect)
    art = ImageOps.fit(jacket, (jacket_size, jacket_size), method=Image.Resampling.LANCZOS)
    art = art.rotate(4, Image.Resampling.BICUBIC, expand=True)
    art_x -= (art.width-jacket_size)//2
    art_y -= (art.height-jacket_size)//2
    glow = Image.new('RGBA', art.size, '#82d5e8' if settings['side'] != 'dark' else '#8d47bc')
    glow.putalpha(art.getchannel('A').point(lambda a: round(a*.65)))
    margin = 36
    glow_layer = Image.new('RGBA', (art.width+margin*2, art.height+margin*2))
    glow_layer.alpha_composite(glow, (margin, margin))
    image.alpha_composite(glow_layer.filter(ImageFilter.GaussianBlur(16)), (art_x-margin+10, art_y-margin+16))
    image.alpha_composite(art, (art_x, art_y))
    center_x = 1042 if four else 1362
    song_title = fit_title(root, settings['title'], phi=use_jacket, size=97 if four else 108, width=660 if four else 800)
    centered_runs(image, song_title, (center_x, 234 if four else 181))
    title = title_image(root, four)
    image.alpha_composite(title, (round(center_x-title.width/2), round((406.5 if four else 383)-title.height/2)))
    selected = sorted(settings['difficulties'], key=lambda item: item['id'] not in ('ftr', 'in'))
    if selected and mai:
        colors = ('#268ba8', '#339445', '#b78102', '#de4055', '#8b40c9', '#ad67bb', '#dd508a')
        for i, item in enumerate(selected):
            x = round(center_x + (i-(len(selected)-1)/2)*(287 if four else 370))
            y = 624 if four else 635
            w, h = (131, 92) if four else (162, 104)
            color = colors[DIFFICULTIES['maimai'][item['id']]-1]
            ImageDraw.Draw(image).rounded_rectangle((x-w, y-h, x+w, y+h), 28, color, 'white', width=6)
            name = item['id'].upper()
            face = fit_text(root, name, 'Exo-VariableFont_wght.ttf', 46, w*2-28)
            face.set_variation_by_axes([650])
            centered_text(image, name, face, (x, y-h//2 if item['level'] else y))
            if item['level']:
                face = fit_text(root, item['level'], 'Exo-VariableFont_wght.ttf', h, w*2-30)
                centered_text(image, item['level'], face, (x, y+h//3))
    elif selected and settings['source'] == 'phi':
        spacing = 280 if four else 356
        badge_y = 508 if four else 527
        for index, item in enumerate(selected):
            center = center_x+(index-(len(selected)-1)/2)*spacing
            with Image.open(resource_directory(root)/'cover'/f'diff_{item["id"]}.png') as source:
                badge = source.convert('RGBA').resize((221 if four else 280, 213 if four else 282), Image.Resampling.LANCZOS)
            image.alpha_composite(badge, (round(center-badge.width/2), badge_y))
            color = '#c00000' if item['id'] == 'in' else '#5a238d'
            if item['level']:
                face = fit_text(root, item['level'], 'Exo-VariableFont_wght.ttf', 100 if four else 124, badge.width*.9)
                face.set_variation_by_axes([400])
                centered_text(image, item['level'], face, (center, 611 if four else 671), stroke=3, stroke_fill=color)
            face = font(root, 'Exo-VariableFont_wght.ttf', 54 if four else 64)
            face.set_variation_by_axes([600])
            centered_text(image, item['id'].upper(), face, (center, 698 if four else 778), stroke=2, stroke_fill=color)
    elif selected:
        # One isotropic scale for every complete badge. The visible diamond
        # widths approximate the two slightly different reference badges.
        badge_scale = (208 if four else 240) / 196
        spacing = 282 if four else 327
        diamond_middle = 625 if four else 635
        for index, item in enumerate(selected):
            with Image.open(resource_directory(root)/'cover'/f'diff_{item["id"]}.png') as source:
                badge = source.convert('RGBA')
            badge = badge.resize((round(badge.width*badge_scale), round(badge.height*badge_scale)),
                                 Image.Resampling.LANCZOS)
            source_x, source_y = diamond_center(badge)
            center = center_x+(index-(len(selected)-1)/2)*spacing
            image.alpha_composite(badge, (round(center-source_x), round(diamond_middle-source_y)))
            if item['level']:
                face = fit_text(root, item['level'], 'Exo-VariableFont_wght.ttf',
                                round(98*badge_scale*1.02), 200*badge_scale*.83)
                centered_text(image, item['level'], face,
                              (center+(4 if item['level'].endswith('+') else -2), diamond_middle-2),
                              stroke=2, stroke_fill={'ftr': '#864674', 'byd': '#8e1833', 'ins': '#00297a', 'etr': '#6d5b84'}[item['id']])
    rect = (9525, 5340191, 11829574, 1243013) if four else (4449, 5576571, 12187555, 1281431)
    sx, sy, sw, sh = box(*rect)
    ImageDraw.Draw(image).rectangle((0, sy, width, height), fill='black')
    image.alpha_composite(strip.resize((sw, sh), Image.Resampling.LANCZOS), (sx, sy))
    return image.convert('RGB')


def render(root, directory, chart, payload, save=False):
    settings = options(payload)
    from rhythm_parser.render.media import probe
    info = probe(directory/f'output_{settings["video_chart"]}.mp4')
    if not info['is_60fps']:
        raise ValueError('滚动节奏视频必须为 60fps，请重新渲染')
    if settings['strip_frame'] >= FPS:
        raise ValueError('该秒内的帧号需小于 60')
    timestamp = settings['strip_seconds']+settings['strip_frame']/FPS
    if timestamp >= info['duration']:
        raise ValueError('截取位置超过节奏视频时长')
    with Image.open(jacket_path(directory)) as source:
        jacket = ImageOps.exif_transpose(source).convert('RGBA')
    background = None
    if settings['source'] == 'arcaea':
        with Image.open(background_path(root, settings['background'], directory)) as source:
            background = ImageOps.exif_transpose(source).convert('RGBA')
    strip = rhythm_frame(directory, settings['video_chart'], timestamp)
    files = []
    for ratio, size in FORMATS.items():
        image = draw_cover(root, size, settings, background, jacket, strip)
        name = f'cover_{ratio}.png'
        if save:
            temporary = directory / f'cover_{ratio}.tmp.png'
            try:
                image.save(temporary)
                temporary.replace(directory/name)
            finally:
                temporary.unlink(missing_ok=True)
            url = artifact_url(directory, chart, name)
        else:
            image.thumbnail((960, 720), Image.Resampling.LANCZOS)
            output = BytesIO()
            image.save(output, format='PNG')
            url = 'data:image/png;base64,'+base64.b64encode(output.getvalue()).decode('ascii')
        files.append(dict(name=name, url=url, width=size[0], height=size[1]))
    if save:
        save_settings(directory, settings)
    return dict(files=files)
