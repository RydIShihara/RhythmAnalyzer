import json
import math
from rhythm_parser.render.media import FPS, WIDTH, HEIGHT, STRIP_CENTER, PREROLL, probe, video_stamp
import rhythm_parser.config as song_config
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from urllib.parse import quote

from rhythm_parser.render.segments import SEGMENT, RenderProcesses, join_parts, render_parts, worker_count
from rhythm_parser.runtime import check_cancelled, should_generate


def read_axes(directory, chart):
    config = song_config.read(directory)
    return {**json.loads(config.get(f'alignment_{chart}', '{}')),
            'topview_options': json.loads(config.get(f'topview_options_{chart}', '{}'))}


def write_axes(directory, chart, values):
    with song_config._write_lock:
        existing = read_axes(directory, chart)
        alignment = {key: values.get(key, existing[key]) if key in existing else values[key]
                     for key in ('rhythm','topview','preview') if key in values or key in existing}
        updates = {f'alignment_{chart}': json.dumps(alignment, separators=(',', ':'))}
        if 'topview_options' in values:
            updates[f'topview_options_{chart}'] = json.dumps(
                {'view_beats': values['topview_options'].get('view_beats',4)}, separators=(',', ':'))
        song_config.write(directory, updates)


def source_first_note(root, directory, chart, source):
    if source == 'maimai':
        from rhythm_parser.chart.timing import read_timing
        from rhythm_parser.chart.editing import layout, hydrate
        from rhythm_parser.config import Config
        document = read_timing(directory / f'timing_{chart}.txt')
        config = Config(root, directory.name, chart, source=source, offset=document.offset)
        timeline = document.timeline(config)
        entries, _ = hydrate(config, document, persist=False)
        return float(timeline.ms_at_beat(layout(config, document, entries, timeline)[0]))/1000
    if source == 'phi':
        from rhythm_parser.games.phigros.phi import read_phi
        from rhythm_parser.config import load_config, chart_config
        config = chart_config(load_config(root/'config.txt'), folder=directory.name, chart=chart, source=source)
        return float(read_phi(directory / f'{chart}p.phi', config.offset).notes[0].time_ms)/1000
    from rhythm_parser.render.topview.renderer import _parse_aff
    # Only timestamps are needed; do not require automatic base-BPM detection.
    path = (directory / f'{chart}.aff').resolve()
    stat = path.stat()
    stamp = (stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size, stat.st_ino)
    data = _parse_aff(str(path), stamp)
    return min(event['time'] for event in data['events']
               if event['kind'] != 'trace' and not data['groups'][event['group']]['noinput'])/1000


def frame_position(seconds):
    return list(divmod(max(0, math.floor(seconds*FPS+.5)), FPS))


def record_render(directory, chart, kind, options=None, *, source='arcaea'):
    from rhythm_parser.config import load_config, chart_config
    directory = Path(directory)
    config = chart_config(load_config(directory.parent.parent / 'config.txt'), folder=directory.name, chart=chart,
                          source=source)
    first = source_first_note(config.root, directory, chart, source)
    values = {kind: frame_position(first+PREROLL)}
    if kind == 'topview':
        values['topview_options'] = options or {}
    write_axes(directory, chart, values)


def source_path(directory, chart):
    path = directory / f'preview_{chart}.mp4'
    if not path.is_file():
        raise ValueError('谱面预览视频不存在，请重新选择')
    return path


