import re
import os
from fractions import Fraction

# 读取配置文件
config_file = os.path.join(os.path.dirname(__file__), 'config.txt')
with open(config_file, 'r', encoding='utf-8') as file:
    config_lines = file.readlines()
for line in config_lines:
    if line.startswith('folder='):
        folder = os.path.join(os.path.dirname(__file__), 'charts', f'{line.strip().split('=')[1].strip()}')
    if line.startswith('chart='):
        chart = int(line.strip().split('=')[1].strip())
if folder is None:
    raise ValueError("Folder name not found in config file.")

# 设置文件路径
timing_file_path = os.path.join(folder, f'timing_{chart}.txt')
rhythm_file_path = os.path.join(folder, f'rhythm_{chart}.txt')
if chart == 2:
    aff_file_path = os.path.join(folder, '0.aff')
if chart == 3 or chart == 4:
    aff_file_path = os.path.join(folder, '1.aff')

# 解析timing
with open(timing_file_path, 'r', encoding='utf-8') as file:
    timing_lines = file.readlines()
    timingchange = True
    if "start" not in file.read():
        timingchange = False
timing_info = []
for line in timing_lines:
    if line.startswith('timing('):
        parts = line.strip().strip('timing()').strip(');').split(',')
        timestamp = int(parts[0])
        bpm = float(parts[1])
        beats_per_measure = Fraction(parts[2])
        if len(parts) > 3:
            note_value_per_beat = Fraction(parts[3])
        elif beats_per_measure.denominator == 4:
            note_value_per_beat = 16
        elif beats_per_measure.denominator == 2:
            note_value_per_beat = 8
        else:
            note_value_per_beat = 4
        if len(parts) > 4:
            speed = Fraction(parts[4])
        elif bpm >= 256 and timingchange == True:
            speed = 1/2
        else:
            speed = 1
        timing_info.append((timestamp, bpm, beats_per_measure, note_value_per_beat, speed))
timing_info = sorted(timing_info)
def display_timing_info():
    print("\n当前timing信息:")
    for i in range(len(timing_info)):
        delta_beats = (timing_info[i + 1][0] - timing_info[i][0]) / 1000 * timing_info[i][1] / 60 * timing_info[i][4] if i + 1 < len(timing_info) else 0
        print(f"Timing {i}: ({timing_info[i][0]}, {timing_info[i][1]}, {str(timing_info[i][2])}, {str(timing_info[i][3])}, {str(timing_info[i][4])}) [{round(delta_beats,2)}]")




display_timing_info()




"""def parse_fraction_input(value_str, default_value):
    # 解析分数输入，~表示使用默认值
    if value_str.strip() == '~':
        return default_value
    try:
        # 尝试解析为分数
        if '/' in value_str:
            return Fraction(value_str)
        else:
            return Fraction(float(value_str))
    except:
        print(f"警告: 无法解析 '{value_str}'，使用默认值 {default_value}")
        return default_value

def modify_timing_interactive():
    display_timing_info()
    
    while True:
        print("\n输入timing编号及各参数，以空格间隔，~代表沿用原值")
        print("输入 'add 各参数' 添加新的timing点")
        print("输入 'del 编号' 删除timing点")
        print("输入 'exit' 结束修改")
        
        user_input = input("请输入指令: ").strip()
        
        if user_input.lower() == 'exit':
            break

        if user_input.lower() == 'add ':
            try:
                parts = user_input.strip("add ").split()
                timing_info.append((parts[0], parts[1], parts[2], parts[3] if len(parts) > 3 else Fraction(4), parts[4] if len(parts) > 4 else Fraction(1)))
                timing_info.sort(key=lambda x: x[0])
                print("已添加新的timing点")
                display_timing_info()
            except Exception as e:
                print(f"添加失败: {e}")
            continue
            
        if user_input.startswith('del '):
            try:
                idx = int(user_input[4:].strip())
                if 0 <= idx < len(timing_info):
                    timing_info.pop(idx)
                    print(f"已删除timing点 {idx}")
                    display_timing_info()
                else:
                    print(f"无效的编号: {idx}")
            except Exception as e:
                print(f"删除失败: {e}")
            continue
        
        # 解析修改指令
        try:
            parts = user_input.split()
            if len(parts) <= 4:
                print("错误: 需要6个参数")
                continue
                
            idx = int(parts[0])
            if idx < 0 or idx >= len(timing_info):
                print(f"错误: timing编号 {idx} 无效")
                continue
                
            # 获取当前值
            current = timing_info[idx]
            
            # 解析新值
            timestamp = int(parts[1]) if parts[1] != '~' else current[0]
            bpm = float(parts[2]) if parts[2] != '~' else current[1]
            beats_per_measure = parse_fraction_input(parts[3], current[2])
            note_value_per_beat = parse_fraction_input(parts[4], current[3]) if len(parts) > 4 else Fraction(4)
            speed = parse_fraction_input(parts[5], current[4]) if len(parts) > 5 else Fraction(1)
            
            # 更新timing_info
            timing_info[idx] = (timestamp, bpm, beats_per_measure, note_value_per_beat, speed)
            
            # 重新排序（因为时间戳可能改变）
            timing_info.sort(key=lambda x: x[0])
            
            print(f"已更新timing点 {idx}")
            display_timing_info()
            
        except Exception as e:
            print(f"指令解析错误: {e}")
            print("请检查输入格式")

# 调用交互式修改函数
print("=" * 60)
print("进入timing编辑模式")
print("=" * 60)
modify_timing_interactive()
print("结束timing编辑")
"""









