import re
import os
import math
import keyboard
from pydub import AudioSegment
from tqdm import tqdm
from fractions import Fraction
from PIL import Image, ImageFont, ImageDraw
import subprocess
import time
import cairosvg
import io
import numpy as np

# 读取配置文件
config_file = os.path.join(os.path.dirname(__file__), 'config.txt')
with open(config_file, 'r', encoding='utf-8') as file:
    config_lines = file.readlines()
slow = 0
for line in config_lines:
    if line.startswith('folder='):
        folder = line.strip().split('=')[1]
    if line.startswith('chart='):
        chart = int(line.strip().split('=')[1])
    if line.startswith('offset='):
        offset = int(line.strip().split('=')[1])
    if line.startswith('volume='):
        volume = float(line.strip().split('=')[1])
    if line.startswith('longchart='):
        longchart = int(line.strip().split('=')[1])
    if line.startswith('width='):
        width = int(line.strip().split('=')[1]) / 1280
if chart == 2:
    aff_file_path = os.path.join(os.path.dirname(__file__), 'charts', folder, '0.aff')
if chart == 3 or chart == 4:
    aff_file_path = os.path.join(os.path.dirname(__file__), 'charts', folder, '1.aff')
if longchart == 0:
    longtime = 210000
else:
    longtime = 360000
fps = 60

# 解析timing
timing_file_path = os.path.join(os.path.dirname(__file__), 'charts', folder, f'timing_{chart}.txt')
with open(timing_file_path, 'r', encoding='utf-8') as file:
    timing_lines = file.readlines()
timing_info = []
original_timing = []
start = 0
for line in timing_lines:
    if line.startswith('start='):
        start = int(line.strip().split('=')[1])
    if line.startswith('timing('):
        parts = line.strip().strip('timing()').strip(');').split(',')
        timestamp = int(parts[0])
        bpm = float(parts[1])
        beats_per_measure = Fraction(parts[2])
        note_value_per_beat = Fraction(parts[3]) if len(parts) > 3 else Fraction(4)
        speed = Fraction(parts[4]) if len(parts) > 4 else 1
        original_timing.append((timestamp, bpm, speed))
        if 20<= bpm <= 500:
            timing_info.append((timestamp, bpm, beats_per_measure, note_value_per_beat, speed))
beat_offset = 14.861
first_speed = timing_info[0][4]
intro_duration = beat_offset * 60 / timing_info[0][1] / first_speed

# 计算每个timing在全曲中的拍数
timing_beats = []
bpm_change = []
current_beat = 16
last_timestamp = -offset
last_bpm = timing_info[0][1]

for i, (timestamp, bpm, beats_per_measure, note_value_per_beat, speed) in enumerate(timing_info):
    last_speed = timing_info[i - 1][4] if i - 1 >= 0 else speed
    delta_time = timestamp - last_timestamp
    delta_beats = delta_time / 1000 * last_bpm / 60 * last_speed
    current_beat += delta_beats
    next_timestamp = timing_info[i + 1][0] if i + 1 < len(timing_info) else timestamp
    next_delta_time = next_timestamp - timestamp
    next_delta_beats = next_delta_time / 1000 * bpm / 60 * speed
    timing_beats.append((current_beat, bpm, beats_per_measure, next_delta_beats, note_value_per_beat, speed))
    if bpm != last_bpm:
        bpm_change_direction = 1 if bpm > last_bpm else -1
        bpm_change.append((timestamp, bpm_change_direction))
    last_timestamp = timestamp
    last_bpm = bpm

# 过滤出合适的小节线timing
filtered_timings = []
last_beat = 16
last_beats_per_measure = timing_info[0][2] * timing_info[0][4]
for i, (current_beat, bpm, beats_per_measure, next_delta_beats, note_value_per_beat, speed) in enumerate(timing_beats):
    remainder = (current_beat - last_beat) % last_beats_per_measure
    if remainder < 0.02 or remainder > last_beats_per_measure - 0.02:
        filtered_timings.append((current_beat, bpm, beats_per_measure, note_value_per_beat, speed))
        last_beat = current_beat
    last_beats_per_measure = beats_per_measure * timing_info[i][4]
if len(timing_info) == 1:
    filtered_timings = timing_info
    
# 生成小节线位置数组
measure_positions = []
current_beat = 16
current_index = 0
total_beats = 680 if longchart == 0 else 1600

while current_beat <= total_beats:
    measure_positions.append(current_beat)
    if current_index < len(filtered_timings) - 1 and current_beat + 0.02 >= filtered_timings[current_index + 1][0]:
        current_index += 1
    if current_index >= len(filtered_timings):
        current_beat += timing_info[-1][2] * timing_info[-1][4]
    else:
        current_beat += filtered_timings[current_index][2] * filtered_timings[current_index][4]
