"""One-click hook & AGENTS.md configurator for any local project folder (Antigravity + Codex)."""
import argparse
import json
import shlex
import sys
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent
BRIDGE_SCRIPT = REPO_DIR / 'src' / 'bridge.py'
DECISIONS_SCRIPT = REPO_DIR / 'src' / 'decisions.py'
DESKTOP_SCRIPT = REPO_DIR / 'src' / 'desktop.py'
DSH_SCRIPT = REPO_DIR / 'src' / 'dsh_adapter.py'


def build_command(python_bin: str, script: Path, project_root: Path, data_dir: Path, extra_args: str = '') -> str:
    env_prefix = (
        f'MEMORY_PROJECT_ROOT={shlex.quote(str(project_root))} '
        f'MEMORY_DATA_DIR={shlex.quote(str(data_dir))} '
    )
    cmd = f'{env_prefix}{shlex.quote(python_bin)} -I -B {shlex.quote(str(script))}'
    if extra_args:
        cmd += ' ' + extra_args
    return cmd


def install_hooks(target_project: Path, data_dir: Path, python_bin: str, dry_run: bool = False):
    target_project = target_project.resolve()
    data_dir = data_dir.resolve()
    bridge_cmd = build_command(python_bin, BRIDGE_SCRIPT, target_project, data_dir)

    ag_hooks = {
        'project-memory': {
            'PreInvocation': [{'type': 'command', 'command': bridge_cmd}],
            'Stop': [{'type': 'command', 'command': bridge_cmd}],
        }
    }
    codex_hooks = {
        'hooks': {
            'UserPromptSubmit': [{'hooks': [{'type': 'command', 'command': bridge_cmd}]}],
            'Stop': [{'hooks': [{'type': 'command', 'command': bridge_cmd}]}],
        }
    }

    ag_path = target_project / '.agents' / 'hooks.json'
    codex_path = target_project / '.codex' / 'hooks.json'

    if dry_run:
        print('=== [Dry-Run] .agents/hooks.json ===')
        print(json.dumps(ag_hooks, ensure_ascii=False, indent=2))
        print('\n=== [Dry-Run] .codex/hooks.json ===')
        print(json.dumps(codex_hooks, ensure_ascii=False, indent=2))
        return

    ag_path.parent.mkdir(parents=True, exist_ok=True)
    codex_path.parent.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / '.gitignore').write_text('*\n', encoding='utf-8')
    ag_path.write_text(json.dumps(ag_hooks, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    codex_path.write_text(json.dumps(codex_hooks, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')

    dec_cmd = build_command(python_bin, DECISIONS_SCRIPT, target_project, data_dir, 'add')
    desktop_cmd = build_command(python_bin, DESKTOP_SCRIPT, target_project, data_dir, 'read')
    dsh_sync_cmd = build_command(
        python_bin, DSH_SCRIPT, target_project, data_dir, f'sync --workspace {shlex.quote(str(target_project))}'
    )
    dsh_recall_cmd = build_command(python_bin, DSH_SCRIPT, target_project, data_dir, 'recall "<当前问题>"')

    print(f'✅ 已写入 Antigravity 钩子：{ag_path}')
    print(f'✅ 已写入 Codex 钩子：{codex_path}')
    print(f'✅ 本地记忆数据目录：{data_dir}（已自动加 .gitignore，不会提交进 Git）')
    print('\n建议将以下规则追加到目标项目的 AGENTS.md：')
    print('-' * 60)
    print(
        f"""# 本地记忆与主模型决定规则
- 若在 Codex 桌面端未自动收到【本地记忆·历史摘录】且用户未要求“不带记忆”，回答前可运行：
  `{desktop_cmd}`
- 若在 DSH 工作区使用（含 `对话工作档案/*.md` 或 DSH 会话日志），可按需同步并检索：
  · 同步：`{dsh_sync_cmd}`
  · 回答前检索：`{dsh_recall_cmd}`
- 重要决定的判定与新旧替代关系仅由主模型负责，本地小模型无权登记。
- 登记已核验的用户决定命令模板：
  `{dec_cmd} --id <编号> --topic <主题> --actor user --kind confirmed --summary <结论> --source raw/<文件>.json --msg <消息键> --quote "<逐字原话>" --by <主模型名> [--replaces <旧编号>]`
- AI 建议只能记为 `--actor ai --kind proposal`。遇「原件定位（已截取核心段）」且涉及精确参数/表格时，须先读完整原件再作答。"""
    )
    print('-' * 60)


def main():
    ap = argparse.ArgumentParser(description='Configure local-memory-v04 hooks for a target project.')
    ap.add_argument('project', help='Path to the project directory where you want auto-memory enabled')
    ap.add_argument(
        '--data-dir',
        default='',
        help='Directory to store private local memory data (default: <project>/.local-memory)',
    )
    ap.add_argument('--python', default=sys.executable, help='Python 3 executable path')
    ap.add_argument('--dry-run', action='store_true', help='Preview generated hook configs without writing')
    args = ap.parse_args()
    proj = Path(args.project).expanduser().resolve()
    if not proj.is_dir():
        sys.exit(f'错误：目标项目目录不存在：{proj}')
    ddir = Path(args.data_dir).expanduser().resolve() if args.data_dir else (proj / '.local-memory')
    install_hooks(proj, ddir, args.python, dry_run=args.dry_run)


if __name__ == '__main__':
    main()
