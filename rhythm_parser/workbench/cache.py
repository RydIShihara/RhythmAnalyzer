"""Inventory and remove generated video files selected in the workbench."""
import re

from rhythm_parser.config import validate_chart


CATEGORIES = [
    {'id': 'rhythm', 'name': '节奏视频'},
    {'id': 'topview', 'name': '俯视视频'},
    {'id': 'final', 'name': '最终视频'},
    {'id': 'preview', 'name': '谱面预览'},
    {'id': 'temporary', 'name': '视频临时文件'},
]


_VIDEO = re.compile(r'(output|topview|final|preview)_[1-7](?:_[0-9a-f]{32})?\.(mp4|webm|mov|mkv)', re.I)


_TEMP = re.compile(r'(?:(?:output|topview|final|preview)_[1-7]\.(?:tmp|importing)\.(?:mp4|webm|mov|mkv)|preview_[1-7]_[0-9a-f]{32}\.upload)', re.I)


_KINDS = {'output': 'rhythm', 'topview': 'topview', 'final': 'final', 'preview': 'preview'}


def video_chart(name):
    # Called after category() has validated the whole filename.
    return int(name.split('_', 1)[1][0])


def category(name):
    if _TEMP.fullmatch(name):
        return 'temporary'
    match = _VIDEO.fullmatch(name)
    return _KINDS[match[1].lower()] if match else None


def inventory(root):
    charts = (root / 'charts').resolve()
    folders = []
    for directory in sorted(charts.iterdir(), key=lambda path: path.name.casefold()):
        if directory.is_symlink() or not directory.is_dir() or directory.resolve().parent != charts:
            continue
        files = []
        for path in sorted(directory.iterdir(), key=lambda path: path.name.casefold()):
            kind = category(path.name)
            if not kind or path.is_symlink() or not path.is_file():
                continue
            try:
                validate_chart(directory, video_chart(path.name))
            except ValueError:
                continue
            try:
                stat = path.stat()
            except FileNotFoundError:
                continue
            files.append(dict(name=path.name, category=kind, size=stat.st_size,
                              modified=str(stat.st_mtime_ns)))
        folders.append(dict(folder=directory.name, files=files, size=sum(item['size'] for item in files)))
    return dict(categories=CATEGORIES, folders=folders, size=sum(item['size'] for item in folders))


def delete(root, selected):
    if not isinstance(selected, list) or not selected or len(selected) > 10000:
        raise ValueError('请选择要删除的视频文件')
    charts = (root / 'charts').resolve()
    paths = []
    seen = set()
    # Validate the complete request before removing anything.
    for item in selected:
        if not isinstance(item, dict):
            raise ValueError('文件选择无效，请刷新缓存列表')
        folder, name = item.get('folder'), item.get('name')
        if (not isinstance(folder, str) or not isinstance(name, str)
                or '/' in folder or '\\' in folder or folder in ('', '.', '..')
                or not category(name)):
            raise ValueError('只能清理 charts 内的工作台视频')
        directory = charts / folder
        path = directory / name
        if (directory.is_symlink() or directory.resolve().parent != charts
                or path.is_symlink() or path.resolve().parent != directory.resolve()):
            raise ValueError('缓存文件路径无效')
        validate_chart(directory, video_chart(name))
        if (folder, name) in seen:
            continue
        seen.add((folder, name))
        if not path.exists():
            continue
        stat = path.stat()
        if not path.is_file() or stat.st_size != item.get('size') or str(stat.st_mtime_ns) != item.get('modified'):
            raise ValueError(f'{folder}/{name} 已更新，请刷新列表后重新选择')
        paths.append((path, stat.st_size))
    result = dict(deleted=0, size=0, errors=[])
    for path, size in paths:
        try:
            path.unlink()
            result['deleted'] += 1
            result['size'] += size
        except OSError as error:
            result['errors'].append(dict(folder=path.parent.name, name=path.name, error=str(error)))
    return result


