"""Project-scoped Codex and Antigravity prompt bridge. Pure local execution, no network calls."""
import datetime
import json
import re
import sys
import time
from collections import deque
from contextlib import closing
from pathlib import Path, PureWindowsPath

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config as cfg
import links
import paths
import store

MARK = store.MARK


def base_dir() -> Path:
    return paths.data_dir()


def root_dir() -> Path:
    return paths.project_root()


def raw_dir() -> Path:
    return paths.raw_dir(base_dir())


def changed_paths(payload):
    """Only accept structured file events. Never infer edits from text or Git status."""
    for field in ('changed_files', 'changedFiles', 'modified_files', 'modifiedFiles', 'changes'):
        entries = payload.get(field)
        if isinstance(entries, (list, dict)):
            for entry in entries:
                if isinstance(entry, dict):
                    entry = entry.get('path')
                if isinstance(entry, str):
                    yield entry


def record_files(sid, turn, changes):
    root = root_dir()
    memory = base_dir()
    files = set()
    for value in changes:
        value = paths.local_path(value, sys.platform == 'win32')
        if not value or '..' in PureWindowsPath(value).parts or store.redact(value) != value:
            continue
        # Do not resolve foreign drives or network shares even for malformed hook events.
        drive = PureWindowsPath(value).drive
        if drive and (drive.lower() != root.drive.lower() or not Path(value).is_absolute()):
            continue
        try:
            candidate = (root / value).resolve()
            relative = candidate.relative_to(root)
        except (OSError, ValueError, RuntimeError):
            continue
        if not relative.parts or candidate.is_relative_to(memory) or any(
            name.lower() in ('.git', '.local-memory', '.env') for name in relative.parts
        ):
            continue
        files.add(relative.as_posix())
    if not files:
        return
    with closing(store.connect(raw_dir())) as conn, conn:
        conn.executemany(
            """INSERT OR IGNORE INTO turn_files(turn_uid, path)
               SELECT turn_uid, ? FROM turns WHERE session_id=? AND turn_id=? AND category='normal'""",
            [(path, sid, str(turn)) for path in sorted(files)],
        )


def sync_codex_sessions(stop_sid=None, edits=None) -> int:
    """Read local Codex CLI/Desktop session logs matching root_dir() into raw_dir()."""
    errors = 0
    sessions_root = paths.codex_sessions_dir()
    if not sessions_root.exists():
        return 0
    rdir = raw_dir()
    target_cwd = str(root_dir())
    for path in sessions_root.rglob('*.jsonl'):
        if path.is_symlink():
            continue
        try:
            with path.open('rb') as f:
                meta = json.loads(next(f))['payload']
                sid = meta['id']
                if (
                    not paths.same_project(meta.get('cwd'), target_cwd)
                    or isinstance(meta.get('source'), dict)
                    or not re.fullmatch('[0-9a-f-]{36}', sid)
                ):
                    continue
                rows = {}
                ids = {}
                for line in f:
                    if not line.endswith(b'\n') or b'item_completed' not in line:
                        continue
                    event = json.loads(line)
                    p = event.get('payload', {})
                    if event.get('type') != 'event_msg' or p.get('type') != 'item_completed':
                        continue
                    x = p['item']
                    if (sid == stop_sid and edits is not None and x['type'] == 'FileChange'
                            and x.get('status') == 'completed' and p.get('turn_id')):
                        edits.setdefault(p['turn_id'], set()).update(changed_paths(x))
                    if x['type'] not in ('UserMessage', 'AgentMessage'):
                        continue
                    ids[x['id']] = p.get('turn_id')
                    body = ''.join(c.get('text', '') for c in x['content'])
                    if body.strip():
                        role = (
                            '用户'
                            if x['type'] == 'UserMessage'
                            else ('进度' if x.get('phase') == 'commentary' else '助手')
                        )
                        rows[x['id']] = [event['timestamp'], role, store.redact(body)]
                dest = rdir / (sid + '.json')
                if dest.exists():
                    old = json.loads(dest.read_text(encoding='utf-8'))
                    if old == rows:
                        links.build(dest, rows, ids)
                        continue
                    rows = {**old, **rows}
                if rows:
                    links.write(dest, rows)
                    links.build(dest, rows, ids)
        except (OSError, ValueError, KeyError, StopIteration, TypeError):
            errors += 1
    for f in rdir.glob('agy-*.json'):
        links.build(f, json.loads(f.read_text(encoding='utf-8')))
    return errors


