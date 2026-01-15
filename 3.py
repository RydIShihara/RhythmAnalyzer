import svgwrite
import os
from fractions import Fraction
import shutil

def format_number(value):
    if round(value, 2) % 1 == 0:  # 判断值是否为整数
        return int(value + 0.02)
    else:
        return round(float(value),3)

# 读取设置文件
config_file = os.path.join(os.path.dirname(__file__), 'config.txt')
with open(config_file, 'r', encoding='utf-8') as file:
    config_lines = file.readlines()

# 从设置文件中获取设置
for line in config_lines:
    if line.startswith('folder='):
        folder = line.strip().split('=')[1].strip()
    if line.startswith('chart='):
        chart = int(line.strip().split('=')[1].strip())
    if line.startswith('version='):
        version = int(line.strip().split('=')[1].strip())
    if line.startswith('longchart='):
        longchart = int(line.strip().split('=')[1].strip())
    if line.startswith('a192='):
        a192 = int(line.strip().split('=')[1].strip())

if folder is None:
    raise ValueError("Folder name not found in config file.")

# 解析timing.txt文件内容并检查是否为其他音符为一拍
timing_file_path = os.path.join(os.path.dirname(__file__), 'charts', folder, f'timing_{chart}.txt')
with open(timing_file_path, 'r', encoding='utf-8') as file:
    timing_lines = file.readlines()
timing_info = []
start = 0 
offset = 0
for line in timing_lines:
    if line.startswith('start='):
        start = int(line.strip().split('=')[1])
        print(start)
    elif line.startswith('offset='):
        offset = int(line.strip().split('=')[1])
        print(offset)
    if line.startswith('timing('):
        parts = line.strip().strip('timing()').strip(');').split(',')
        timestamp = int(parts[0])
        bpm = float(parts[1])
        beats_per_measure = Fraction(parts[2])
        note_value_per_beat = Fraction(parts[3]) if len(parts) > 3 else 4
        speed = Fraction(parts[4]) if len(parts) > 4 else 1
        if 20<= bpm <= 500:
            timing_info.append((timestamp, bpm, beats_per_measure, note_value_per_beat, speed))

# 计算每个timing在全曲中的拍数并存储到一个数组中
first_speed = timing_info[0][4]
timing_beats = []
current_beat = 16
last_timestamp = -offset
last_bpm = timing_info[0][1]  # 初始的BPM为第一个timing的BPM

# 计算每个timing在全曲中的拍数并存储到一个数组中
for i, (timestamp, bpm, beats_per_measure, note_value_per_beat, speed) in enumerate(timing_info):
    last_speed = timing_info[i - 1][4] if i - 1 >= 0 else speed
    delta_time = timestamp - last_timestamp
    delta_beats = delta_time / 1000 * last_bpm / 60 * last_speed
    current_beat += delta_beats
    next_timestamp = timing_info[i + 1][0] if i + 1 < len(timing_info) else timestamp
    next_delta_time = next_timestamp - timestamp
    next_delta_beats = next_delta_time / 1000 * bpm / 60 * speed
    timing_beats.append((current_beat, bpm, beats_per_measure, next_delta_beats, note_value_per_beat, speed))
    last_timestamp = timestamp
    last_bpm = bpm

# 打印每个timing对应的拍数，并同时输出到下个timing有多少拍
for i, (current_beat, bpm, beats_per_measure, next_delta_beats, note_value_per_beat, speed) in enumerate(timing_beats):
    print(f"Timing {i}: {format_number(next_delta_beats)}({format_number(current_beat)}), {format_number(bpm)}, {format_number(beats_per_measure)}, {note_value_per_beat}, {speed}")

# 过滤出合适的 timing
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

# 打印 filtered_timings
for timing in filtered_timings:
    print(f"Filtered Timing: {format_number(round(timing[0], 1))}, {format_number(timing[1])}, {format_number(timing[2])}, {timing[3]}, {timing[4]}")

# 生成小节线位置数组
measure_positions = []
current_beat_forward = current_beat = 16
current_index = 0
total_beats = 680 if longchart == 0 else 1600

