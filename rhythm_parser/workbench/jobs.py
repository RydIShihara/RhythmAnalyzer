import json
import os
import secrets
import subprocess
import threading
import time
import multiprocessing
import queue
import traceback
import sys
from collections import deque
from itertools import islice
from pathlib import Path
from rhythm_parser.config import load_config, resolve_audio_offset, chart_config, chart_paths, validate_chart
from rhythm_parser.files import chart_directory
from rhythm_parser.chart.timing import read_timing, format_fraction, chart_first_note_beat
from tqdm import tqdm as TerminalProgress
from types import SimpleNamespace
from rhythm_parser.runtime import set_task_context
from rhythm_parser.workbench.pipeline import plan

"""Web task dispatch, progress and overwrite decisions."""

ROOT = Path(__file__).resolve().parents[2]
_events = _answers = None

def should_generate(paths, kind='output'):
    paths = [paths] if isinstance(paths, (str, Path)) else paths
    if not all(Path(path).exists() for path in paths):
        return True
    if kind == 'audio' and os.environ.get('RHYTHM_SKIP_AUDIO'):
        return False
    if _events is None:
        return True
    if kind in ('prepare', 'analyze') and os.environ.get('RHYTHM_REBUILD') != '1':
        return False
    if kind not in ('audio', 'video', 'topview', 'prepare', 'analyze'):
        return os.environ.get('RHYTHM_REBUILD') == '1'
    for path in paths:
        _events.put(('overwrite', dict(kind=kind, files=[str(path)])))
        decision = _answers.get()
        if decision == 'skip':
            return False
        if decision != 'overwrite':
            raise RuntimeError('Task cancelled')
    return True

class tqdm(TerminalProgress):
    _first_progress = None

    def display(self, msg=None, pos=None):
        if _events is None:
            return
        elapsed = max(0, time.time() - getattr(self, 'start_t', time.time()))
        # Exclude process startup and wait for a throughput sample.
        rate = 0
        if self.n > 0:
            if self._first_progress is None:
                self._first_progress = (time.monotonic(), self.n)
            started, initial_count = self._first_progress
            sample_time = time.monotonic() - started
            if sample_time >= 2:
                rate = (self.n - initial_count) / sample_time
        _events.put(('progress', dict(label=self.desc, current=self.n, total=self.total,
            elapsed=elapsed, rate=rate, remaining=(self.total-self.n)/rate if self.total and rate > 0 else None)))

class _Log:
    def write(self, text):
        for line in text.splitlines():
            if line.strip():
                _events.put(('log', line))
    def flush(self):
        pass

def _worker(root, action, env, events, answers, cancel_event):
    global _events, _answers
    _events, _answers = events, answers
    set_task_context(SimpleNamespace(output=should_generate, progress=tqdm, cancel_event=cancel_event,
                                    report=lambda value: events.put(('progress', value))))
    os.environ.update(env)
    sys.stdout = sys.stderr = _Log()
    try:
        config = load_config(Path(root)/'config.txt')
        config = chart_config(config, folder=config.folder, chart=config.chart, source=config.source)
        set_task_context(SimpleNamespace(output=should_generate, progress=tqdm, config=config,
                                        cancel_event=cancel_event,
                                        report=lambda value: events.put(('progress', value))))
        from rhythm_parser.workbench.pipeline import execute_action
        from rhythm_parser.runtime import check_cancelled
        check_cancelled()
        execute_action(config, action, env)
        events.put(('done', True))
    except BaseException:
        events.put(('error', traceback.format_exc()))
        raise SystemExit(1)

def selection(root, payload):
    folder = str(payload.get('folder', ''))
    directory = chart_directory(root, folder)
    chart = int(payload.get('chart', 3))
    validate_chart(directory, chart, payload.get('source'))
    return directory, chart

def settings(payload, root=ROOT):
    result = {}
    for key, convert, default in [('volume', float, 0.7),
                                  ('version', int, 0), ('longchart', int, 0)]:
        result[key] = convert(payload.get(key, default))
    offset = payload.get('offset',0)
    directory = chart_directory(root,payload['folder']) if ':' in str(offset) and payload.get('folder') else None
    timing_path = directory / f"timing_{int(payload.get('chart',3))}.txt" if directory else None
    result['offset'] = resolve_audio_offset(offset,timing_path=timing_path,text=payload.get('text'))
    if not 0 < result['volume'] <= 2:
        raise ValueError('音乐音量必须大于 0 且不超过 2')
    if any(result[key] not in (0, 1) for key in ('version', 'longchart')):
        raise ValueError('开关配置必须为 0 或 1')
    return result