def eligible(p: dict) -> bool:
    bdir = base_dir()
    rroot = str(root_dir())
    if (bdir / 'PAUSE_AUTO_MEMORY').exists() or not paths.same_project(p.get('cwd'), rroot):
        return False
    if (
        p.get('agent_id')
        or p.get('agent_type')
        or p.get('rootConversationId') not in (None, '', p.get('conversationId'))
    ):
        return False
    return all(
        paths.same_project(x, rroot)
        for x in p.get('workspacePaths', [])
    )


def save_ag(p: dict, q: str) -> int:
    sid = p.get('conversationId', '')
    if not re.fullmatch('[0-9a-f-]{36}', sid) or p.get('terminationReason') in (
        'USER_CANCELED',
        'ERROR',
    ):
        return 0
    if store.is_opt_out(q) or store.is_internal_payload(q) or MARK in q:
        return 0
    path = paths.antigravity_transcript(sid, p.get('transcriptPath'))
    if path is None:
        return 0
    if path.name == cfg.AG_FULL_TRANSCRIPT and not path.is_file():
        path = path.with_name(cfg.AG_TRANSCRIPT)
    if not path.is_file() or path.resolve() != path:
        return 0
    last = None
    answer = None
    edits = set()
    calls = deque()
    with path.open(encoding='utf-8') as transcript:
        for line in transcript:
            x = json.loads(line)
            if x.get('type') == 'USER_INPUT' and x.get('source') == 'USER_EXPLICIT':
                last = x
                answer = None
                edits.clear()
                calls.clear()
            elif x.get('type') == 'PLANNER_RESPONSE' and x.get('source') == 'MODEL' and x.get('tool_calls'):
                calls = deque(x['tool_calls'])
            elif x.get('type') == 'GENERIC' and calls:
                call = calls.popleft()
                if not isinstance(call, dict) or x.get('status') != 'DONE':
                    continue
                result = str(x.get('content') or '').splitlines()
                result = next((line for line in result if not line.startswith(('Created At:', 'Completed At:'))), '')
                if (call.get('name') in ('write_file', 'edit_file') and
                        result.startswith(('Created file.', 'Applied ', 'Updated file.', 'Overwrote file.'))):
                    args = call.get('args')
                    if isinstance(args, dict) and isinstance(args.get('Path'), str):
                        edits.add(args['Path'])
            elif (
                x.get('type') == 'PLANNER_RESPONSE'
                and x.get('source') == 'MODEL'
                and not x.get('tool_calls')
                and x.get('content')
            ):
                answer = x
    if not last or q not in last.get('content', '') or not answer:
        return 0
    rdir = raw_dir()
    f = rdir / ('agy-' + sid + '.json')
    data = json.loads(f.read_text(encoding='utf-8')) if f.exists() else {}
    u_text = store.redact(q)
    a_text = store.redact(answer['content'])
    if MARK in u_text or MARK in a_text:
        return 0
    data[str(last['step_index'])] = [last['created_at'], '用户', u_text]
    data[str(answer['step_index'])] = [answer['created_at'], '助手', a_text]
    links.write(f, data)
    links.build(f, data)
    store.sync_index(rdir)
    edits.update(changed_paths(p))
    record_files(f.stem, last['step_index'], edits)
    return len(data)


def queue_turn(p: dict, q: str):
    sid = p.get('conversationId', '')
    path = paths.antigravity_transcript(sid, p.get('transcriptPath'))
    if path is None:
        return
    bdir = base_dir()
    bdir.mkdir(parents=True, exist_ok=True)
    (bdir / ('.pending-' + sid)).write_text(
        json.dumps([str(path), q], ensure_ascii=False), encoding='utf-8'
    )


def flush(only: str = None, stop=None) -> int:
    total = 0
    bdir = base_dir()
    if not bdir.exists():
        return 0
    for f in bdir.glob('.pending-*'):
        try:
            path, q = json.loads(f.read_text(encoding='utf-8'))
            sid = f.name[9:]
            if only and sid != only:
                continue
            n = save_ag(dict(stop or {}, transcriptPath=path, conversationId=sid), q)
            if n:
                total += n
                f.unlink()
        except (ValueError, OSError, KeyError):
            continue
    return total


