"""Synthetic cross-client hook replay. No client account or network required."""
from contextlib import closing, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

MODULE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(MODULE), str(MODULE / 'src')]
import paths
import setup_hooks
import store

SID = '12345678-1234-1234-1234-123456789abc'


def test_paths():
    root = r'C:\Work Area\项目'
    for item in ('file:///c%3A/Work%20Area/项目/', 'c:/work area/项目', r'\\?\C:\Work Area\项目'):
        assert paths.same_project(item, root), item
    for item in ('D:/work area/项目', 'file://server/c:/work area/项目', 'C:/Work Area/其他',
                 'C:/Work Area/sub/../项目', 'C:Work Area/项目', 'file:///c:/Work%20Area/项目2'):
        assert not paths.same_project(item, root), item
    assert paths.same_project('file:///tmp/ab%20cd', '/tmp/ab cd')
    assert not paths.same_project('/tmp/AB cd', '/tmp/ab cd')
    cmd = setup_hooks.build_command(r'C:\Program Files\Python\python.exe', r'C:\bridge.py',
                                    root, r'C:\cache&logs', windows=True)
    assert '--root "C:\\Work Area\\项目" --data-dir "C:\\cache&logs"' in cmd
    assert 'MEMORY_' not in cmd
    with patch.object(sys, 'argv', ['tool', '--root', root, '--data-dir', 'mydata', 'add', '--id', 'test']), patch.dict(os.environ):
        paths.configure_cli()
        assert sys.argv[1:] == ['add', '--id', 'test']
        assert os.environ['MEMORY_PROJECT_ROOT'] == root
        assert os.environ['MEMORY_DATA_DIR'] == 'mydata'


def _write_events(path, events):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(''.join(json.dumps(e) + '\n' for e in events), encoding='utf-8')


def test_stop():
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp).resolve()
        root = home / '项目 A'
        root.mkdir()
        data = root / 'local data'
        subprocess.run([sys.executable, '-I', '-B', '-X', 'utf8', str(MODULE / 'setup_hooks.py'),
                        str(root), '--data-dir', str(data)], check=True, capture_output=True)
        codex_hooks = json.loads((root / '.codex/hooks.json').read_bytes())['hooks']
        ag_hooks = json.loads((root / '.agents/hooks.json').read_bytes())['project-memory']
        env = dict(os.environ, HOME=str(home), USERPROFILE=str(home),
                   MEMORY_PROJECT_ROOT=str(home / 'wrong'), MEMORY_DATA_DIR=str(home / 'wrong'))

        def send(**payload):
            if 'hookEventName' in payload:
                command = ag_hooks[payload['hookEventName']][0]['command']
            else:
                command = codex_hooks[payload['hook_event_name']][0]['hooks'][0]['command']
            response = subprocess.run(command, shell=True, check=True, env=env, capture_output=True,
                                      input=json.dumps(dict(cwd=str(root), **payload)), encoding='utf-8')
            assert json.loads(response.stdout) == {}

        def event(item, turn='T'):
            return dict(timestamp='2026-12-01T00:00:00Z', type='event_msg',
                        payload=dict(type='item_completed', turn_id=turn, item=item))
        file_event = lambda path: dict(type='FileChange', status='completed', changes={path: {}})
        _write_events(home / '.codex/sessions' / ('rollout-' + SID + '.jsonl'), [
            dict(payload=dict(id=SID, cwd=str(root))),
            event(dict(type='UserMessage', id='u', content=[dict(text='整理实验草稿')])),
            event(file_event('wrong.txt'), 'other'),
            event(file_event(str(root / '方法.md'))),
            event(dict(type='FileChange', status='failed', changes={'failed.txt': {}})),
            event(dict(type='AgentMessage', phase='final_answer', id='a', content=[dict(text='草稿已整理')])),
        ])
        for _ in range(2):
            send(hook_event_name='Stop', session_id=SID, turn_id='T', last_assistant_message='草稿已整理',
                 changed_files=['图表/1.png', '../secret', str(data / 'raw/private.json'), '.git/index', '.env'])
        assert (data / 'CodexStop.live').read_text().endswith('saved')
        ag_path = home / '.gemini/antigravity/brain' / SID / '.system_generated/logs/transcript.jsonl'
        _write_events(ag_path, [
            dict(step_index=1, type='USER_INPUT', source='USER_EXPLICIT', content='补全数据',
                 created_at='2026-12-02T00:00:00Z'),
            dict(step_index=2, type='PLANNER_RESPONSE', source='MODEL', tool_calls=[
                dict(name='edit_file', args={'Path': 'data.csv'}),
                dict(name='write_file', args={'Path': 'failed.txt'}),
            ]),
            dict(step_index=3, type='GENERIC', status='DONE', content='Created At: test\nApplied 1 edit.'),
            dict(step_index=4, type='GENERIC', status='DONE', content='Error writing file'),
            dict(step_index=5, type='PLANNER_RESPONSE', source='MODEL', content='已补全',
                 created_at='2026-12-02T00:01:00Z'),
        ])
        send(hookEventName='Stop', conversationId=SID, lastUserInput='补全数据', workspacePaths=[root.as_uri()],
             transcriptPath=str(ag_path.with_name('transcript_full.jsonl')), changedFiles=[(root / 'data2.csv').as_uri()])
        assert (data / 'AntigravityStop.live').read_text().endswith('saved')
        with closing(store.connect(data / 'raw')) as db:
            assert set(map(tuple, db.execute('SELECT turn_uid, path FROM turn_files'))) == {
                (SID + '#T', '方法.md'), (SID + '#T', '图表/1.png'),
                ('agy-' + SID + '#1', 'data.csv'), ('agy-' + SID + '#1', 'data2.csv'),
            }
        assert not (home / 'wrong').exists()
        with patch.object(Path, 'home', return_value=home):
            assert paths.antigravity_transcript(SID) == ag_path
            full = ag_path.parent / 'transcript_full.jsonl'
            assert paths.antigravity_transcript(SID, str(full)) == full
            assert paths.antigravity_transcript(SID, str(home / 'transcript.jsonl')) is None
            assert paths.antigravity_transcript('../test') is None
            assert paths.codex_sessions_dir() == home / '.codex' / 'sessions'


