from rhythm_parser.chart.timing import (
    TimingIndex, first_note_beat, measure_origin, chart_first_note_beat, read_timing, measure_number
)
from rhythm_parser.render.audio import build_arcaea_audio, build_phi_audio
from rhythm_parser.chart.editing import hydrate, layout
import os
import math
from rhythm_parser.runtime import should_generate, tqdm
from PIL import Image, ImageFont, ImageDraw
import subprocess
import time
import cairosvg
import io
import numpy as np
from functools import lru_cache
import hashlib
import json
import xml.etree.ElementTree as ET
from pathlib import Path
from rhythm_parser.files import atomic_write
from rhythm_parser.render.media import FPS, WIDTH, HEIGHT, PREROLL, RHYTHM_HEIGHT, audio_duration
from rhythm_parser.render.svg import svg_tile, svg_tile_index

TILE_STEP = 2500
TILE_SPAN = 2820
TILE_SCALE = 6
TILE_HEIGHT = 48 * TILE_SCALE

def blend_frame(default_image, rhythm_image, box, fade_mask, border, actual_border=None):
    """Composite directly in RGB using masks prepared once for the video."""
    canvas = Image.composite(rhythm_image.crop(box), default_image.crop(box), fade_mask)
    canvas.paste(border[0], (0, 0), border[1])
    if actual_border is not None:
        canvas.paste(actual_border[0], (0, 0), actual_border[1])
    return canvas


def prepare_overlay(image):
    return image.convert('RGB'), image.getchannel('A')