def install_preview(source, destination, suffix, info=None):
    """Normalize external footage to constant 60fps H.264 MP4."""
    info = info if info is not None else probe(source)
    if suffix == '.mp4' and info['is_60fps']:
        if source != destination:
            source.replace(destination)
        return info
    temporary = destination.with_name(destination.stem + '.importing.mp4')
    try:
        result = subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-i', str(source),
                                 '-map', '0:v:0', '-map', '0:a?', '-vf', 'fps=60', '-fps_mode', 'cfr',
                                 '-c:v', 'libx264', '-preset', 'veryfast',
                                 '-crf', '18', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-movflags', '+faststart', str(temporary)],
                                capture_output=True, text=True, encoding='utf-8', errors='replace',
                                creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
        if result.returncode:
            raise ValueError('谱面预览转换 MP4 失败：'+result.stderr[-1200:])
        converted = probe(temporary)
        if not converted['is_60fps']:
            raise ValueError('谱面预览转换结果不是 60fps')
        temporary.replace(destination)
        if source != destination:
            source.unlink()
        return converted
    finally:
        temporary.unlink(missing_ok=True)


def preview_default_seconds(first, source):
    return first + (7 + 17 / FPS if source == 'arcaea' else 0)


def remember_preview(root, directory, chart, source):
    axes = read_axes(directory, chart)
    pair = axes.get('preview')
    if pair is None:
        pair = frame_position(preview_default_seconds(source_first_note(root,directory,chart,source),source))
        write_axes(directory, chart, {'preview': pair})
    return dict(seconds=pair[0],frame=pair[1],fps=FPS)


def composition_probe(path, snapshots):
    if snapshots is None:
        return probe(path)
    stamp = list(video_stamp(path))
    saved = snapshots.get(path.name)
    if saved and saved['stamp'] == stamp:
        return saved['info']
    info = probe(path)
    if list(video_stamp(path)) != stamp:
        raise ValueError('合成素材已变化，请刷新后重试')
    snapshots[path.name] = {'stamp': stamp, 'info': info}
    return info


def metadata(root, directory, chart, source, topview_options=None, *, snapshots=None):
    axes = read_axes(directory, chart)
    first = source_first_note(root, directory, chart, source)
    kinds = ['rhythm', 'topview'] if source == 'arcaea' else ['rhythm']
    media = {}
    for kind in kinds:
        path = directory / f'{"output" if kind == "rhythm" else "topview"}_{chart}.mp4'
        if not path.is_file():
            raise ValueError('请先渲染' + ('滚动节奏视频' if kind == 'rhythm' else '俯视视频'))
        media[kind] = dict(**composition_probe(path, snapshots), preroll=PREROLL,
                           url=f'/artifact?folder={quote(directory.name)}&chart={chart}&name={path.name}')
        if not media[kind]['is_60fps']:
            raise ValueError('内部视频必须为 60fps，请重新渲染：'+path.name)
        if kind not in axes:
            intro = media[kind]['preroll']
            if kind == 'rhythm':
                from rhythm_parser.chart.timing import read_timing
                from rhythm_parser.chart.timing import chart_first_note_beat
                from rhythm_parser.chart.timing import measure_origin
                from rhythm_parser.config import load_config
                from rhythm_parser.config import chart_config
                config = chart_config(load_config(root/'config.txt'), folder=directory.name, chart=chart, source=source)
                document = read_timing(directory/f'timing_{chart}.txt')
                event = document.display_timings()[0]
                intro = float((measure_origin(chart_first_note_beat(config, document))-1.139)*60/event[1]/event[4])
            axes[kind] = frame_position(first+intro)
    top = None
    if source == 'arcaea':
        from rhythm_parser.render.topview.renderer import scene
        topview_options = axes.get('topview_options', {}) or topview_options or {}
        topview_options = {'view_beats': topview_options.get('view_beats', 4)}
        data = scene(root, directory, chart, topview_options, prepare_geometry=False)
        top = dict(has_six=data['has_six'], scenecontrols=data['scenecontrols'],
                   layout=data['material']['layout'], width=media['topview']['width'], height=media['topview']['height'])
        background = data['background_color']
    else:
        background = '#000000'
    fixed = directory / f'preview_{chart}.mp4'
    preview = (dict(**composition_probe(fixed, snapshots),
                    url=f'/artifact?folder={quote(directory.name)}&chart={chart}&name={fixed.name}')
               if fixed.is_file() else None)
    anchors = {}
    for kind in ['rhythm', 'topview', 'preview']:
        pair = axes.get(kind, frame_position(preview_default_seconds(first,source)) if kind=='preview' else [0,0])
        seconds, frame = frame_position(pair[0]+pair[1]/FPS)
        anchors[kind] = dict(seconds=seconds, frame=frame, fps=FPS)
    return dict(media=media, topview=top, topview_options=topview_options or {}, first_note=first, background=background, preview=preview, anchors=anchors,
                width=WIDTH, height=HEIGHT, fps=FPS, strip_center=STRIP_CENTER)