while current_beat_forward > 0:
    current_beat_forward -= timing_info[0][2] * timing_info[0][4]
    if current_beat_forward > 0:
        measure_positions.append(format_number(current_beat_forward))
measure_positions = sorted(set(measure_positions))
current_index = 0
while current_beat <= total_beats:
    measure_positions.append(format_number(current_beat))
    if current_index < len(filtered_timings) - 1 and current_beat + 0.02 >= filtered_timings[current_index + 1][0]:
        current_index += 1
    if current_index >= len(filtered_timings):
        current_beat += timing_info[-1][2] * timing_info[-1][4]
    else:
        current_beat += filtered_timings[current_index][2] * filtered_timings[current_index][4]
print(f"Total Beats: {format_number(total_beats)}")
print(measure_positions)

# 生成每一拍的竖线位置数组
beat_positions = []
gray_beat_positions = []
sub_measure_positions = []
current_beat = 0

# 拍号规则字典
time_signature_rules = {
    (5, 8): [1.5],
    (6, 8): [1.5],
    (7, 8): [2],
    (9, 8): [1.5, 3],
    (12, 8): [1.5, 3, 4.5],
    #(6, 4): [3],
    #(7, 4): [4],
    (8, 4): [4],
}

# 计算节拍线位置
for i, timing in enumerate(filtered_timings):
    start_beat = max(timing[0], 16)
    speeded_beats = timing[2] * timing[4]
    note_value_per_beat = timing[3] / timing[4]

    # 根据拍号规则计算重拍位置
    next_start_beat = filtered_timings[i + 1][0] if i + 1 < len(filtered_timings) else total_beats
    actual_beats = speeded_beats * note_value_per_beat / 4
    if (actual_beats, note_value_per_beat) in time_signature_rules:
        for offset in time_signature_rules[(actual_beats, note_value_per_beat)]:
            if i == 0:
                beat_forward = 16
                while beat_forward - speeded_beats >= 0:
                    beat_forward -= speeded_beats
                    sub_measure_positions.append(format_number(beat_forward + offset))
            measure_beat = start_beat
            while measure_beat + 0.02 < next_start_beat:
                sub_measure_positions.append(format_number(measure_beat + offset))
                measure_beat += speeded_beats

    # 计算每一拍的位置
    while current_beat + 0.02 < next_start_beat:
        if note_value_per_beat >= 8:
            gray_beat_positions.append(format_number(current_beat))
        else: 
            beat_positions.append(format_number(current_beat))
        current_beat += 4 / note_value_per_beat


# 创建SVG绘图对象，设置黑色背景
if longchart == 0:
    total_length = 32640  # 每拍长度 48 * 总拍数 680
else:
    total_length = 76800  # 每拍长度 48 * 总拍数 1600
svg_file_path = os.path.join(os.path.dirname(__file__), 'charts', folder, f'rhythm_{chart}.svg')
default_svg_file_path = os.path.join(os.path.dirname(__file__), 'charts', folder, f'default_{chart}.svg')
dwg = svgwrite.Drawing(svg_file_path, profile='tiny', size=(f'{total_length}px', '48px'))
dwg.add(dwg.rect(insert=(0, 0), size=('100%', '32px'), fill='black'))

# 绘制时间轴，每12px一个小圆点
for i in range(0, int(total_length), 12): 
    pos_beat = i / 48 
    if pos_beat not in measure_positions:
        dwg.add(dwg.circle(center=(i, 12), r=0.4, fill='white'))

# 绘制小节线
for beat in measure_positions:
    pos = f"{beat * 48}px"
    dwg.add(dwg.line(start=(pos, 2.5), end=(pos, 21.5), stroke=svgwrite.rgb(100, 100, 100, '%'), stroke_width=1))

