import json


def plan(source, stage):
    if source not in ('arcaea', 'phi'):
        raise ValueError('未知谱面类型')
    actions = {
        'compose': [('合成最终视频', 'compose')],
        'topview': [('直接渲染俯视视频', 'topview')],
        'prepare': [('处理谱面', 'prepare')],
        'analyze': [('分析时值', 'analyze')],
        'svg': [('绘制节奏图', 'svg')],
        'video': ([('4.1 合成 Phi 打击音', 'audio'), ('4.2 合成节奏视频', 'video')] if source == 'phi' else
                  [('4.1 合成 Arcaea 打击音', 'audio'), ('4.2 合成节奏视频', 'video'), ('4.3 合成俯视视频', 'topview')]),
    }
    if stage not in actions:
        raise ValueError('未知操作')
    return actions[stage]


from rhythm_parser.config import read, write
from rhythm_parser.files import file_transaction
from rhythm_parser.runtime import should_generate


def execute_action(config, action, env):
    if action in ('prepare', 'rebuild_source'):
        from rhythm_parser.games.phigros import phi
        from rhythm_parser.games.arcaea import aff
        target = config.processed_path
        prepare = phi.prepare if config.is_phi else aff.prepare
        if action == 'prepare':
            if should_generate(target, 'prepare'):
                prepare(config)
        else:
            from rhythm_parser.chart.analysis import analyze_phi, analyze_arcaea
            key = f'source_references_{config.chart}'
            original = read(config.chart_dir).get(key) if config.is_phi else None
            try:
                with file_transaction([target, config.rhythm_path, config.timing_path]):
                    if config.is_phi:
                        phi.prepare(config)
                        analyze_phi(config)
                    else:
                        aff.prepare(config, mode='reset')
                        analyze_arcaea(config)
            except BaseException:
                if config.is_phi:
                    write(config.chart_dir, {key: original})
                raise
    elif action == 'analyze':
        from rhythm_parser.chart.analysis import analyze_phi, analyze_arcaea
        if should_generate(config.rhythm_path, 'analyze'):
            (analyze_phi if config.is_phi else analyze_arcaea)(config)
    elif action == 'svg':
        from rhythm_parser.render.svg import render_chart
        render_chart(config)
    elif action == 'audio':
        from rhythm_parser.render.audio import build_phi_audio, build_arcaea_audio
        if should_generate(config.note_audio_path, 'audio'):
            (build_phi_audio if config.is_phi else build_arcaea_audio)(config)
    elif action == 'video':
        from rhythm_parser.render.video import render_video
        render_video(config)
    elif action == 'topview':
        from rhythm_parser.render.topview.renderer import render_video
        render_video(config.root, config.chart_dir, config.chart, json.loads(env.get('RHYTHM_TOPVIEW', '{}')))
    elif action == 'compose':
        from rhythm_parser.render.composition import render
        render(config)