def alignment(data, payload, video):
    media = dict(data['media'], preview=video)
    anchors = {}
    for kind, item in media.items():
        axis = payload.get('anchors', {}).get(kind, data['anchors'][kind])
        seconds, frame = float(axis['seconds']), float(axis['frame'])
        if (not all(math.isfinite(value) for value in (seconds, frame))
                or seconds < 0 or seconds != math.floor(seconds) or frame != math.floor(frame) or not 0 <= frame < FPS):
            raise ValueError('首音位置需填写非负整数秒和该秒内的帧号（从 0 开始）')
        anchors[kind] = seconds + frame/FPS
        if anchors[kind] >= item['duration']:
            raise ValueError(f'{kind} 首音位置超过视频时长')
    common_start = max(-value for value in anchors.values())
    common_end = min(item['duration']-anchors[kind] for kind, item in media.items())
    if common_end <= common_start:
        raise ValueError('对轴后没有可合成的共同时间区间')
    return dict(anchors=anchors, start=common_start, end=common_end, duration=common_end-common_start)


def validated_alignment(data, payload):
    video = data['preview']
    if video is None:
        raise ValueError('谱面预览视频不存在，请重新选择')
    if not video['is_60fps']:
        raise ValueError('谱面预览需要先转换为 60fps，请在合成面板点击转换')
    return alignment(data, payload, video)


def save_alignment(root, directory, chart, source, payload, data=None):
    data = data if data is not None else metadata(root, directory, chart, source, payload.get('topview_options'))
    timeline = validated_alignment(data, payload)
    values = {}
    if data['topview']:
        values['topview_options'] = data['topview_options']
    for kind in timeline['anchors']:
        axis = payload.get('anchors', {}).get(kind, data['anchors'][kind])
        values[kind] = [int(axis['seconds']), int(axis['frame'])]
    write_axes(directory, chart, values)
    return dict(timeline=timeline)


def control_expression(top, name, music_start, duration):
    expression = '0'
    controls = [control for control in top['scenecontrols']
                if control['type'] == name and control['time']/1000 < music_start+duration]
    prior = [index for index, control in enumerate(controls) if control['time']/1000 <= music_start]
    if prior:
        controls = controls[prior[-1]:]
    for control in controls:
        elapsed = f'(t+{music_start:.12g}-{control["time"]/1000:.12g})'
        value = (f'({control["from"]:.12g}+({control["target"]-control["from"]:.12g})*'
                 f'clip({elapsed}/{control["duration"]/1000:.12g},0,1))') if control['duration'] else str(control['target'])
        expression = f'if(gte(t+{music_start:.12g},{control["time"]/1000:.12g}),{value},{expression})'
    return expression


