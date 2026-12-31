import json

from rhythm_parser.chart.timing import TimingIndex, read_timing
from rhythm_parser.chart.rhythm import merge_hidden
from rhythm_parser.render.audio import build_arcaea_audio, build_phi_audio
from rhythm_parser.chart.editing import hydrate, layout
from rhythm_parser.runtime import should_generate
from rhythm_parser.render.media import (FPS, WIDTH, PREROLL, RHYTHM_HEIGHT,
                                        RENDERER_VERSION, audio_duration,
                                        audio_source_signature)
from rhythm_parser.render.strip import build_strip
from rhythm_parser.render import canvas


def write_render_record(directory, chart, version, audio_signature, display_signature=None):
    """Record the direct-render inputs of a finished video.

    The old SVG roots carried the layout version, render version and
    audio signature as XML attributes; this per-chart record keeps those
    settings from silently validating an existing video. It goes through the
    chart config's locked write entry, so other charts and unrelated keys in
    config.txt are preserved.
    """
    from rhythm_parser.config import write as write_config
    record = {'renderer': RENDERER_VERSION, 'version': int(version),
              'audio': audio_signature, 'display': display_signature}
    write_config(directory, {f'rhythm_render_{chart}': json.dumps(record, separators=(',', ':'))})


def prepare_video(config):
    from rhythm_parser.render.composition import record_render
    chart = config.chart
    output = config.video_path
    if not should_generate(output, 'video'):
        print(f'沿用已有节奏视频: {output}', flush=True)
        return None
    # 记录开始渲染时实际使用的参数；完成时写入 rhythm_render 记录，
    # 不在完成时重新读取配置冒充已使用的参数。
    render_version = int(config.version)
    timing_document = read_timing(config.timing_path)
    timeline = TimingIndex(timing_document.display_timings())
    entries, _ = hydrate(config, timing_document)
    entry_beats = layout(config, timing_document, entries, timeline)
    audio_path = config.note_audio_path
    if should_generate(audio_path, 'audio'):
        (build_phi_audio if config.is_phi else build_arcaea_audio)(config)

    audio_paths = (audio_path, *(config.chart_dir / f'base.{ext}' for ext in ('ogg', 'mp3', 'wav')))
    audio_duration_seconds = audio_duration(audio_path)
    audio_ends = [audio_duration_seconds * 1000]
    audio_ends += [audio_duration(path) * 1000 for path in audio_paths[1:] if path.is_file()]
    audio_end_ms = max(audio_ends) + 2000 if audio_ends else None
    render_audio_signature = audio_source_signature(audio_paths)
    notes = [dict(index=i, source_id=row.get('source_id'), value=row['value'].rstrip('!'), dashed=row['value'].endswith('!'),
                  selected=row.get('visible', True))
             for i, row in enumerate(merge_hidden(entries)) if not row.get('sentinel')]
    data = build_strip(config, timing_document, notes, timeline=timeline,
                       entry_beats=entry_beats, audio_end_ms=audio_end_ms, viewport_width=WIDTH // 6)
    data['options'] = dict(width=WIDTH, height=RHYTHM_HEIGHT)
    total_frames = int((audio_duration_seconds + PREROLL + 2) * FPS)
    from rhythm_parser.workbench.note_display import signature as display_signature
    display = display_signature(config)

    def record():
        record_render(config.chart_dir, chart, 'rhythm')
        write_render_record(config.chart_dir, chart, render_version, render_audio_signature, display)

    return canvas.Render(data, total_frames, output, audio_path, record)


def render_video(config):
    canvas.encode(config.root, [prepare_video(config)], config.render_workers)
    return config.video_path
