from pathlib import Path
import os
import tempfile
from contextlib import contextmanager


def atomic_write(path, content):
    """Replace one file, cleaning the temporary file on failure."""
    path = Path(path)
    descriptor, name = tempfile.mkstemp(prefix=path.name+'.', suffix='.tmp', dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(content.encode('utf-8') if isinstance(content, str) else content)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


@contextmanager
def file_transaction(paths):
    """Restore all touched files when a chart edit or analysis fails."""
    originals = {path: path.read_bytes() if path.exists() else None for path in paths}
    try:
        yield
    except BaseException:
        for path, content in originals.items():
            if content is None:
                path.unlink(missing_ok=True)
            else:
                atomic_write(path, content)
        raise

def resource_directory(root):
    return Path(root) / 'assets'


def chart_directory(root, folder):
    charts = (root / 'charts').resolve()
    path = (charts / folder).resolve()
    if path.parent != charts or not path.is_dir():
        raise ValueError('请选择 charts 下的有效谱面文件夹')
    return path