def encoding_command(data, timeline, directory, chart, path, output, *, audio=True, threads=None):
    """Decode each input once; use affine sampling only inside camera transitions."""
    import re
    duration = timeline['duration']
    frames = math.ceil(duration * FPS - 1e-7)
    top = data['topview']
    controls = [item for item in top['scenecontrols'] if item['type'] == 'enwidencamera'] if top else []
    music_start = (timeline['start'] + timeline['anchors']['topview']
                   - data['media']['topview']['preroll']) if top else 0
    cuts = {0, frames}
    for item in controls:
        for instant in (item['time'], item['time']+item['duration']):
            cuts.add(max(0, min(frames, math.ceil((instant/1000-music_start)*FPS-1e-7))))
    cuts = sorted(cuts)
    options = dict(audio=audio, threads=threads)
    if len(cuts) == 2:
        dynamic = any(item['duration'] > 0 and item['time']/1000 < music_start+duration
                      and (item['time']+item['duration'])/1000 > music_start for item in controls)
        return _encoding_command(data, timeline, directory, chart, path, output, dynamic=dynamic, **options)
    command = _encoding_command(data, timeline, directory, chart, path, output, dynamic=bool(top), **options)
    graph_index = command.index('-filter_complex')+1
    count = len(cuts)-1
    filters = [f'[{index}:v]split={count}'+''.join(f'[input_{index}_{part}]' for part in range(count))
               for index in range(3 if top else 2)]
    if audio:
        filters.append('[0:a]asetpts=PTS-STARTPTS[audio]')
    for part, (first, last) in enumerate(zip(cuts, cuts[1:])):
        local_start = music_start+first/FPS
        dynamic = any(item['duration'] > 0 and item['time']/1000 <= local_start+1e-8
                      and (item['time']+item['duration'])/1000 > local_start+1e-8 for item in controls)
        local = {**timeline, 'start': timeline['start']+first/FPS, 'duration': (last-first)/FPS}
        piece = _encoding_command(data, local, directory, chart, path, output, dynamic=dynamic, audio=False, threads=threads)
        graph = piece[piece.index('-filter_complex')+1]
        graph = re.sub(r'\[([^]]+)\]', lambda match: (
            f'[input_{match[1][0]}_{part}]trim=start_frame={first}:end_frame={last},'
            if match[1] in ('0:v', '1:v', '2:v') else f'[part_{part}_{match[1]}]'), graph)
        filters.append(graph)
        filters.append(f'[part_{part}_out]trim=end_frame={last-first},setpts=PTS-STARTPTS[segment_{part}]')
    filters.append(''.join(f'[segment_{part}]' for part in range(count))+f'concat=n={count}:v=1:a=0[out]')
    command[graph_index] = ';'.join(filters)
    return command