measure_positions = sorted(set(measure_positions))

# 读取音频文件
tap_path = os.path.join(os.path.dirname(__file__), 'note_sounds', f'tap.wav')
arc_path = os.path.join(os.path.dirname(__file__), 'note_sounds', f'arc.wav')
base_path = os.path.join(os.path.dirname(__file__), 'charts', folder, f'base.ogg')
base_type = 'ogg'
if os.path.exists(base_path) == False:
    base_path = os.path.join(os.path.dirname(__file__), 'charts', folder, f'base.mp3')
    base_type = 'mp3'
if os.path.exists(base_path) == False:
    base_path = os.path.join(os.path.dirname(__file__), 'charts', folder, f'base.wav')
    base_type = 'wav'
audio_path = os.path.join(os.path.dirname(__file__), 'charts', folder, f"note_{chart}.wav")

# 检查是否已经存在合成后的音频文件
generate_audio = True
if os.path.exists(audio_path):
    print(f"文件 {audio_path} 已经存在。")
    print("按回车重新生成，按空格跳过。")
    while True:
        if keyboard.is_pressed('enter'):
            break
        if keyboard.is_pressed('space'):
            generate_audio = False
            break

# 执行音频合成
if generate_audio:
    # 加载音频文件
    tap = AudioSegment.from_wav(tap_path) #-6
    arc = AudioSegment.from_wav(arc_path) #-6
    # 解析音符时间（tap, hold, arc, arctap）
    with open(aff_file_path, 'r', encoding='utf-8') as file:
        lines = file.readlines()
    note_times = []
    arc_times = []
    offset = 0
    for line in lines:
        # 匹配offset
        offset_match = re.search(r"AudioOffset:([-]?\d+)", line)
        if offset_match:
            offset = int(offset_match.group(1))
        # 匹配tap音符
        tap_match = re.search(r"\((\d+),\d+\);", line)
        if tap_match:
            start_time = int(tap_match.group(1)) + offset
            note_times.append(start_time)
        # 匹配hold音符
        hold_match = re.search(r"hold\((\d+),\d+,\d+\);", line)
        if hold_match:
            start_time = int(hold_match.group(1)) + offset
            note_times.append(start_time)
        # 匹配arc音符
        arc_match = re.search(r"arc\((\d+),(\d+),.*?,.*?,.*?,.*?,.*?,(\d),\w+,false(?:,.*?)?\);", line)
        if arc_match:
            start_time = int(arc_match.group(1)) + offset
            if arc_match.group(1) != arc_match.group(2) or arc_match.group(3) == '3':
                arc_times.append(start_time)
        # 匹配arctap音符
        arctap_matches = re.findall(r"arctap\((\d+)\)", line)
        for start_time_str in arctap_matches:
            start_time = int(start_time_str) + offset
            arc_times.append(start_time)
    note_times = sorted(note_times)
    arc_times = sorted(arc_times)

    # 在对应的时间戳位置插入tap.wav和arc.wav
    if base_type == 'ogg':
        full_audio = AudioSegment.from_ogg(base_path) + 20 * math.log10(volume)
    elif base_type == 'wav':
        full_audio = AudioSegment.from_wav(base_path) + 20 * math.log10(volume)
    else:
        full_audio = AudioSegment.from_mp3(base_path) + 20 * math.log10(volume)
    total_items = len(note_times) + len(arc_times)
    with tqdm(total=total_items, desc="Processing") as pbar:
        for atime in note_times:
            full_audio = full_audio.overlay(tap, position=atime)
            pbar.update(1)
        for atime in arc_times:
            full_audio = full_audio.overlay(arc, position=atime)
            pbar.update(1)

    # 保存合成后的音频
    full_audio.export(audio_path, format="mp3")
    print(f"音频文件已保存到 {audio_path}")

time.sleep(0.1)

# 渲染视频帧部分
frame_dir = os.path.join(os.path.dirname(__file__), 'charts', folder, f'frame_{chart}')
os.makedirs(frame_dir, exist_ok=True)

# 生成纵向拼接PNG
generate_png = True
svg_type = 'default'
svg_width = 76800 if longchart == 1 else 32640
svg_height = 48
num_segments = math.ceil(svg_width / 2500)
segment_width = min(2820, svg_width) * 6
segment_height = 288
total_height = segment_height * num_segments  # 纵向拼接总高度