# 解析音符时间（tap, hold, arc, arctap）
with open(aff_file_path, 'r', encoding='utf-8') as file:
    lines = file.readlines()
note_times = []
offset = 0
for line in lines:
    # 匹配offset
    offset_match = re.search(r"AudioOffset:([-]?\d+)", line)
    if offset_match:
        offset = int(offset_match.group(1))
    # 匹配tap音符
    tap_match = re.search(r"\((\d+),\d+\);", line)
    if tap_match:
        start_time = int(tap_match.group(1))
        note_times.append([start_time, False])  # False表示不是标记的音符
    # 匹配hold音符
    hold_match = re.search(r"hold\((\d+),\d+,\d+\);", line)
    if hold_match:
        start_time = int(hold_match.group(1))
        note_times.append([start_time, False])
    # 匹配arc音符
    arc_match = re.search(r"arc\((\d+),.*?,.*?,.*?,.*?,.*?,.*?,(\d),.*?,false(?:,.*?)?\);", line)
    if arc_match:
        start_time = int(arc_match.group(1))
        is_marked = arc_match.group(2) == '2'  # 绿蛇为标记的音符
        note_times.append([start_time, is_marked])
    # 匹配arctap音符
    arctap_matches = re.findall(r"arctap\((\d+)\)", line)
    for start_time_str in arctap_matches:
        start_time = int(start_time_str)
        note_times.append([start_time, False])
note_times = sorted(note_times)

# 使分音单位为指定数值
def processed_fraction(decimal_number):
    best_note_value = None
    best_error = float('inf')
    denominators = [56, 64, 72, 80, 96]
    
    for denominator in denominators:
        numerator = round(decimal_number * denominator)
        candidate_fraction = Fraction(numerator, denominator)
        difference = abs(decimal_number - float(candidate_fraction))
        if difference < best_error:
            best_error = difference
            best_note_value = candidate_fraction
    return 1 / best_note_value

# 计算音符时值
note_value = []
filtered_timings = [(t[0], t[1] * t[4]) for t in timing_info]  # 只保留时间戳和BPM
unique_note_times = [note_times[0]]
for i in range(1, len(note_times)):
    if note_times[i][0] - unique_note_times[-1][0] > 5: # 相差5毫秒以内当成多押
        unique_note_times.append(note_times[i])

for i in range(1, len(unique_note_times)):
    current_time = unique_note_times[i][0]
    previous_time = unique_note_times[i - 1][0]
    duration = 0
    for j in range(len(filtered_timings)):
        bpm = filtered_timings[j][1]
        start_time = filtered_timings[j][0]
        end_time = filtered_timings[j + 1][0] if j + 1 < len(filtered_timings) else current_time
        if previous_time >= end_time:
            continue
        if previous_time >= start_time:
            start_time = previous_time
        if end_time > current_time:
            end_time = current_time
        if start_time >= current_time:
            break
        interval_ms = end_time - start_time
        full_note_duration = 240000 / bpm
        duration += interval_ms / full_note_duration
    # 根据持续时间判断音符时值
    duration = processed_fraction(duration)
    is_marked = unique_note_times[i-1][1]
    if duration >= 1/256:
        if duration.denominator == 1:
            display = str(duration.numerator)
        elif duration.denominator == 3 and duration.numerator > 2 and duration.numerator % 2 == 0:
            dotted_value = duration * Fraction(3, 2)
            display = f"{dotted_value.numerator}."
        else:
            display = f"{duration.numerator}/{duration.denominator}"
        if is_marked:
            note_value.append(display + "!")    # 标记的音符在最后加感叹号标记
        else:
            note_value.append(display)
    else:
        continue
if unique_note_times[len(unique_note_times) - 1][1]:
    note_value.append("-!")
else:
    note_value.append("-")
note_value_str = str(note_value).replace("'", '"')

# 打印结果并将其写入文件
print(note_value_str)
with open(rhythm_file_path, 'w', encoding='utf-8') as output_file:
    output_file.write(note_value_str)

# 将开始时间和每拍时值写入timing.txt文件的开头
first_note_time = note_times[0][0]
with open(timing_file_path, 'r+', encoding='utf-8') as file:
    content = ""
    file.seek(0, 0)
    content = f"offset={offset}\nstart={first_note_time}\n"
    print(f"Offset: {offset}")
    print(f"Start time: {first_note_time}")
    for i in range(len(timing_info)):
        if timing_info[i][4] == 1:
            content += f"timing({timing_info[i][0]},{timing_info[i][1]},{str(timing_info[i][2])},{str(timing_info[i][3])});\n"
        else:
            content += f"timing({timing_info[i][0]},{timing_info[i][1]},{str(timing_info[i][2])},{str(timing_info[i][3])},{str(timing_info[i][4])});\n"
    file.seek(0) 
    file.write(content.replace('.00,','').replace(',4);',');'))
    file.truncate() 