def test_install_merge():
    with tempfile.TemporaryDirectory() as tmp:
        project = Path(tmp) / '测试 项目'
        project.mkdir()
        data = project / 'cache'
        agents = project / '.agents/hooks.json'
        codex = project / '.codex/hooks.json'
        ignore = data / '.gitignore'
        command = [sys.executable, '-I', '-B', '-X', 'utf8',
                   str(MODULE / 'setup_hooks.py'), str(project), '--data-dir', str(data)]

        def install(*options, success=True):
            result = subprocess.run(command + list(options), capture_output=True, encoding='utf-8')
            assert (result.returncode == 0) == success, result.stderr
            return result

        install('--dry-run')
        assert not list(project.iterdir())
        custom = {'type': 'command', 'command': 'echo synthetic-only', 'timeout': 5}
        original_ag = {'other': {'PreInvocation': [custom]}, 'project-memory': {'Stop': [custom]}}
        original_codex = {'version': 1, 'hooks': {'UserPromptSubmit': [
            {'matcher': 'custom', 'hooks': [custom]}], 'OtherEvent': [{'hooks': [custom]}]}}
        for path, config in ((agents, original_ag), (codex, original_codex)):
            path.parent.mkdir()
            path.write_text(json.dumps(config), encoding='utf-8')
        data.mkdir()
        custom_ignore = b'# Keep a fixture\r\n!fixture.txt'
        ignore.write_bytes(custom_ignore)
        paths_to_check = (agents, codex, ignore)

        def snapshot():
            return tuple(p.read_bytes() for p in paths_to_check)

        previous = snapshot()
        assert 'synthetic-only' not in install('--dry-run').stdout
        assert snapshot() == previous
        install()
        after = snapshot()
        ag = json.loads(after[0])
        code = json.loads(after[1])
        assert ag['other'] == original_ag['other']
        assert len(ag['project-memory']['Stop']) == 2 and ag['project-memory']['Stop'][0] == custom
        assert len(ag['project-memory']['PreInvocation']) == 1
        assert code['version'] == 1 and code['hooks']['OtherEvent'] == original_codex['hooks']['OtherEvent']
        assert len(code['hooks']['UserPromptSubmit']) == 2 and len(code['hooks']['Stop']) == 1
        assert code['hooks']['UserPromptSubmit'][0] == original_codex['hooks']['UserPromptSubmit'][0]
        assert after[2] == custom_ignore
        mtimes = [p.stat().st_mtime_ns for p in paths_to_check]
        install()
        assert snapshot() == after and [p.stat().st_mtime_ns for p in paths_to_check] == mtimes

        for invalid in (b'{bad', b'{"hooks":{},"hooks":{}}', b'{"hooks":[]}',
                        b'{"hooks":{"Stop":[{}]}}', b'{"value":NaN}'):
            codex.write_bytes(invalid)
            agents.write_bytes(previous[0])  # The first client would otherwise need a write.
            before_error = snapshot()
            assert str(codex) in install('--dry-run', success=False).stderr
            assert str(codex) in install(success=False).stderr
            assert snapshot() == before_error

        memory_hook = ag['project-memory']['PreInvocation'][0]
        memory_hook['command'] += ' --different-option'
        agents.write_text(json.dumps(ag), encoding='utf-8')
        codex.write_bytes(previous[1])
        before_error = snapshot()
        assert 'conflicting WeaveDesk hook' in install(success=False).stderr
        assert snapshot() == before_error

        agents.write_bytes(after[0])
        code['hooks']['Stop'][0]['matcher'] = 'only-some-turns'
        codex.write_text(json.dumps(code), encoding='utf-8')
        before_error = snapshot()
        assert 'conflicting WeaveDesk hook' in install(success=False).stderr
        assert snapshot() == before_error


