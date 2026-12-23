"""Merge WeaveDesk hooks into local Antigravity and Codex project configuration."""
import argparse
import json
import os
import shlex
import stat
import subprocess
import tempfile
import sys
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent
BRIDGE_SCRIPT = REPO_DIR / 'src' / 'bridge.py'
DECISIONS_SCRIPT = REPO_DIR / 'src' / 'decisions.py'
DESKTOP_SCRIPT = REPO_DIR / 'src' / 'desktop.py'
DSH_SCRIPT = REPO_DIR / 'src' / 'dsh_adapter.py'
DEFAULT_IGNORE = b'*\n'


def _quote(value, windows):
    if not windows:
        return shlex.quote(value)
    # list2cmdline escapes a trailing slash in quoted paths. Force quoting
    # for cmd metacharacters too, and decline unsafe variable expansion.
    if any(c in value for c in '"%!\n\r'):
        raise ValueError('Unsupported shell expansion character in Windows path')
    if any(c in value for c in '&|<>()^') and not any(c in value for c in ' \t'):
        return '"' + value + '\\' * (len(value) - len(value.rstrip('\\'))) + '"'
    return subprocess.list2cmdline([value])


def build_command(python_bin: str, script: Path, project_root: Path, data_dir: Path,
                  extra_args=(), windows=None) -> str:
    if windows is None:
        windows = os.name == 'nt'
    args = [python_bin, '-I', '-B', '-X', 'utf8', script, '--root', project_root, '--data-dir', data_dir]
    if isinstance(extra_args, str):
        extra_args = shlex.split(extra_args)
    return ' '.join(_quote(str(arg), windows) for arg in [*args, *extra_args])


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate JSON key')
        result[key] = value
    return result


def _reject_constant(value):
    raise ValueError(f'invalid JSON constant {value}')


def _existing(path):
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError(f'{path}: expected a regular file')
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _object(parent, key):
    value = parent.setdefault(key, {})
    if not isinstance(value, dict):
        raise ValueError(f'{key}: expected a JSON object')
    return value


def _list(parent, key):
    value = parent.setdefault(key, [])
    if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
        raise ValueError(f'{key}: expected a list of objects')
    return value


def _uses_bridge(command):
    if not isinstance(command, str):
        return False
    try:
        tokens = shlex.split(command, posix=os.name != 'nt')
    except ValueError:
        return False
    bridge = os.path.normcase(str(BRIDGE_SCRIPT))
    return any(os.path.normcase(token.strip('"')) == bridge for token in tokens)


def _plan_hooks(path, original, command, *, codex):
    try:
        config = {} if original is None else json.loads(
            original.decode('utf-8-sig'), object_pairs_hook=_unique_object,
            parse_constant=_reject_constant,
        )
        if not isinstance(config, dict):
            raise ValueError('expected a top-level JSON object')
        events = _object(config, 'hooks' if codex else 'project-memory')
        changed = False
        for event in ('UserPromptSubmit' if codex else 'PreInvocation', 'Stop'):
            entries = _list(events, event)
            if codex:
                groups = []
                for entry in entries:
                    if 'hooks' not in entry:
                        raise ValueError(f'{event}: missing hooks in a group')
                    groups.extend((hook, set(entry) == {'hooks'}) for hook in _list(entry, 'hooks'))
            else:
                groups = []
                for name, group in config.items():
                    if isinstance(group, dict) and event in group:
                        groups.extend((hook, name == 'project-memory') for hook in _list(group, event))
            matching = [(hook, managed) for hook, managed in groups if _uses_bridge(hook.get('command'))]
            new_hook = dict(type='command', command=command)
            if matching:
                if matching != [(new_hook, True)]:
                    raise ValueError(f'{event}: conflicting WeaveDesk hook. Review and merge it manually')
                continue
            entries.append({'hooks': [new_hook]} if codex else new_hook)
            changed = True
        if changed:
            return (json.dumps(config, ensure_ascii=False, indent=2, allow_nan=False) + '\n').encode('utf-8')
        return original
    except (ValueError, TypeError) as exc:
        raise ValueError(f'{path}: {exc}') from exc