# 绘制每一拍的竖线
for beat in beat_positions:
    pos = f"{beat * 48}px"
    if beat not in measure_positions:
        dwg.add(dwg.line(start=(pos, 4.5), end=(pos, 7.5), stroke=svgwrite.rgb(100, 100, 100, '%'), stroke_width=0.4))
        dwg.add(dwg.line(start=(pos, 16.5), end=(pos, 19.5), stroke=svgwrite.rgb(100, 100, 100, '%'), stroke_width=0.4))

for beat in gray_beat_positions:
    pos = f"{beat * 48}px"
    if beat not in measure_positions:
        dwg.add(dwg.line(start=(pos, 4.5), end=(pos, 7.5), stroke=svgwrite.rgb(80, 80, 80, '%'), stroke_width=0.4))
        dwg.add(dwg.line(start=(pos, 16.5), end=(pos, 19.5), stroke=svgwrite.rgb(80, 80, 80, '%'), stroke_width=0.4))

# 绘制重拍竖线
for beat in sub_measure_positions:
    pos = beat * 48
    if beat not in measure_positions:
        dwg.add(dwg.line(start=(pos, 4), end=(pos, 8), stroke=svgwrite.rgb(100, 100, 100, '%'), stroke_width=0.8))
        dwg.add(dwg.line(start=(pos, 16), end=(pos, 20), stroke=svgwrite.rgb(100, 100, 100, '%'), stroke_width=0.8))

# 在图片最下方加上白底和黑线，并保存default.svg
dwg.add(dwg.rect(insert=(0, 24), size=(total_length, 8), fill='white'))
dwg.add(dwg.line(start=(0, 32.4), end=(total_length, 32.4), stroke='black', stroke_width=0.4))
dwg.save()
shutil.copyfile(svg_file_path, default_svg_file_path)











# 读取rhythm.txt文件中的内容
rhythm_file_path = os.path.join(os.path.dirname(__file__), 'charts', folder, f'rhythm_{chart}.txt')
with open(rhythm_file_path, 'r', encoding='utf-8') as file:
    note_values_str = eval(file.read())

# 归一化音符时值
note_values = []
adjusted_note_values = []
prev_value = note_values_str[0].rstrip('!')
for value in note_values_str:
    current_value = value
    marked = False
    if value.endswith('!'):
        current_value = value.rstrip('!')
        marked = True
    base_value = float(current_value.rstrip('.')) / 1.5 if current_value.endswith('.') else float(Fraction(current_value)) if current_value != "-" else 1.0
    prev_base_value = float(prev_value.rstrip('.')) / 1.5 if prev_value.endswith('.') else float(Fraction(prev_value)) if prev_value != "-" else 1.0
    note_values.append(base_value)
    if base_value < prev_base_value:
        processed_value = prev_value
    else:
        processed_value = current_value
    if processed_value == '-':
        processed_value = '1'
    if marked:
        processed_value += "!"
    adjusted_note_values.append(processed_value)
    prev_value = current_value

# 计算每个音符的位置
measures_passed_time = start / 1000 * (timing_info[0][1] / 60) / timing_info[0][2] * timing_info[0][4]
current_position = 768 + measures_passed_time * timing_info[0][2] * 48
note_positions = []
for value in note_values:
    note_positions.append(current_position)
    current_position += 48 * 4 / value

# 颜色函数
def get_color(value):
    color_map = {
        '2': 'darkblue',
        '3': '#006800',
        '4': 'darkblue',
        '8/3': 'darkblue',
        '5': '#5F0438',
        '6': '#006800',
        '7': '#492788',
        '8': 'red',
        '16/3': 'red',
        '9': '#396E72',
        '10': '#8F2874',
        '12': '#ff7700',
        '14': '#7C3ED3',
        '16': '#0080ff',
        '18': '#009D6F',
        '20': '#FD4294',
        '24': '#33ff00',
        '28': "#a159ff",
        '32': '#00ffff',
        '36': '#00ffb0',
        '40': "#FF77B2",
        '48': '#bbff77',
        '64': '#77ffff',
        '-': '#393939'
    }
    if value in color_map:
        return color_map[value]
    elif Fraction(value) > 2:
        return 'gray'
    else:
        return '#393939'