default_png_path = os.path.join(frame_dir, f'default_{chart}.png')
rhythm_png_path = os.path.join(frame_dir, f'rhythm_{chart}.png')
border_frames = []
for i in range(30):
    border_path = os.path.join(os.path.dirname(__file__),'frame', f'frame_{i:02d}.png')
    if os.path.exists(border_path):
        border_img = Image.open(border_path).convert('RGBA')
        border_frames.append(border_img)
actual_bpm_path = os.path.join(os.path.dirname(__file__),'frame', f'actual_bpm.png')

if os.path.exists(default_png_path) and os.path.exists(rhythm_png_path):
    print(f"PNG文件 {default_png_path} 和 {rhythm_png_path} 已经存在。")
    print("按回车重新生成，按空格跳过。")
    while True:
        if keyboard.is_pressed('enter'):
            break
        if keyboard.is_pressed('space'):
            generate_png = False
            break

# 执行PNG生成
if generate_png:
    for svg_type in ['default', 'rhythm']:
        svg_path = os.path.join(os.path.dirname(__file__), 'charts', folder, f'{svg_type}_{chart}.svg')
        
        with open(svg_path, 'r', encoding='utf-8') as f:
            svg_content = f.read()
        combined_image = Image.new('RGB', (segment_width, total_height), (0, 0, 0))
        for i in range(num_segments):
            start_x = i * 2500
            current_width = min(2820, svg_width - start_x)
            
            viewbox_match = re.search(r'viewBox="([^"]+)"', svg_content)
            new_viewbox = f"{start_x} 0 {current_width} {svg_height}"
            
            if viewbox_match:
                modified = svg_content.replace(f'viewBox="{viewbox_match.group(1)}"', f'viewBox="{new_viewbox}"')
            else:
                modified = re.sub(r'<svg([^>]*)>', f'<svg\\1 viewBox="{new_viewbox}">', svg_content)
            png_data = cairosvg.svg2png(bytestring=modified, output_width=int(current_width * 6), output_height=288)
            segment = Image.open(io.BytesIO(png_data))
            segment_png = Image.new('RGB', (16920 , 288), (0, 0, 0))
            segment_png.paste(segment, (0, 0), segment)
            combined_image.paste(segment_png, (0, i * segment_height))
        
        # 保存拼接后的PNG
        output_path = os.path.join(frame_dir, f'{svg_type}_{chart}.png')
        combined_image.save(output_path, compress_level=1, optimize=True)
        print(f"已创建{svg_type}纵向拼接PNG: {output_path} ({combined_image.size})")

# 加载拼接后的PNG
default_image = Image.open(default_png_path)
rhythm_image = Image.open(rhythm_png_path)
actual_bpm_image = Image.open(actual_bpm_path)

# 获取音频时长
audio_duration = len(AudioSegment.from_mp3(audio_path)) / 1000.0     #*0#测试用
duration = audio_duration + intro_duration + 2    #*0#测试用
print(f"音频时长: {audio_duration:.2f}秒")
total_frames = int(duration * fps)

# 加载字体
font_path_a = os.path.join(os.path.dirname(__file__), "fonts", "noto-sans-extracondensed.ttf")
font_path_b = os.path.join(os.path.dirname(__file__), "fonts", "Exo-VariableFont_wght.ttf")
font_small = ImageFont.truetype(font_path_a, 24)
font_actual = ImageFont.truetype(font_path_a, 28)
font_large = ImageFont.truetype(font_path_a, 65)
font_exo = ImageFont.truetype(font_path_b, 28)
font_exo.set_variation_by_axes([500])

# 渲染帧
start_time = time.time()
white = (255, 255, 255, 255)
ease_values = [0, 0.05, 0.153, 0.295, 0.445, 0.576, 0.683, 0.767, 0.834, 0.885, 0.925, 0.954, 0.976, 0.99, 0.998, 1]

# 计算滚动距离函数
def calculate_distance(frame_num):

    time_sec = frame_num / fps
    first_bpm = original_timing[0][1] * original_timing[0][2]
    
    # 适配音乐开始前
    if time_sec <= intro_duration:
        distance = time_sec * first_bpm / 60 * 288
        return distance
    music_time = time_sec - intro_duration
    total_distance = beat_offset * 288
    
    # 查找当前音乐时间对应的timing段
    for i in range(len(original_timing)):
        start_time = original_timing[i][0] / 1000
        bpm = original_timing[i][1] * original_timing[i][2]
        end_time = original_timing[i + 1][0] / 1000 if i + 1 < len(original_timing) else duration
        timing_duration = end_time - start_time

        # 如果音乐时间在当前段之后，计算整个段的距离
        if music_time > end_time:
            total_distance += timing_duration * bpm / 60 * 288
        # 如果音乐时间在当前段内，计算部分距离
        else:
            if timing_duration > 0.005:
                time_in_segment = music_time - start_time
                total_distance += time_in_segment * bpm / 60 * 288
            break
    
    return total_distance