def test_git_nested_allowlist():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        git = ['git', '-C', str(root)]
        subprocess.run(git + ['init', '-q'], check=True)
        data = root / '.local-memory'
        ignore = data / '.gitignore'
        data.mkdir()
        rules = b'/nested/*\r\n!/nested/keep.txt\r\n'
        ignore.write_bytes(rules)

        def status(path):
            return subprocess.run(git + ['check-ignore', '-q', '--', path]).returncode

        args = [sys.executable, '-I', '-B', '-X', 'utf8', str(MODULE / 'setup_hooks.py'), str(root)]
        before = ignore.stat().st_mtime_ns
        keep = '.local-memory/nested/keep.txt'
        hidden = '.local-memory/nested/hide.txt'
        assert (status(keep), status(hidden)) == (1, 0)
        for flags in (['--dry-run'], []):
            result = subprocess.run(args + flags, capture_output=True)
            assert result.returncode == 1 and b'custom .gitignore kept unchanged' in result.stderr
            assert not (root / '.agents').exists()
            assert not (root / '.codex').exists()
            assert ignore.read_bytes() == rules and ignore.stat().st_mtime_ns == before
            assert (status(keep), status(hidden)) == (1, 0)

        (root / '.gitignore').write_bytes(b'/.local-memory/\n')
        subprocess.run(args, check=True, capture_output=True)
        assert ignore.read_bytes() == rules and ignore.stat().st_mtime_ns == before
        assert (status(keep), status(hidden)) == (0, 0)

        fresh = root / 'fresh-memory'
        fresh_args = args + ['--data-dir', str(fresh)]
        conflict = subprocess.run(fresh_args, capture_output=True)
        assert conflict.returncode == 1 and not fresh.exists()
        # A new Git project with a fresh directory receives the managed blanket rule.
        another = root / 'another'
        another.mkdir()
        subprocess.run(['git', '-C', str(another), 'init', '-q'], check=True)
        subprocess.run(args[:-1] + [str(another)], check=True, capture_output=True)
        assert subprocess.run(['git', '-C', str(another), 'check-ignore', '-q', '--',
                               '.local-memory/raw/private.json']).returncode == 0
        assert (another / '.local-memory/.gitignore').read_bytes() == b'*\n'
        tracked = another / '.local-memory/tracked.txt'
        tracked.write_text('synthetic only', encoding='utf-8')
        subprocess.run(['git', '-C', str(another), 'add', '-f', '--', str(tracked)],
                       check=True, capture_output=True)
        report = subprocess.run(args[:-1] + [str(another)], capture_output=True)
        assert report.returncode == 1 and b'Git already tracks content' in report.stderr


def test_install_rollback():
    with tempfile.TemporaryDirectory() as tmp:
        project = Path(tmp).resolve()
        data = project / '.local-memory'
        agents = project / '.agents/hooks.json'
        codex = project / '.codex/hooks.json'
        ignore = data / '.gitignore'
        replace = Path.replace
        args = (project, data, sys.executable)
        original = b'{"other":{"Stop":[]}}\n'

        for existing, external in ((False, False), (True, False), (True, True)):
            if existing:
                agents.parent.mkdir(exist_ok=True)
                agents.write_bytes(original)

            def fail_codex(path, target):
                if target == codex:
                    assert ignore.read_bytes() == b'*\n'
                    assert 'project-memory' in json.loads(agents.read_bytes())
                    if external:
                        agents.write_bytes(b'{"external":true}\n')
                    raise OSError('synthetic replace failure')
                return replace(path, target)

            with patch.object(Path, 'replace', fail_codex):
                try:
                    setup_hooks.install_hooks(*args)
                except ValueError as exc:
                    assert ('Inspect before retrying' if external else 'rolled back') in str(exc)
                else:
                    raise AssertionError('fault injection did not fail')
            assert not codex.exists()
            assert not any(p for directory in (agents.parent, codex.parent, data)
                           if directory.exists() for p in directory.glob('tmp*'))
            if existing:
                expected = b'{"external":true}\n' if external else original
                assert agents.read_bytes() == expected
            else:
                assert not agents.exists()

        with redirect_stdout(StringIO()):
            setup_hooks.install_hooks(*args)
        assert json.loads(agents.read_bytes())['external']
        assert codex.is_file() and ignore.read_bytes() == b'*\n'


if __name__ == '__main__':
    test_paths()
    test_install_merge()
    test_git_nested_allowlist()
    test_install_rollback()
    test_stop()
    print('V0.5 hook tests passed')