def prepare_tiles(cache, svg, svg_width, segments):
    fingerprint = {
        'renderer': 5, 'width': svg_width, 'step': TILE_STEP, 'span': TILE_SPAN,
        'scale': TILE_SCALE, 'svg': hashlib.sha256(svg).hexdigest(),
    }
    paths = [cache / f'{index}.png' for index in range(segments)]
    manifest = cache / 'manifest.json'
    try:
        cached = json.loads(manifest.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        cached = None
    if cached == fingerprint and all(path.is_file() for path in paths):
        return paths

    cache.mkdir(parents=True, exist_ok=True)
    manifest.unlink(missing_ok=True)
    root = ET.fromstring(svg)
    padded_width = min(TILE_SPAN, svg_width) * TILE_SCALE
    ranges = [(index*TILE_STEP, min(TILE_SPAN, svg_width-index*TILE_STEP)) for index in range(segments)]
    tile_children = svg_tile_index(root, ranges)
    for index, path in enumerate(paths):
        start, width = ranges[index]
        raster = cairosvg.svg2png(bytestring=svg_tile(root, start, width, children=tile_children[index]).encode('utf-8'),
                                output_width=width * TILE_SCALE, output_height=TILE_HEIGHT)
        temporary = path.with_suffix('.tmp')
        try:
            with Image.open(io.BytesIO(raster)) as image:
                with Image.new('RGB', (padded_width, TILE_HEIGHT)) as tile:
                    mask = image if image.mode == 'RGBA' else None
                    tile.paste(image, (0, 0), mask)
                    tile.save(temporary, format='PNG', compress_level=1)
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
    atomic_write(manifest, json.dumps(fingerprint))
    for path in cache.glob('*.png'):
        if path.stem.isdecimal() and int(path.stem) >= segments:
            path.unlink(missing_ok=True)
    return paths


def load_tile(path):
    with Image.open(path) as tile:
        return tile.convert('RGB')


def render_video(config):
    from rhythm_parser.render.composition import record_render
    """Render output_<chart>.mp4 using the existing frame pipeline."""
    chart = config.chart
    output = config.video_path
    if not should_generate(output, 'video'):
        print(f'沿用已有节奏视频: {output}', flush=True)
        return output
    fps = FPS
    # 解析timing
    timing_file_path = str(config.timing_path)
    timing_document = read_timing(timing_file_path)
    timing_info = timing_document.display_timings()
    timeline = TimingIndex(timing_info)
    first_beat = chart_first_note_beat(config, timing_document, timeline)
    origin = measure_origin(first_beat)
    anchor_beat = first_note_beat(config, timing_document, timeline=timeline)
    entries, _ = hydrate(config, timing_document)
    first_coordinate = (origin if timing_document.measure_start is not None else
                        origin + layout(config, timing_document, entries, timeline)[0] - anchor_beat)
    intro_duration = PREROLL

    bpm_change = [(current[0], 1 if current[1] > previous[1] else -1)
                  for previous, current in zip(timing_info, timing_info[1:]) if previous[1] != current[1]]

    # 读取音频文件
    audio_path = config.note_audio_path

    # 检查是否已经存在合成后的音频文件
    generate_audio = should_generate(audio_path, 'audio')

    if generate_audio and config.is_phi:
        build_phi_audio(config)

    if generate_audio and not config.is_phi:
        build_arcaea_audio(config)

    from rhythm_parser.render.svg import render_chart
    measure_positions, canvas_layout = render_chart(config)
    beat_offset = canvas_layout['origin'] - 1.139


    # 渲染视频帧部分
    frame_dir = config.chart_dir / f'frame_{chart}'
    os.makedirs(frame_dir, exist_ok=True)

    svg = {name: (config.chart_dir / f'{name}_{chart}.svg').read_bytes() for name in ('default', 'rhythm')}
    svg_width = canvas_layout['width']
    num_segments = math.ceil(svg_width / TILE_STEP)
    step_pixels = TILE_STEP * TILE_SCALE
    default_tiles = prepare_tiles(frame_dir / 'default', svg['default'], svg_width, num_segments)
    rhythm_tiles = prepare_tiles(frame_dir / 'rhythm', svg['rhythm'], svg_width, num_segments)

    @lru_cache(maxsize=2)
    def tile_pair(index):
        return load_tile(default_tiles[index]), load_tile(rhythm_tiles[index])

    border_frames = []
    for i in range(30):
        border_path = config.assets_dir / 'frame' / f'frame_{i:02d}.png'
        if os.path.exists(border_path):
            border_img = Image.open(border_path).convert('RGBA')
            border_frames.append(prepare_overlay(border_img))
    actual_bpm_path = config.assets_dir / 'frame' / 'actual_bpm.png'

    actual_bpm_image = prepare_overlay(Image.open(actual_bpm_path).convert('RGBA'))
    if not border_frames:
        raise ValueError('缺少 assets/frame/frame_00.png 等边框资源')

    # 获取音频时长
    audio_duration_seconds = audio_duration(audio_path)
    duration = audio_duration_seconds + intro_duration + 2
    print(f"音频时长: {audio_duration_seconds:.2f}秒")
    total_frames = int(duration * fps)

    # 加载字体
    font_path_a = config.assets_dir / 'fonts' / 'noto-sans-extracondensed.ttf'
    font_path_b = config.assets_dir / 'fonts' / 'Exo-VariableFont_wght.ttf'
    font_actual = ImageFont.truetype(font_path_a, 28)
    font_large = ImageFont.truetype(font_path_a, 65)
    font_exo = ImageFont.truetype(font_path_b, 28)
    font_exo.set_variation_by_axes([500])

    # 渲染帧
    start_time = time.time()
    white = (255, 255, 255, 255)
    ease_values = [0, 0.05, 0.153, 0.295, 0.445, 0.576, 0.683, 0.767, 0.834, 0.885, 0.925, 0.954, 0.976, 0.99, 0.998, 1]

    # 计算滚动距离函数
    timing_starts = tuple(float(item[0]) / 1000 for item in timing_info)
    timing_cursor = 0
    change_cursor = -1
    change_times = tuple(timestamp / 1000 for timestamp, _ in bpm_change)
    signature_cache = []
    for item in timing_info:
        note_value_per_beat = item[3] / item[4]
        beats_per_measure = item[2] * item[3] / 4
        signature_cache.append(f"{beats_per_measure * note_value_per_beat.denominator}/{note_value_per_beat.numerator}")

    def frame_state(frame_num):
        nonlocal timing_cursor, change_cursor
        music_time = frame_num / fps - intro_duration
        while timing_cursor + 1 < len(timing_starts) and timing_starts[timing_cursor + 1] <= music_time:
            timing_cursor += 1
        while change_cursor + 1 < len(change_times) and change_times[change_cursor + 1] <= music_time:
            change_cursor += 1
        item = timing_info[timing_cursor] if timing_info else None
        if item is None:
            return music_time * 1000, 0, 0, '4/4', music_time * 0, None
        music_time_ms = music_time * 1000
        if music_time_ms < timing_info[0][0]:
            current_beat = music_time_ms * timing_info[0][1] / 60000 * timing_info[0][4]
        else:
            current_beat = (timeline.beats[timing_cursor]
                            + (music_time_ms-timing_info[timing_cursor][0])
                            * timing_info[timing_cursor][1] / 60000 * timing_info[timing_cursor][4])
        return (music_time * 1000, item[1] * item[4], item[1],
                signature_cache[timing_cursor], current_beat, change_cursor)

    def calculate_distance(state):
        return (beat_offset + state[4] - anchor_beat) * 288

    def get_measure_number(distance):
        beat = distance / 288 + origin - beat_offset
        return measure_number(measure_positions, first_coordinate, beat)

    def ease_animation(frame_num, state):
        color = white
        target_color = (255, 0, 0, 255)
        scale = 1.0
        frames_since_change = 0

        # 获取当前音乐时间
        music_time = state[0] / 1000
        change_index = state[5]
        if change_index is not None and change_index >= 0:
            timestamp, direction = bpm_change[change_index]
            time_diff = music_time - timestamp / 1000
            if 0 <= time_diff < 0.5:
                frames_since_change = int(time_diff * fps) + 1
                target_color = (255, 0, 0, 255) if direction == 1 else (0, 128, 255, 255)

        # 计算动画进度
        progress_frame = frames_since_change if 1 <= frames_since_change <= 30 else 0

        if progress_frame > 0:
            if progress_frame <= 15:
                progress = ease_values[progress_frame]
                color = target_color
                scale = 1.0 + 0.1 * progress
            else:
                progress = ease_values[progress_frame - 15]
                r = int(target_color[0] + (255 - target_color[0]) * progress)
                g = int(target_color[1] + (255 - target_color[1]) * progress)
                b = int(target_color[2] + (255 - target_color[2]) * progress)
                color = (r, g, b, 255)
                scale = 1.1 - 0.1 * progress

        return color, scale

    @lru_cache(maxsize=96)
    def text_overlay(signature, measure, current_bpm, bpm, color, scale):
        overlay = Image.new('RGBA', (512, 192), (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        draw.text((10, 2), signature, font=font_exo, fill=white)
        if measure > 0:
            text = str(measure)
            draw.text((198-draw.textlength(text, font=font_exo), 2), text, font=font_exo, fill=white)
        if current_bpm != bpm:
            text = f'Actual BPM: {round(bpm + 0.01)}'
            draw.text((106-draw.textlength(text, font=font_actual)//2, 145), text, font=font_actual, fill=white)
        text = str(round(current_bpm + 0.01))
        bounds = font_large.getbbox(text)
        text_width, text_height = bounds[2]-bounds[0], bounds[3]-bounds[1]
        if abs(scale-1.0) > 0.001:
            temporary = Image.new('RGBA', (text_width, text_height*2), (0, 0, 0, 0))
            ImageDraw.Draw(temporary).text((0, 0), text, font=font_large, fill=color)
            scaled_width, scaled_height = int(text_width*scale), int(text_height*scale*2)
            scaled = temporary.resize((scaled_width, scaled_height), Image.Resampling.LANCZOS)
            overlay.alpha_composite(scaled, (106-scaled_width//2, 53-(scaled_height-text_height*2)*3//8))
        else:
            draw.text((106-text_width//2, 53), text, font=font_large, fill=color)
        return prepare_overlay(overlay)

    # 启动ffmpeg进程，从stdin读取rawvideo
    output_video = config.video_path
    temporary_video = config.chart_dir / f'output_{chart}.tmp.mp4'
    def setup_ffmpeg_pipe():
        ffmpeg_cmd = [
            'ffmpeg', '-hide_banner', '-loglevel', 'error',
            '-y',
            '-f', 'rawvideo',
            '-pix_fmt', 'rgb24',
            '-s', '1920x192',
            '-r', str(fps),
            '-i', 'pipe:0',
            '-f', 'lavfi',
            '-i', f'anullsrc=channel_layout=stereo:sample_rate=44100:duration={intro_duration}',
            '-i', audio_path,
            '-filter_complex',
            f'[1:a][2:a]concat=n=2:v=0:a=1,apad,atrim=duration={total_frames/fps}[audio]',
            '-c:v', 'libx264',
            '-pix_fmt', 'yuv420p',
            '-crf', '18',
            '-preset', 'veryfast',
            '-c:a', 'aac',
            '-b:a', '192k',
            '-map', '0:v:0',
            '-map', '[audio]',
            temporary_video
        ]

        return subprocess.Popen(ffmpeg_cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=None, bufsize=1024*1024)

    # 预计算alpha遮罩
    alpha_values = np.zeros(1920, dtype=np.uint8)
    start_fade = int(1920 * 0.128)
    end_fade = int(1920 * 0.168)
    if start_fade < end_fade:
        fade_length = end_fade - start_fade
        fade_values = np.linspace(0, 255, fade_length, dtype=np.uint8)
        alpha_values[start_fade:end_fade] = fade_values
    alpha_values[end_fade:] = 255
    fade_mask = Image.fromarray(np.repeat(alpha_values[np.newaxis, :], 192, axis=0), 'L')

    ffmpeg_process = setup_ffmpeg_pipe()

    # 渲染帧主函数
    with tqdm(total=total_frames, desc="渲染帧", unit="帧") as pbar:

        # 渲染每一帧
        for frame_num in range(int(total_frames)):
            state = frame_state(frame_num)
            distance = calculate_distance(state)
            hud_distance = distance
            _, current_bpm, bpm, signature, _, _ = state

            distance = min(max(0, distance), max(0, svg_width*TILE_SCALE-WIDTH))
            segment_index = min(num_segments-1, max(0, int(distance // step_pixels)))
            x_offset = distance-segment_index*step_pixels

            default_image, rhythm_image = tile_pair(segment_index)
            canvas = blend_frame(default_image, rhythm_image,
                                 (x_offset, 0, x_offset+WIDTH, RHYTHM_HEIGHT),
                                 fade_mask, border_frames[frame_num % len(border_frames)],
                                 actual_bpm_image if current_bpm != bpm else None)
            text_color, text_scale = ease_animation(frame_num, state)
            hud, hud_mask = text_overlay(signature, get_measure_number(hud_distance),
                                         current_bpm, bpm, text_color, text_scale)
            canvas.paste(hud, (0, 0), hud_mask)
            frame_data = canvas.tobytes()
            ffmpeg_process.stdin.write(frame_data)

            pbar.update(1)

    ffmpeg_process.stdin.close() 
    if ffmpeg_process.wait() != 0:
        raise RuntimeError('FFmpeg encoding failed; see log above')
    if not temporary_video.exists():
        raise RuntimeError('FFmpeg did not produce a video file')
    temporary_video.replace(output_video)
    record_render(config.chart_dir, chart, 'rhythm')
    total_time = time.time() - start_time
    print(f"渲染完成！总时间: {total_time:.1f}秒, 平均速度: {total_frames/total_time:.1f}帧/秒")

    # 检查输出文件
    if os.path.exists(output_video):
        file_size = os.path.getsize(output_video) / (1024*1024)
        print(f"视频合成成功: {output_video}")
        print(f"文件大小: {file_size:.2f} MB")
        print("渲染完成！")
    else:
        print("错误：视频文件未生成")