# 获取当前bpm数值函数
def bpm_display(frame_num):

    time_sec = frame_num / fps
    if not timing_info:
        return 0
    music_time = time_sec - intro_duration
    current_bpm = timing_info[0][1] * timing_info[0][4]
    
    # 查找当前音乐时间对应的timing段
    for i in range(len(timing_info)):
        start_time = timing_info[i][0] / 1000
        bpm = timing_info[i][1]
        end_time = timing_info[i + 1][0] / 1000 if i + 1 < len(timing_info) else duration
        if music_time <= end_time:
            current_bpm = bpm * timing_info[i][4]
            break
    
    return current_bpm, bpm

# 获取拍号函数
def get_time_signature(frame_num):
    time_sec = frame_num / fps
    if not timing_info:
        return "4/4"
    music_time = time_sec - intro_duration
    
    # 查找当前音乐时间对应的timing段
    for i in range(len(timing_info)):
        start_time = timing_info[i][0] / 1000
        bpm = timing_info[i][1] * timing_info[i][4]
        end_time = timing_info[i + 1][0] / 1000 if i + 1 < len(timing_info) else duration
        if music_time > end_time:
            continue
        else:
            note_value_per_beat = timing_info[i][3] / timing_info[i][4]
            beats_per_measure = timing_info[i][2] * timing_info[i][3] / 4
            return f"{beats_per_measure * note_value_per_beat.denominator}/{note_value_per_beat.numerator}"
    return "4/4"

start_distance = calculate_distance((intro_duration + start * 0.001)* fps)
measure_start = 1

# 根据滚动距离计算小节号
def get_measure_number(distance):
    global measure_positions
    beats_from_start = distance / 288 + 16 - beat_offset
    
    # 找到最后一个小于等于当前拍数的小节线
    measure_index = 0
    for i, measure_beat in enumerate(measure_positions):
        if measure_beat - 0.01 <= beats_from_start:
            measure_index = i - measure_start
        else:
            break
    return measure_index

measure_start = get_measure_number(start_distance)

# 计算缓动动画
def ease_animation(frame_num):
    color = white
    target_color = (255, 0, 0, 255)
    scale = 1.0
    frames_since_change = 0
    
    # 获取当前音乐时间
    time_sec = frame_num / fps
    music_time = time_sec - intro_duration
    
    # 计算距离最近一次BPM变化的帧数
    for timestamp, direction in reversed(bpm_change):
        change_time = timestamp / 1000
        time_diff = music_time - change_time
        if 0 <= time_diff < 0.5:
            frames_since_change = int(time_diff * fps) + 1
            target_color = (255, 0, 0, 255) if direction == 1 else (0, 128, 255, 255)
            break
        else:
            frames_since_change = 0
    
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

