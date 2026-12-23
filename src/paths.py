"""Portable path resolution and cross-platform file locking for local-memory-v04."""
import contextlib
import os
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parent
REPO_DIR = CODE_DIR.parent


def project_root() -> Path:
    env = os.environ.get('MEMORY_PROJECT_ROOT', '').strip()
    return Path(env).expanduser().resolve() if env else REPO_DIR


def data_dir() -> Path:
    env = os.environ.get('MEMORY_DATA_DIR', '').strip()
    return Path(env).expanduser().resolve() if env else (REPO_DIR / 'data')


def raw_dir(base: Path = None) -> Path:
    d = (base or data_dir()) / 'raw'
    d.mkdir(parents=True, exist_ok=True)
    return d


def links_dir_for(raw_path: Path) -> Path:
    if raw_path.name == 'raw':
        return raw_path.parent / 'links'
    return raw_path / 'links'


def db_path_for(raw_path: Path) -> Path:
    if raw_path.name == 'raw':
        return raw_path.parent / 'memory.sqlite'
    return raw_path / 'memory.sqlite'


def ledger_path_for(raw_path: Path) -> Path:
    if raw_path.name == 'raw':
        return raw_path.parent / 'decisions_ledger.md'
    return raw_path / 'decisions_ledger.md'


@contextlib.contextmanager
def file_lock(lock_path: Path):
    """Cross-platform advisory file lock: fcntl on macOS/Linux, msvcrt on Windows."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open('a+b') as fp:
        try:
            import fcntl

            fcntl.flock(fp, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fp, fcntl.LOCK_UN)
            return
        except ImportError:
            pass

        try:
            import msvcrt
            import time

            if fp.tell() == 0:
                fp.write(b'0')
                fp.flush()
            locked = False
            for _ in range(50):
                try:
                    fp.seek(0)
                    msvcrt.locking(fp.fileno(), msvcrt.LK_NBLCK, 1)
                    locked = True
                    break
                except OSError:
                    time.sleep(0.05)
            try:
                yield
            finally:
                if locked:
                    try:
                        fp.seek(0)
                        msvcrt.locking(fp.fileno(), msvcrt.LK_UNLCK, 1)
                    except OSError:
                        pass
            return
        except ImportError:
            yield