def _plan_ignore(data_dir, original):
    """Retain existing ignore rules and reject layouts that expose private data."""
    repo = next((parent for parent in (data_dir, *data_dir.parents)
                 if (parent / '.git').exists()), None)
    if repo is not None:
        if repo == data_dir or '.git' in data_dir.relative_to(repo).parts:
            raise ValueError(f'{data_dir}: choose a dedicated memory directory outside Git metadata')
        relative = data_dir.relative_to(repo).as_posix()

        def git(*args):
            return subprocess.run(
                ['git', '-C', str(repo), *args],
                capture_output=True, check=False,
            )

        tracked = git('ls-files', '-z', '--', ':(literal)' + relative)
        if tracked.returncode:
            raise ValueError(f'{data_dir}: unable to check the Git index')
        allowed = os.fsencode(relative + '/.gitignore')
        if any(name and name != allowed for name in tracked.stdout.split(b'\0')):
            raise ValueError(f'{data_dir}: Git already tracks content in the memory directory')
        if original is not None and original.splitlines() != [b'*']:
            ignored = git('check-ignore', '--no-index', '-q', '--', relative + '/')
            if ignored.returncode:
                raise ValueError(
                    f'{data_dir}: custom .gitignore kept unchanged. Choose a dedicated directory '
                    'outside Git or have Git ignore the entire memory directory using a parent rule'
                )
    return DEFAULT_IGNORE if original is None else original


def _fingerprint(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns)


def _stage(path, content, mode=None):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
        stage = Path(temporary.name)
        try:
            temporary.write(content)
            temporary.flush()
            if mode is not None:
                stage.chmod(mode)
        except BaseException:
            temporary.close()
            stage.unlink(missing_ok=True)
            raise
    return stage


def _write_changes(plan):
    """Publish the ignore file first, then roll back our own hook writes on failure."""
    staged = []
    backups = {}
    published = []
    expected = {}
    ignore_path = plan[0][0]
    try:
        for path, content, original in plan:
            expected[path] = _fingerprint(path)
            if _existing(path) != original:
                raise ValueError(f'{path}: configuration changed during installation. Retry')
            if content == original:
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            mode = stat.S_IMODE(expected[path][2]) if expected[path] else None
            stage = _stage(path, content, mode)
            staged.append((stage, path, content, _fingerprint(stage)))
            if path != ignore_path and original is not None:
                backups[path] = _stage(path, original, mode)

        for path, _, original in plan:
            if _fingerprint(path) != expected[path] or _existing(path) != original:
                raise ValueError(f'{path}: configuration changed during installation. Retry')
        for stage, path, content, identity in staged:
            if (_fingerprint(path) != expected[path]
                    or _fingerprint(ignore_path) != expected[ignore_path]):
                raise ValueError(f'{path}: configuration changed during installation. Retry')
            if path != ignore_path:
                published.append((path, content, identity, expected[path]))
            stage.replace(path)
            expected[path] = identity
    except (OSError, ValueError, KeyboardInterrupt) as exc:
        unresolved = []
        for path, content, identity, original_identity in reversed(published):
            try:
                current = _fingerprint(path)
                if current == original_identity and current != identity:
                    continue
                if current != identity or _existing(path) != content:
                    unresolved.append(str(path))
                    continue
                if path in backups:
                    backups[path].replace(path)
                else:
                    path.unlink()
            except (OSError, ValueError):
                unresolved.append(str(path))
        if unresolved:
            detail = 'Inspect before retrying: ' + ', '.join(unresolved)
        else:
            detail = 'Hook changes rolled back. Retry after resolving the error'
        raise ValueError(f'{exc or "Installation interrupted"}. {detail}.') from exc
    finally:
        for stage in [item[0] for item in staged] + list(backups.values()):
            stage.unlink(missing_ok=True)