# 启动ffmpeg进程，从stdin读取rawvideo
output_video = os.path.join(os.path.dirname(__file__), 'charts', folder, f'output_{chart}.mp4')
def setup_ffmpeg_pipe():
    ffmpeg_cmd = [
        'ffmpeg',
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
        '[1:a][2:a]concat=n=2:v=0:a=1[audio]',
        '-c:v', 'libx264',
        '-pix_fmt', 'yuv420p',
        '-crf', '18',
        '-preset', 'fast',
        '-c:a', 'aac',
        '-b:a', '192k',
        '-map', '0:v:0',
        '-map', '[audio]',
        output_video
    ]
    
    return subprocess.Popen(ffmpeg_cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

# 预计算alpha遮罩
alpha_values = np.zeros(1920, dtype=np.uint8)
start_fade = int(1920 * 0.128)
end_fade = int(1920 * 0.168)
if start_fade < end_fade:
    fade_length = end_fade - start_fade
    fade_values = np.linspace(0, 255, fade_length, dtype=np.uint8)
    alpha_values[start_fade:end_fade] = fade_values
alpha_values[end_fade:] = 255

ffmpeg_process = setup_ffmpeg_pipe()

# 渲染帧主函数
with tqdm(total=total_frames, desc="渲染帧", unit="帧") as pbar:
    
    # 渲染每一帧
    for frame_num in range(int(total_frames)):
        distance = calculate_distance(frame_num)
        current_bpm, bpm = bpm_display(frame_num)
        filename = f"frame_{frame_num:05d}.png"
        output_path = os.path.join(frame_dir, filename)
        
        segment_index = int(distance // 15000)
        x_offset = distance % 15000
        if segment_index >= num_segments:
            segment_index = num_segments - 1
            x_offset = min(x_offset, 15000 - 1920)
        y_offset = segment_index * segment_height
        
        # 裁剪图片
        default_crop = default_image.crop((
            x_offset, y_offset,
            x_offset + 1920, y_offset + 192
        )).convert('RGBA')
        rhythm_crop = rhythm_image.crop((
            x_offset, y_offset,
            x_offset + 1920, y_offset + 192
        )).convert('RGBA')
        
        # 对rhythm_crop应用渐变遮罩
        rhythm_array = np.array(rhythm_crop)
        height, width, _ = rhythm_array.shape
        rhythm_array[:, :, 3] = np.repeat(alpha_values[np.newaxis, :], height, axis=0)
        rhythm_crop = Image.fromarray(rhythm_array, 'RGBA')
        
        # 合成图像
        canvas = Image.new('RGBA', (1920, 192)) # 创建临时画布
        canvas.paste(default_crop, (0, 0)) # 叠加default_crop
        canvas = Image.alpha_composite(canvas, rhythm_crop) # 叠加rhythm_crop
        canvas = Image.alpha_composite(canvas, border_frames[frame_num % 30]) # 叠加边框
        if current_bpm != bpm:
            canvas = Image.alpha_composite(canvas, actual_bpm_image) # 叠加实际BPM边框

        # 绘制拍号文字
        draw = ImageDraw.Draw(canvas)
        draw.text((10, 2), get_time_signature(frame_num), font=font_exo, fill=white)
        
        # 绘制小节号文字
        measure_index = get_measure_number(distance)
        if measure_index > 0:
            measure_text = f"{measure_index}"
            text_width = draw.textlength(measure_text, font=font_exo)
            draw.text((198 - text_width, 2), measure_text, font=font_exo, fill=white)
       
        # 绘制BPM文字
        text_color, text_scale = ease_animation(frame_num)
        bpm_text = f"{round(current_bpm + 0.01)}"

        # 绘制实际BPM文字
        if current_bpm != bpm:
            actual_bpm_text = f"Actual BPM: {round(bpm + 0.01)}"
            text_width = draw.textlength(actual_bpm_text, font=font_actual)
            draw.text((106 - text_width // 2, 145), actual_bpm_text, font=font_actual, fill=white)
 
        
        # 获取原始字体尺寸
        bbox_original = font_large.getbbox(bpm_text)
        orig_width = bbox_original[2] - bbox_original[0]
        orig_height = bbox_original[3] - bbox_original[1]

        if abs(text_scale - 1.0) > 0.001:
            # 创建临时文字图像
            temp_text_img = Image.new('RGBA', (orig_width, orig_height * 2), (0, 0, 0, 0))
            temp_draw = ImageDraw.Draw(temp_text_img)
            temp_draw.text((0, 0), bpm_text, font=font_large, fill=text_color)
            scaled_width = int(orig_width * text_scale)
            scaled_height = int(orig_height * text_scale * 2)
            
            # 缩放文字图像
            scaled_img = temp_text_img.resize((scaled_width, scaled_height), Image.Resampling.LANCZOS)
            x_draw = 106 - scaled_width // 2
            y_draw = 53 - (scaled_height - orig_height * 2) * 3 // 8
            canvas.paste(scaled_img, (x_draw, y_draw), scaled_img)
        else:
            # 无缩放时直接绘制
            bbox_draw = font_large.getbbox(bpm_text)
            x_draw = 106 - (bbox_draw[2] - bbox_draw[0]) // 2
            draw.text((x_draw, 53), bpm_text, font=font_large, fill=text_color)
        
        # 转换回RGB模式并保存
        canvas = canvas.convert('RGB')
        frame_data = np.array(canvas).tobytes()
        ffmpeg_process.stdin.write(frame_data)
        
        pbar.update(1)

total_time = time.time() - start_time
print(f"渲染完成！总时间: {total_time:.1f}秒, 平均速度: {total_frames/total_time:.1f}帧/秒")

ffmpeg_process.stdin.close() 
ffmpeg_process.wait()

# 检查输出文件
if os.path.exists(output_video):
    file_size = os.path.getsize(output_video) / (1024*1024)
    print(f"视频合成成功: {output_video}")
    print(f"文件大小: {file_size:.2f} MB")
    print("渲染完成！")
else:
    print("错误：视频文件未生成")