# 判断连音数函数
def tuplet_judge(m):
    n = 2 * m
    if n.is_integer():
        while n % 2 == 0:
            n //= 2
    elif m == 8/3 or m == 16/3:
        n = 2
    else:
        n = 1
    return int(n)

# 绘制音符
for pos, value, adjusted_value in zip(note_positions, note_values_str, adjusted_note_values):
    color = get_color(adjusted_value.rstrip('!').rstrip('.').rstrip('~'))
    
    if adjusted_value.strip('!').endswith('.') or ():  # 判断是否是附点音符
        if value.endswith('!'):  # 判断是否是标记的音符
            dwg.add(dwg.rect(insert=(pos - 4.6, 12 - 4.6), size=(9.2, 9.2), stroke='white', stroke_dasharray='1,1', stroke_width=0.5, transform='rotate(45, {0}, {1})'.format(pos, 12)))
            dwg.add(dwg.rect(insert=(pos - 4.1, 12 - 4.1), size=(8.2, 8.2), fill=color, stroke='black', stroke_width=0.5, transform='rotate(45, {0}, {1})'.format(pos, 12)))
        else:
            dwg.add(dwg.rect(insert=(pos - 4.6, 12 - 4.6), size=(9.2, 9.2), fill='white', stroke='white', stroke_width=0.5, transform='rotate(45, {0}, {1})'.format(pos, 12)))
            dwg.add(dwg.rect(insert=(pos - 4.1, 12 - 4.1), size=(8.2, 8.2), fill=color, stroke='black', stroke_width=0.5, transform='rotate(45, {0}, {1})'.format(pos, 12)))
    #elif adjusted_value.strip('!') == '64/5': # 对5:3跳拍的特殊适配
        #if value.endswith('!'):  # 判断是否是标记的音符
            #dwg.add(dwg.circle(center=(pos, 12), r=5.75, stroke='#00CC00', stroke_width=0.7, fill='black', stroke_dasharray='1.004,1.003'))
        #else:
            #dwg.add(dwg.circle(center=(pos, 12), r=5.75, stroke='#00CC00', stroke_width=0.7, fill='black'))
        #dwg.add(dwg.circle(center=(pos, 12), r=5, fill=color))
    else: # 不是附点音符
        if value.endswith('!'):  # 判断是否是标记的音符
            dwg.add(dwg.circle(center=(pos, 12), r=5.75, stroke='white', stroke_width=0.5, fill='black', stroke_dasharray='1.004,1.003'))
        else:
            dwg.add(dwg.circle(center=(pos, 12), r=5.75, stroke='white', stroke_width=0.5, fill='black'))
        dwg.add(dwg.circle(center=(pos, 12), r=5, fill=color))
    # 判断是否是连音符
    tuplet = tuplet_judge(float(Fraction(adjusted_value.rstrip('!').rstrip('.'))))
    if value.rstrip('!') != '-' and tuplet != 1:  
        dwg.add(dwg.text(str(tuplet), insert=(pos, 14.4), text_anchor='middle', fill='white', font_size='6.4px', font_family='Edwin', font_weight='bold', font_style='italic'))

# 标注音符时值，使用Exo字体，白底黑字并根据条件设置不同的粗细和颜色
previous_note_value = note_values_str[0]  # 初始化前一个音符的时值用于判断
if version:
    note_values_str = adjusted_note_values