def _encoding_command(data, timeline, directory, chart, path, output, *, dynamic, audio=True, threads=None):
    """Build the media-only composition graph; no chart rendering or file writes."""
    rhythm = data['media']['rhythm']
    strip_h = round(WIDTH * rhythm['height'] / rhythm['width'])
    strip_top = round(STRIP_CENTER - strip_h/2)
    strip_bottom = strip_top + strip_h
    if strip_top <= 0 or strip_bottom > HEIGHT:
        raise ValueError('滚动节奏素材比例不适合当前拼接位置')
    duration, start = timeline['duration'], timeline['start']
    rhythm_seek = start + timeline['anchors']['rhythm']
    command = ['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y']
    inputs = [(directory / f'output_{chart}.mp4', rhythm_seek), (path, start+timeline['anchors']['preview'])]
    if data['topview']:
        inputs.append((directory / f'topview_{chart}.mp4', start+timeline['anchors']['topview']))
    for input_path, seek in inputs:
        if threads is not None:
            command += ['-threads', str(threads)]
        command += ['-ss', f'{max(0, seek):.12g}', '-t', f'{duration:.12g}', '-i', str(input_path)]

    def video_filters(info, size=None):
        result = ['setpts=PTS-STARTPTS']
        if size is not None and (info['width'], info['height']) != size:
            result.append(f'scale={size[0]}:{size[1]}')
        return ','.join(result)

    filters = [f'color=c={data["background"]}:s=1920x1080:r=60:d={duration:.12g}[base]',
               f'[0:v]{video_filters(rhythm, (WIDTH, strip_h))}[strip]']
    if audio:
        filters.append('[0:a]asetpts=PTS-STARTPTS[audio]')
    available = '1920'
    base = 'base'

    def subpixel_layer(input_index, info, size, zoom, offset_x, offset_y, name, region):
        pw, ph = max(region[0], size[0]+2), max(region[1], size[1]+2)
        import re
        def expression(value):
            return re.sub(r'\bt\b', '(on/60)', str(value))
        zoom, offset_x, offset_y = map(expression, (zoom, offset_x, offset_y))
        x0, y0 = f'(({offset_x})-({zoom}))', f'(({offset_y})-({zoom}))'
        return (f'[{input_index}:v]{video_filters(info, size)},format=rgba,'
                f'pad={pw}:{ph}:1:1:color=black@0,'
                f"perspective=sense=destination:eval=frame:x0='{x0}':y0='{y0}':"
                f"x1='{x0}+W*({zoom})':y1='{y0}':"
                f"x2='{x0}':y2='{y0}+H*({zoom})':"
                f"x3='{x0}+W*({zoom})':y3='{y0}+H*({zoom})',"
                f'crop={region[0]}:{region[1]}:0:0[{name}]')
    if data['topview']:
        top = data['topview']
        border, usable = top['layout']['track_border_pixels'], top['layout']['track_usable_width']
        border_ratio = (border['left']+border['right'])/usable
        four = top['width']*(.8 if top['has_six'] else 1)/(1+border_ratio)
        six = top['width']/(1.5+border_ratio)
        top_seek = start + timeline['anchors']['topview']
        camera = control_expression(top, 'enwidencamera', top_seek-data['media']['topview']['preroll'], duration)
        if not dynamic:
            from rhythm_parser.render.topview.geometry import state_at
            camera = format(state_at(top, (top_seek-data['media']['topview']['preroll'])*1000)['camera'], '.12g')
        tw = f'({four:.12g}+({six-four:.12g})*({camera}))'
        left = f'(({top["width"]}-({tw})+({tw})*{(border["left"]-border["right"])/usable:.12g})/2)'
        scaled_width = round(top['width'] * strip_top / top['height'] / 2)*2
        scale = scaled_width/top['width']
        right = f'(({left})+({tw})*(1+{border["right"]/usable:.12g}+({camera})/4))'
        full = f'(({tw})*(1+({camera})/2+{border_ratio:.12g}))'
        available = f'(1920-({full})*{scale:.12g})'
        if dynamic:
            anchor = max(0, WIDTH-scaled_width-2)
            filters += [subpixel_layer(2, data['media']['topview'], (scaled_width, strip_top),
                                       '1', f'1920-({right})*{scale:.12g}-{anchor}', '0', 'top', (WIDTH-anchor, strip_top)),
                        f'[base][top]overlay=x={anchor}:y=0:format=auto:eof_action=pass:repeatlast=0[topbase]']
        else:
            filters += [f'[2:v]{video_filters(data["media"]["topview"], (scaled_width, strip_top))}[top]',
                        f"[base][top]overlay=x='1920-({right})*{scale:.12g}':y=0:format=auto:eof_action=pass:repeatlast=0[topbase]"]
        base = 'topbase'
    if dynamic:
        preview = data['preview']
        preview_width = max(2, math.ceil(max(WIDTH-four*(1+border_ratio)*scale,
                                            WIDTH-six*(1.5+border_ratio)*scale)/2)*2)
        sh = max(2, round(preview_width*preview['height']/preview['width']/2)*2)
        zoom = f'(({available})/{preview_width})'
        filters += [subpixel_layer(1, preview, (preview_width, sh), zoom, '0',
                                   f'({strip_top}-{sh}*({zoom}))/2', 'chart', (preview_width, strip_top)),
                    f'[{base}][chart]overlay=x=0:y=0:format=auto:eof_action=pass:repeatlast=0[chartbase]']
    else:
        chart_scale = f"scale=w='max(2,trunc(({available})/2)*2)':h=-2" if data['topview'] else f'scale=w=-2:h={strip_top}'
        chart_x = '0' if data['topview'] else '(1920-overlay_w)/2'
        filters += [f'[1:v]{video_filters(data["preview"])},{chart_scale}[chart]',
                    f"[{base}][chart]overlay=x='{chart_x}':y='({strip_top}-overlay_h)/2':format=auto:eof_action=pass:repeatlast=0[chartbase]"]
    filters += [f'[chartbase][strip]overlay=x=0:y={strip_top}:eof_action=pass:repeatlast=0,'
                f'drawbox=x=0:y={strip_bottom}:w=iw:h={HEIGHT-strip_bottom}:color=black:t=fill,format=yuv420p[out]']
    filter_threads = threads or max(1, min(8, (os.cpu_count() or 2)//2))
    command += ['-filter_complex_threads', str(filter_threads), '-filter_complex', ';'.join(filters), '-map', '[out]',
                '-r', str(FPS), '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '18']
    if threads is not None:
        command += ['-threads:v', str(threads)]
    if audio:
        command += ['-map', '[audio]', '-t', str(duration), '-c:a', 'aac', '-b:a', '192k', '-movflags', '+faststart']
    else:
        command += ['-an', '-frames:v', str(math.ceil(duration * FPS - 1e-7)),
                    '-video_track_timescale', str(FPS * 1000)]
    command += ['-progress', 'pipe:1', '-nostats', str(output)]
    return command


def _encode_part(processes, command, frames, advance):
    received = 0
    with processes.start(command, stdout=subprocess.PIPE, text=True) as process:
        for line in process.stdout:
            if line.startswith('frame='):
                current = int(line.split('=', 1)[1])
                advance(current - received)
                received = current
        if process.wait() or received != frames:
            raise RuntimeError(f'视频分段 {Path(command[-1]).name} 合成失败（{received}/{frames} 帧）')


def render(config):
    payload = json.loads(os.environ.get('RHYTHM_COMPOSITION', '{}'))
    directory, chart = config.chart_dir, config.chart
    output = directory / f'final_{chart}.mp4'
    if not should_generate(output, 'video'):
        return
    source = config.game
    prepared = json.loads(os.environ.get('RHYTHM_COMPOSITION_PROBES', 'null'))
    data = metadata(config.root, directory, chart, source, payload.get('topview_options'), snapshots=prepared)
    if prepared is None:
        timeline = save_alignment(config.root, directory, chart, source, payload, data)['timeline']
    else:
        timeline = validated_alignment(data, payload)
    frames = math.ceil(timeline['duration'] * FPS - 1e-7)
    starts = range(0, frames, SEGMENT)
    cpus = os.cpu_count() or 1
    workers = worker_count(cpus, len(starts), config.render_workers)
    threads = min(8, max(1, cpus // workers))
    path = source_path(directory, chart)
    processes = RenderProcesses()
    print(f'并行合成：{len(starts)} 段，每段最多 15 秒，{workers} 路并发', flush=True)
    with TemporaryDirectory(prefix='.compose-', dir=directory) as temporary:
        folder = Path(temporary).resolve()
        parts = [folder / f'part-{index}.mp4' for index in range(len(starts))]
        def jobs():
            for start, part in zip(starts, parts):
                count = min(SEGMENT, frames - start)
                local = {**timeline, 'start': timeline['start'] + start / FPS, 'duration': count / FPS}
                command = encoding_command(data, local, directory, chart, path, part, audio=False, threads=threads)
                yield command, count

        render_parts(processes, jobs(), _encode_part, workers=workers, frames=frames, label='合成视频')
        seek = max(0, timeline['start'] + timeline['anchors']['rhythm'])
        audio_input = ['-ss', f'{seek:.12g}', '-t', f"{timeline['duration']:.12g}",
                       '-i', str(directory / f'output_{chart}.mp4')]
        result = folder / 'joined.mp4'
        join_parts(processes, parts, result, name=output.name, audio_input=audio_input,
                   audio_filter='asetpts=PTS-STARTPTS')
        check_cancelled()
        result.replace(output)
    print(f'最终视频已保存：{output}', flush=True)
