"""Project-scoped Codex and Antigravity prompt bridge. Pure local execution, no network calls."""
import datetime
import json
import os
import re
import sys
import time
from pathlib import Path
from urllib.parse import unquote

sys.path.insert(0, str(Path(__file__).resolve().parent))
import links
import paths
import store

MARK = store.MARK
sensitive = store.OPT_OUT_RE


def base_dir() -> Path:
    return paths.data_dir()


def root_dir() -> Path:
    return paths.project_root()


def raw_dir() -> Path:
    return paths.raw_dir(base_dir())


def sync_codex_sessions() -> int:
    """Read local Codex CLI/Desktop session logs matching root_dir() into raw_dir()."""
    errors = 0
    sessions_root = Path.home() / '.codex' / 'sessions'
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
                    meta.get('cwd') != target_cwd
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
    if (bdir / 'PAUSE_AUTO_MEMORY').exists() or p.get('cwd') != rroot:
        return False
    if (
        p.get('agent_id')
        or p.get('agent_type')
        or p.get('rootConversationId') not in (None, '', p.get('conversationId'))
    ):
        return False
    return all(
        unquote(x.removeprefix('file://')).rstrip('/') == rroot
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
    path = Path(p.get('transcriptPath', ''))
    if not path.is_absolute():
        path = (
            Path.home()
            / '.gemini/antigravity/brain'
            / sid
            / '.system_generated/logs/transcript.jsonl'
        )
    if path.name == 'transcript_full.jsonl' and not path.is_file():
        path = path.with_name('transcript.jsonl')
    if (
        path.name not in ('transcript.jsonl', 'transcript_full.jsonl')
        or not any(
            path.with_name('transcript.jsonl')
            == Path.home()
            / '.gemini'
            / a
            / 'brain'
            / sid
            / '.system_generated/logs/transcript.jsonl'
            for a in ('antigravity', 'antigravity-ide', 'antigravity-cli')
        )
        or not path.is_file()
        or path.resolve() != path
    ):
        return 0
    last = None
    answer = None
    for line in path.open(encoding='utf-8'):
        x = json.loads(line)
        if x.get('type') == 'USER_INPUT' and x.get('source') == 'USER_EXPLICIT':
            last = x
            answer = None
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
    return len(data)


def queue_turn(p: dict, q: str):
    sid = p.get('conversationId', '')
    if not re.fullmatch('[0-9a-f-]{36}', sid):
        return
    path = Path(p.get('transcriptPath', ''))
    if not path.is_absolute():
        path = (
            Path.home()
            / '.gemini/antigravity/brain'
            / sid
            / '.system_generated/logs/transcript.jsonl'
        )
    bdir = base_dir()
    bdir.mkdir(parents=True, exist_ok=True)
    (bdir / ('.pending-' + sid)).write_text(
        json.dumps([str(path), q], ensure_ascii=False), encoding='utf-8'
    )


def flush(only: str = None) -> int:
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
            n = save_ag(dict(transcriptPath=path, conversationId=sid), q)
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
    for delay in (0, 0.12, 0.3, 0.6, 1):
        if delay:
            time.sleep(delay)
        sync_codex_sessions()
        if not path.exists():
            continue
        rows = json.loads(path.read_text(encoding='utf-8'))
        turns = json.loads(links.location(path).read_text(encoding='utf-8'))
        for t in reversed(turns):
            if p.get('turn_id') and t['turn'] != p['turn_id']:
                continue
            expected = (p.get('last_assistant_message') or '').strip()
            if any(not expected or rows[k][2].strip() == expected for k in t['answers']):
                store.sync_index(rdir)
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
        for delay in (0, 0.15, 0.35, 0.65):
            if delay:
                time.sleep(delay)
            saved = flush(sid)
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