for pos, value, adjusted_value in zip(note_positions, note_values_str, adjusted_note_values):
    font_weight = 'Exo Medium'
    fill_color = 'black'
    font_size = '5.7px'
    y_position = 30.05
    display_value = value.rstrip('!')
    font_style = 'normal'
    # 附点音符标红
    if value.rstrip('!').endswith('.'):
        font_weight = 'Exo Semibold'
        fill_color = '#dd1313'
        display_value = value.rstrip('!')
    # 标记的软音符使用斜体
    if value.endswith('!'):
        font_style='italic'
    # 时值比 24 分更快时缩小字体为0.8x
    if value.rstrip('!') != '-' and Fraction(adjusted_value.rstrip('.').rstrip('!')) >= 25 and adjusted_value != '32.':
        font_size = '4.8px'
        y_position = 29.85
    # 附点32 分特别缩小字体为0.9x
    if value.rstrip('!') == '32.' or value.rstrip('!') == '28.':
        font_size = '5.4px'
        y_position = 29.98
    # 判断分数，使用灰色字体
    if '/' in value:
        numerator, denominator = map(int, value.rstrip('!').rstrip('.').split('/'))
        fill_color = '#7f7f7f'
        # 当前一个音符的时值快于 16 分时，分子大于 16 或分子分母同时为两位数时在开头添加空格
        if float(Fraction(previous_note_value.rstrip('.').rstrip('!'))) >= 17:
            if numerator >= 17 or (numerator >= 10 and denominator >= 10):
                display_value = '\u3000' + value.rstrip('!')  # 使用全角空格
        # 分子大于 32 且前一个音符的时值快于 32 分时在开头添加两个空格
        if numerator >= 33 and float(Fraction(previous_note_value.rstrip('.').rstrip('!'))) >= 33:
            display_value = '\u3000\u3000' + value.rstrip('!')  # 使用全角空格
        # 分子大于 24 时，若分子大于等于 56 或前一个音符的时值快于 16 分时缩小字体
        if numerator >= 25:
            if numerator >= 56 or float(Fraction(previous_note_value.rstrip('.').rstrip('!'))) >= 17:
                font_size = '4.8px'
                y_position = 29.85
    # 如果是毫秒采音，保留三位有效数字，并使用灰色字体
    if '.' in value and value.rstrip('!').endswith('.') == False:
        if float(value) < 9.995:
            display_value = f"{float(value):.2f}"
        else:
            display_value = f"{float(value):.1f}"
        if float(value) < 1.4 or float(value) > 15:
            font_size = '5.4px'
            y_position = 29.98
        if float(value) > 18:
            font_size = '4.8px'
            y_position = 29.85
        if float(value) > 20:
            font_size = '4.2px'
            y_position = 29.72
        if 21.4<float(value) <22:
            display_value = f" {float(value):.1f}"
        if float(value) < 1:
            display_value = f"4/{4/float(value):.2f}"
        fill_color = '#7f7f7f'
    # 如果是伪毫秒采音且开启192分音分度表示，按照192分音的倍数表示
    if ('192/' in value or '96/' in value or '64/' in value or '48/' in value or '32/' in value) and a192 == 1:
        font_size = '5.2px'
        y_position = 29.75
        display_value = f"[{int(192 / Fraction(value))}]"
        if float(Fraction(previous_note_value.rstrip('.').rstrip('!'))) == 64:
            display_value = f"　[{int(192 / Fraction(value))}]"
        if float(Fraction(previous_note_value.rstrip('.').rstrip('!'))) == 192:
            display_value = f" 　[{int(192 / Fraction(value))}]"
        fill_color = '#7f7f7f'
    if a192 == 1:
        if value == "192":
            display_value = "192 　"
        if value == "64":
            display_value = "64　"
    # 连音符设置
    if value.rstrip('!') != '-':
        tuplet = tuplet_judge(float(Fraction(value.rstrip('!').rstrip('.'))))
        if tuplet != 1:
            font_weight = 'Exo Semibold'
            fill_color = '#7f7f7f'
        if tuplet == 3:
            fill_color = '#2020ff'
        if tuplet == 5:
            fill_color = '#8F2874'
        if tuplet == 7:
            fill_color = '#7C3ED3'
        if tuplet == 9:
            fill_color = '#396E72'

    # 更新前一个音符的时值
    previous_note_value = value
    
    dwg.add(dwg.text(display_value, insert=(pos, y_position), text_anchor='middle', fill=fill_color, font_family=font_weight, font_size=font_size, font_style=font_style))

# 保存SVG文件
dwg.save()

# 自动打开保存的SVG文件
# import webbrowser
# webbrowser.open(svg_file_path)
