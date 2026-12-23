"""Portable path resolution and cross-platform file locking for WeaveDesk memory."""
import argparse
import contextlib
import ntpath
import os
import posixpath
import sys
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit

import config as cfg

CODE_DIR = Path(__file__).resolve().parent
REPO_DIR = CODE_DIR.parent


def configure_cli():
    """Consume only leading project options. Leave subcommand arguments untouched."""
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    parser.add_argument('--root')
    parser.add_argument('--data-dir')
    parser.add_argument('rest', nargs=argparse.REMAINDER)
    args, unknown = parser.parse_known_args()

    if args.root:
        os.environ['MEMORY_PROJECT_ROOT'] = args.root
    if args.data_dir:
        os.environ['MEMORY_DATA_DIR'] = args.data_dir
    sys.argv[1:] = unknown + args.rest


def local_path(value, windows):
    """Decode only local file URIs. Never treat a remote URI as a local root."""
    if not isinstance(value, str) or not value:
        return ''
    if value.lower().startswith('file:'):
        try:
            uri = urlsplit(value)
            if uri.netloc.lower() not in ('', 'localhost') or uri.query or uri.fragment:
                return ''
            value = unquote(uri.path, errors='strict')
        except ValueError:
            return ''
        if windows and value.startswith('/') and ntpath.splitdrive(value[1:])[0]:
            value = value[1:]
    if windows and value.startswith('\\\\?\\') and ntpath.splitdrive(value[4:])[0]:
        value = value[4:]
    if not value or any(ord(c) < 32 for c in value):
        return ''
    return value


def same_project(value, root):
    """Match exact absolute roots, tolerating drive case, URI escapes and separators."""
    root = str(root)
    windows = bool(ntpath.splitdrive(root)[0])
    value = local_path(value, windows)
    module = ntpath if windows else posixpath
    if not module.isabs(value) or '..' in value.replace('\\', '/').split('/'):
        return False
    return module.normcase(module.normpath(value)) == module.normcase(module.normpath(root))


def codex_sessions_dir():
    return Path.home().joinpath(*cfg.CODEX_SESSIONS)


def antigravity_transcript(session_id, supplied=''):
    """Resolve the client hint within this session's supported local log locations."""
    if not isinstance(session_id, str) or not re.fullmatch('[0-9a-f-]{36}', session_id):
        return None
    roots = [
        Path.home().joinpath(cfg.AG_HOME, client, 'brain', session_id, *cfg.AG_LOG_DIR)
        for client in cfg.AG_CLIENTS
    ]
    candidate = Path(supplied or '')
    if not candidate.is_absolute():
        candidate = roots[0] / cfg.AG_TRANSCRIPT
    if candidate.parent not in roots or candidate.name not in (cfg.AG_TRANSCRIPT, cfg.AG_FULL_TRANSCRIPT):
        return None
    # Keep a queued full-transcript hint until the file exists or a read is attempted.
    return candidate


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
            if not locked:
                raise TimeoutError('Memory lock busy')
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
