_task_context = None


def set_task_context(context):
    global _task_context
    _task_context = context


def should_generate(paths, kind='output'):
    return _task_context.output(paths, kind) if _task_context else True


def tqdm(*args, **kwargs):
    if _task_context:
        return _task_context.progress(*args, **kwargs)
    from tqdm import tqdm as progress
    return progress(*args, **kwargs, disable=True)


def report_progress(value):
    if _task_context:
        _task_context.report(value)


def check_cancelled():
    if _task_context and getattr(_task_context, 'cancel_event', None) is not None:
        if _task_context.cancel_event.is_set():
            raise RuntimeError('Task cancelled')