def codex_stop(p: dict) -> bool:
    sid = p.get('session_id', '')
    if not re.fullmatch('[0-9a-f-]{36}', sid):
        return False
    rdir = raw_dir()
    path = rdir / (sid + '.json')
    for delay in cfg.CODEX_RETRIES:
        if delay:
            time.sleep(delay)
        edits = {}
        sync_codex_sessions(sid, edits)
        if not path.exists():
            continue
        rows = json.loads(path.read_text(encoding='utf-8'))
        turns = json.loads(links.location(path).read_text(encoding='utf-8'))
        for t in reversed(turns):
            if p.get('turn_id') and t['turn'] != p['turn_id']:
                continue
            expected = (p.get('last_assistant_message') or '').strip()
            if any(not expected or rows[k][2].strip() == store.redact(expected) for k in t['answers']):
                store.sync_index(rdir)
                if not any(store.is_opt_out(rows[key][2]) for key in t['prompts']):
                    record_files(sid, t['turn'], edits.get(t['turn'], set()).union(changed_paths(p)))
                return True
            break
    return False


def recall(q: str, current_session_id: str = '') -> str:
    picks = store.query_memory(q, raw_dir(), current_session_id=current_session_id)
    return store.format_injection(picks)


saved = 0
skipped_followup = False


def handle(p: dict) -> dict:
    global saved, skipped_followup
    if not eligible(p):
        return {}
    ag = 'hookEventName' in p
    ev = p.get('hookEventName' if ag else 'hook_event_name')
    q = p.get('lastUserInput' if ag else 'prompt', '').strip()
    if ag and '<USER_REQUEST>' in q:
        q = q.split('<USER_REQUEST>', 1)[1].split('</USER_REQUEST>', 1)[0].strip()
    saved = 0
    skipped_followup = False
    if ev == 'Stop' and not ag:
        saved = codex_stop(p)
        return {}
    if ag and ev == 'Stop':
        sid = p.get('conversationId')
        if (
            not sid
            or not re.fullmatch('[0-9a-f-]{36}', sid)
            or p.get('terminationReason') in ('ERROR', 'USER_CANCELED')
        ):
            return {}
        if not (base_dir() / ('.pending-' + sid)).exists() and q and not store.is_opt_out(q):
            queue_turn(p, q)
        for delay in cfg.AG_RETRIES:
            if delay:
                time.sleep(delay)
            saved = flush(sid, p)
            if saved:
                break
        return {}
    if ev != ('PreInvocation' if ag else 'UserPromptSubmit'):
        return {}
    if p.get('invocationNum', 0) != 0:
        skipped_followup = True
        return {}
    if not q or store.is_opt_out(q) or store.is_internal_payload(q) or MARK in q:
        return {}
    flush()
    if ag:
        queue_turn(p, q)
    sync_codex_sessions()
    store.sync_index(raw_dir())
    sid = p.get('conversationId', '') if ag else p.get('session_id', '')
    text = recall(q, current_session_id=sid)
    if not text:
        return {}
    if ag:
        return {'injectSteps': [{'systemMessage': {'systemMessage': text}}]}
    return {'hookSpecificOutput': {'hookEventName': ev, 'additionalContext': text}}


if __name__ == '__main__':
    paths.configure_cli()
    saved = 0
    skipped_followup = False
    result = {}
    status = 'error'
    name = 'unknown'
    p = {}
    try:
        p = json.load(sys.stdin)
        name = p.get('hookEventName', p.get('hook_event_name', ''))
        if eligible(p) and name in ('PreInvocation', 'Stop', 'UserPromptSubmit'):
            with paths.file_lock(base_dir() / '.bridge.lock'):
                result = handle(p)
                status = 'saved' if saved else ('injected' if result else 'no-context')
    except Exception as exc:
        status = 'error ' + type(exc).__name__
    print(json.dumps(result, ensure_ascii=False))
    if (
        name in ('PreInvocation', 'Stop', 'UserPromptSubmit')
        and eligible(p)
        and not skipped_followup
    ):
        if 'hook_event_name' in p:
            try:
                import desktop

                desktop.native(p, status)
            except Exception:
                pass
        if name == 'Stop':
            name = 'AntigravityStop' if 'hookEventName' in p else 'CodexStop'
        try:
            bdir = base_dir()
            bdir.mkdir(parents=True, exist_ok=True)
            (bdir / (name + '.live')).write_text(
                datetime.datetime.now().isoformat(timespec='seconds') + ' ' + status,
                encoding='utf-8',
            )
        except OSError:
            pass