def install_hooks(target_project: Path, data_dir: Path, python_bin: str, dry_run: bool = False):
    target_project = target_project.resolve()
    data_dir = data_dir.resolve()
    ag_path = target_project / '.agents' / 'hooks.json'
    codex_path = target_project / '.codex' / 'hooks.json'
    if (ag_path.is_relative_to(data_dir) or codex_path.is_relative_to(data_dir)
            or (data_dir.exists() and not data_dir.is_dir())):
        raise ValueError('Choose a separate memory data directory outside the hook configuration directories')
    bridge_cmd = build_command(python_bin, BRIDGE_SCRIPT, target_project, data_dir)
    plan = []
    for path, codex in ((ag_path, False), (codex_path, True)):
        if path.parent.is_symlink() or (path.parent.exists() and not path.parent.is_dir()):
            raise ValueError(f'{path.parent}: expected a project directory')
        original = _existing(path)
        plan.append((path, _plan_hooks(path, original, bridge_cmd, codex=codex), original))
    ignore = data_dir / '.gitignore'
    original = _existing(ignore)
    plan.insert(0, (ignore, _plan_ignore(data_dir, original), original))

    if dry_run:
        for path, content, original in plan:
            print(f'[Dry-Run] {"合并或创建" if content != original else "无需修改"} {path}')
        print(f'[Dry-Run] WeaveDesk 命令：{bridge_cmd}')
        return

    dec_cmd = build_command(python_bin, DECISIONS_SCRIPT, target_project, data_dir, 'add')
    desktop_cmd = build_command(python_bin, DESKTOP_SCRIPT, target_project, data_dir, 'read')
    dsh_sync_cmd = build_command(
        python_bin, DSH_SCRIPT, target_project, data_dir, ['sync', '--workspace', target_project]
    )
    dsh_recall_cmd = build_command(python_bin, DSH_SCRIPT, target_project, data_dir, ['recall', '<当前问题>'])

    _write_changes(plan)
    for path, content, original in plan:
        print(f'{"已更新" if content != original else "无需修改"} {path}')
    print('\n建议将以下规则追加到目标项目的 AGENTS.md：')
    print('-' * 60)
    print(
        f"""# 本地记忆与主模型决定规则
- 若在 Codex 桌面端未自动收到【本地记忆·历史摘录】且用户未要求“不带记忆”，回答前可运行：
  `{desktop_cmd}`
- 若在 DSH 工作区使用（含 `对话工作档案/*.md` 或 DSH 会话日志），可按需同步并检索：
  · 同步：`{dsh_sync_cmd}`
  · 回答前检索：`{dsh_recall_cmd}`
- 项目约定由主模型判定和登记决定。本地程序核验原话并过滤自报模型名称，调用者身份由操作约定约束。
- 登记已核验的用户决定命令模板：
  `{dec_cmd} --id <编号> --topic <主题> --actor user --kind confirmed --summary <结论> --source raw/<文件>.json --msg <消息键> --quote "<逐字原话>" --by <主模型名> [--replaces <旧编号>]`
- AI 建议只能记为 `--actor ai --kind proposal`。遇「原件定位（已截取核心段）」且涉及精确参数/表格时，须先读完整原件再作答。"""
    )
    print('-' * 60)


def main():
    ap = argparse.ArgumentParser(description='Configure WeaveDesk memory hooks for a target project.')
    ap.add_argument('project', help='Path to the project directory where you want auto-memory enabled')
    ap.add_argument(
        '--data-dir',
        default='',
        help='Directory to store private local memory data (default: <project>/.local-memory)',
    )
    ap.add_argument('--python', default=sys.executable, help='Python 3 executable path')
    ap.add_argument('--dry-run', action='store_true', help='Preview hook merge actions without writing')
    args = ap.parse_args()
    proj = Path(args.project).expanduser().resolve()
    if not proj.is_dir():
        sys.exit(f'错误：目标项目目录不存在：{proj}')
    ddir = Path(args.data_dir).expanduser().resolve() if args.data_dir else (proj / '.local-memory')
    try:
        install_hooks(proj, ddir, args.python, dry_run=args.dry_run)
    except (OSError, ValueError) as exc:
        ap.exit(1, f'安装失败：{exc}\n')


if __name__ == '__main__':
    main()