class Jobs:
    def __init__(self, root):
        self.root = root
        self.lock = threading.RLock()
        self.confirmation = threading.Condition(self.lock)
        self.pending_overwrite = None
        self.overwrite_decision = None
        self.overwrite_deadline = 0
        self.process = None
        self.cancel_event = None
        self.action = None
        self.active_uploads = 0
        self.cancelled = False
        self.log_cursor = 0
        self.state = {'status': 'idle', 'step': '', 'completed': 0, 'total': 0, 'progress': None, 'logs': deque(maxlen=2500)}

    def snapshot(self, log_cursor=None):
        with self.lock:
            pending = ({**self.pending_overwrite, 'seconds_remaining': (max(0, self.overwrite_deadline - time.monotonic()) if self.overwrite_deadline is not None else None)}
                       if self.pending_overwrite else None)
            first = self.log_cursor - len(self.state['logs'])
            reset = log_cursor is None or not first <= log_cursor <= self.log_cursor
            offset = 0 if reset else log_cursor - first
            logs = list(islice(self.state['logs'], offset, None)) if offset < len(self.state['logs']) else []
            return {**self.state, 'logs': logs, 'overwrite': pending,
                    'log_cursor': self.log_cursor, 'log_start': first, 'log_reset': reset}

    def request_overwrite(self, payload):
        with self.confirmation:
            self.pending_overwrite = dict(id=secrets.token_hex(12), kind=payload['kind'],
                                          files=[Path(name).name for name in payload['files']])
            manual = payload['kind'] in ('prepare', 'analyze')
            self.overwrite_deadline = None if manual else time.monotonic() + 10
            self.overwrite_decision = None
            self.log(('已有编辑，等待手动确认覆盖：' if manual else '已有文件，等待逐项确认（10 秒后自动覆盖）：') + '、'.join(self.pending_overwrite['files']))
            while not self.cancelled and self.overwrite_decision is None:
                remaining = self.overwrite_deadline - time.monotonic() if self.overwrite_deadline is not None else None
                if remaining is not None and remaining <= 0:
                    break
                self.confirmation.wait(remaining)
            decision = 'cancel' if self.cancelled else self.overwrite_decision or 'overwrite'
            automatic = self.overwrite_decision is None and not self.cancelled
            self.log(('倒计时结束，自动确认覆盖' if automatic else {'overwrite': '已确认覆盖', 'skip': '保留已有文件', 'cancel': '已停止任务'}[decision])
                     + '：' + '、'.join(self.pending_overwrite['files']))
            self.pending_overwrite = None
            return decision

    def answer_overwrite(self, request_id, choice):
        if choice not in ('overwrite', 'skip', 'cancel'):
            raise ValueError('未知覆盖选项')
        with self.confirmation:
            if (not self.pending_overwrite or self.pending_overwrite['id'] != request_id
                    or self.overwrite_decision is not None
                    or (self.overwrite_deadline is not None and time.monotonic() >= self.overwrite_deadline)):
                return False
            self.overwrite_decision = choice
            self.confirmation.notify_all()
            if choice == 'cancel':
                self.cancel()
        return True

    def log(self, message):
        with self.lock:
            if not message.strip():
                return
            self.state['logs'].append(message.rstrip())
            self.log_cursor += 1

    def start(self, payload):
        directory, chart = selection(self.root, payload)
        source = payload.get('source', 'arcaea')
        stage = payload.get('stage')
        steps = plan(source, stage)
        if stage == 'compose':
            from rhythm_parser.render.composition import metadata, save_alignment
            composition = payload.get('composition', {})
            with self.lock:
                if self.state['status'] == 'running':
                    raise ValueError('已有任务运行中，请等待完成或先停止')
                probes = {}
                data = metadata(self.root, directory, chart, source, composition.get('topview_options'), snapshots=probes)
                save_alignment(self.root, directory, chart, source, composition, data)
                self.cancelled = False
                self.log_cursor += 1
                self.state = dict(status='running', stage=stage, step='准备合成最终视频', completed=0, total=1,
                                  folder=directory.name, chart=chart, source=source, progress=None, logs=deque(maxlen=2500))
                threading.Thread(target=self.run, args=(steps, dict(folder=directory.name, chart=chart, source=source), True,
                                                       {'RHYTHM_COMPOSITION': json.dumps(composition),
                                                        'RHYTHM_COMPOSITION_PROBES': json.dumps(probes)}), daemon=True).start()
            return
        if stage == 'topview':
            from rhythm_parser.render.topview.renderer import options
            if source != 'arcaea':
                raise ValueError('俯视渲染只支持 Arcaea AFF')
            topview_options = options(payload)
            if not (directory / f'{chart}.aff').is_file():
                raise ValueError('没有找到对应的原始 AFF')
            with self.lock:
                if self.state['status'] == 'running':
                    raise ValueError('已有任务运行中，请等待完成或先停止')
                self.cancelled = False
                self.log_cursor += 1
                self.state = dict(status='running', stage=stage, step='准备俯视渲染', completed=0, total=1,
                                  folder=directory.name, chart=chart, source=source, progress=None, logs=deque(maxlen=2500))
                threading.Thread(target=self.run, args=(steps, {'folder': directory.name, 'chart': chart, 'source': source}, True,
                                                       {'RHYTHM_TOPVIEW': json.dumps(topview_options)}), daemon=True).start()
            return
        overrides = {**settings(payload, self.root), 'folder': directory.name, 'chart': chart, 'source': source}
        extra_env = {}
        processed = chart_paths(directory, chart, source)[1]
        if stage == 'prepare':
            prepare_mode = payload.get('prepare_mode')
            modes = (None, 'reset', 'rebuild', 'refilter') if source == 'arcaea' else (None, 'reset', 'rebuild')
            if prepare_mode not in modes:
                raise ValueError('预处理覆盖方式无效')
            if bool(payload.get('rebuild', True)) and prepare_mode is None and (
                processed.is_file() or (directory / f'rhythm_{chart}.txt').is_file()
            ):
                raise ValueError('已有处理谱面，请选择覆盖方式')
            if prepare_mode == 'refilter' and not processed.is_file():
                raise ValueError('重新过滤碎蛇需要已有处理谱面')
            if prepare_mode == 'rebuild':
                steps = [('从原谱重建节奏', 'rebuild_source')]
            else:
                extra_env['RHYTHM_PREPARE_MODE'] = prepare_mode or 'reset'
        if source == 'arcaea' and stage == 'video':
            from rhythm_parser.render.topview.renderer import options
            extra_env['RHYTHM_TOPVIEW'] = json.dumps(options(payload.get('topview', {})))
        timing_path = directory / f'timing_{chart}.txt'
        document = read_timing(timing_path) if timing_path.exists() else None
        selected = chart_config(load_config(self.root / 'config.txt'), folder=directory.name, chart=chart, source=source)
        overrides['first_note_beat'] = format_fraction(chart_first_note_beat(selected, document))
        with self.lock:
            if self.state['status'] == 'running':
                raise ValueError('已有任务运行中，请等待完成或先停止')
            self.cancelled = False
            self.log_cursor += 1
            self.state = dict(status='running', stage=stage, step='准备任务', completed=0, total=len(steps),
                              folder=directory.name, chart=chart, source=source, progress=None, logs=deque(maxlen=2500))
            regenerate = bool(payload.get('rebuild', True))
            threading.Thread(target=self.run, args=(steps, overrides, regenerate, extra_env),
                             daemon=True).start()

    def run(self, steps, overrides, rebuild, extra_env=None):
        env = {**os.environ, 'PYTHONIOENCODING': 'utf-8', 'PYTHONUTF8': '1',
               'RHYTHM_WEB_JOB': '1', 'RHYTHM_REBUILD': str(int(rebuild)),
               'RHYTHM_CONFIG': json.dumps(overrides)}
        env.update(extra_env or {})
        status, message = 'error', '任务异常结束'
        try:
            for index, (label, action) in enumerate(steps):
                with self.lock:
                    if self.cancelled:
                        break
                    self.state['step'] = label
                    self.action = action
                    self.state['progress'] = None
                    self.log(f'[{index + 1}/{len(steps)}] {label}')
                    stage_env = dict(env)
                    if action == 'video':
                        stage_env['RHYTHM_SKIP_AUDIO'] = '1'
                    context = multiprocessing.get_context('spawn')
                    events, answers = context.Queue(), context.Queue()
                    self.cancel_event = context.Event()
                    self.process = context.Process(target=_worker,
                                                   args=(self.root, action, stage_env, events, answers,
                                                         self.cancel_event))
                    self.process.start()
                    process = self.process
                while process.is_alive() or not events.empty():
                    try:
                        kind, value = events.get(timeout=0.1)
                    except queue.Empty:
                        continue
                    if kind == 'overwrite':
                        answers.put(self.request_overwrite(value))
                    elif kind == 'progress':
                        with self.lock:
                            self.state['progress'] = value
                    elif kind == 'error':
                        self.log(value)
                    elif kind == 'log':
                        self.log(value)
                process.join()
                code = process.exitcode
                events.close()
                answers.close()
                with self.lock:
                    self.process = None
                    self.cancel_event = None
                    if self.cancelled:
                        break
                    if code:
                        raise RuntimeError(f'{label}失败，退出码 {code}，请查看上方日志')
                    self.state['completed'] = index + 1
            status, message = 'success', '已完成'
        except Exception as error:
            status, message = 'error', str(error)
        finally:
            with self.lock:
                self.process = None
                self.cancel_event = None
                self.action = None
                self.pending_overwrite = None
                if self.cancelled:
                    status, message = 'cancelled', '已停止'
                self.state['status'], self.state['step'] = status, message
                self.log(message)

    def cancel(self):
        with self.lock:
            if self.state['status'] != 'running':
                return
            self.cancelled = True
            self.confirmation.notify_all()
            if self.cancel_event is not None:
                self.cancel_event.set()
            process = self.process
            # Let render workers stop their child processes and remove the segment directory.
            safe_commit_actions = {'prepare', 'analyze', 'rebuild_source', 'video', 'topview'}
            if process and process.is_alive() and self.action not in safe_commit_actions:
                if os.name == 'nt':
                    result = subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
                    if result.returncode and process.is_alive():
                        process.terminate()
                else:
                    process.terminate()
