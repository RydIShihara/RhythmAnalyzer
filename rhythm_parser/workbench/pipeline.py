import json

from rhythm_parser.config import SOURCES, read, write
from rhythm_parser.files import file_transaction
from rhythm_parser.runtime import should_generate


def plan(source, stage):
    if source not in SOURCES:
        raise ValueError('未知谱面类型')
    if stage == 'topview' and source != 'arcaea':
        raise ValueError('俯视渲染只支持 Arcaea AFF')
    game = {'arcaea': 'Arcaea', 'phi': 'Phi', 'maimai': '舞萌'}[source]
    actions = {
        'compose': [('合成最终视频', 'compose')],
        'topview': [('直接渲染俯视视频', 'topview')],
        'prepare': [('处理谱面', 'prepare')],
        'analyze': [('分析时值', 'analyze')],
        'video': [(f'3.1 合成 {game} 打击音', 'audio'),
                  ('3.2 渲染节奏与俯视视频' if source == 'arcaea' else '3.2 合成节奏视频', 'video')],
    }
    if stage not in actions:
        raise ValueError('未知操作')
    return actions[stage]


def chart_handlers(game):
    from rhythm_parser.chart.analysis import analyze_arcaea, analyze_phi, analyze_maimai
    if game == 'maimai':
        from rhythm_parser.games.maimai.mai import prepare
        return prepare, analyze_maimai
    if game == 'phi':
        from rhythm_parser.games.phigros.phi import prepare
        return prepare, analyze_phi
    from rhythm_parser.games.arcaea.aff import prepare
    return prepare, analyze_arcaea


def execute_action(config, action, env):
    if action in ('prepare', 'rebuild_source', 'analyze'):
        prepare, analyze = chart_handlers(config.game)
        target = config.processed_path
        if action == 'prepare':
            if should_generate(target, 'prepare'):
                prepare(config)
        elif action == 'analyze':
            if should_generate(config.rhythm_path, 'analyze'):
                analyze(config)
        else:
            key = f'source_references_{config.chart}'
            original = read(config.chart_dir).get(key)
            try:
                with file_transaction([target, config.rhythm_path, config.timing_path]):
                    if config.game == 'arcaea':
                        prepare(config, mode='reset')
                    else:
                        prepare(config)
                    analyze(config)
            except BaseException:
                if read(config.chart_dir).get(key) != original:
                    write(config.chart_dir, {key: original})
                raise
    elif action == 'audio':
        from rhythm_parser.render.audio import build_audio
        if should_generate(config.note_audio_path, 'audio'):
            build_audio(config)
    elif action in ('video', 'topview'):
        from rhythm_parser.render import canvas, video
        videos = []
        if action == 'video':
            videos.append(video.prepare_video(config))
        if config.game == 'arcaea':
            from rhythm_parser.render.topview.renderer import prepare_video
            options = json.loads(env.get('RHYTHM_TOPVIEW', '{}'))
            videos.append(prepare_video(config.root, config.chart_dir, config.chart, options))
        canvas.encode(config.root, videos, config.render_workers)
    elif action == 'compose':
        from rhythm_parser.render.composition import render
        render(config)
