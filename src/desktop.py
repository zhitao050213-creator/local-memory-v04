"""Read local Codex Desktop logs for the configured project root. Never modifies Codex sessions."""
import datetime
import json
import os
import re
import secrets
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bridge as b
import links
import paths
import store


def now() -> str:
    return datetime.datetime.now().isoformat(timespec='seconds')


def cache_dir() -> Path:
    return b.base_dir() / 'desktop_cache'


def pause_file() -> Path:
    return b.base_dir() / 'PAUSE_AUTO_MEMORY'


def path_for(sid: str) -> Path:
    if not re.fullmatch(r'[0-9a-f-]{36}', sid):
        raise ValueError('invalid thread id')
    return cache_dir() / (sid + '.json')


def native(p: dict, status: str):
    sid = p.get('session_id', '')
    if not re.fullmatch(r'[0-9a-f-]{36}', sid):
        return
    name = p.get('hook_event_name', '')
    if name not in ('UserPromptSubmit', 'Stop'):
        return
    links.write(
        cache_dir() / (sid + '.' + name),
        dict(time=now(), status=status, turn=p.get('turn_id')),
    )


def latest(f: Path):
    sroot = paths.codex_sessions_dir().resolve()
    if f.is_symlink() or not f.resolve().is_relative_to(sroot):
        return None
    with f.open('rb') as s:
        meta = json.loads(next(s))['payload']
        if (
            not paths.same_project(meta.get('cwd'), b.root_dir())
            or meta.get('originator') != 'Codex Desktop'
            or isinstance(meta.get('source'), dict)
        ):
            return None
        sid = meta['id']
        if not f.name.endswith(sid + '.jsonl'):
            return None
        last = None
        for line in s:
            if not line.endswith(b'\n') or b'item_completed' not in line:
                continue
            x = json.loads(line)
            p = x.get('payload', {})
            if x.get('type') != 'event_msg' or p.get('type') != 'item_completed':
                continue
            i = p['item']
            if i['type'] == 'UserMessage':
                last = dict(
                    sid=sid,
                    turn=p.get('turn_id'),
                    msg=i['id'],
                    prompt=''.join(z.get('text', '') for z in i['content']).strip(),
                    answer=None,
                )
            elif (
                last
                and i['type'] == 'AgentMessage'
                and i.get('phase') == 'final_answer'
                and p.get('turn_id') == last['turn']
            ):
                last['answer'] = i['id']
        return last


def process(f: Path, read: bool = False):
    if pause_file().exists():
        return
    state = latest(f)
    if not state:
        return
    dest = path_for(state['sid'])
    with paths.file_lock(b.base_dir() / '.bridge.lock'):
        if pause_file().exists():
            return
        old = json.loads(dest.read_text(encoding='utf-8')) if dest.exists() else {}
        if old.get('msg') != state['msg']:
            q = state.pop('prompt')
            b.sync_codex_sessions()
            store.sync_index(b.raw_dir())
            text = ''
            if (
                q
                and not store.is_opt_out(q)
                and not store.is_internal_payload(q)
                and b.MARK not in q
            ):
                text = b.recall(q, current_session_id=state['sid'])
            old = dict(
                state,
                ready=now(),
                receipt=secrets.token_hex(5),
                context=text,
                read=None,
                saved=None,
            )
        if state['answer'] and not old.get('saved'):
            b.sync_codex_sessions()
            store.sync_index(b.raw_dir())
            raw = b.raw_dir() / (state['sid'] + '.json')
            if raw.exists() and state['answer'] in json.loads(raw.read_text(encoding='utf-8')):
                old.update(saved=now(), answer=state['answer'])
        if read:
            print('线程', old['sid'], '轮次', old['turn'], '检索时间', old['ready'], '回执', old['receipt'])
            print(old['context'] or '没有可用历史摘录', flush=True)
            old['read'] = now()
        links.write(dest, old)


def watch():
    seen = {}
    start = time.time() - 900
    while True:
        if not pause_file().exists() and paths.codex_sessions_dir().exists():
            for f in paths.codex_sessions_dir().rglob('rollout-*.jsonl'):
                try:
                    st = f.stat()
                    if st.st_mtime < start or seen.get(f) == st.st_mtime_ns:
                        continue
                    process(f)
                    seen[f] = st.st_mtime_ns
                except Exception as exc:
                    (b.base_dir() / 'desktop_error.status').write_text(
                        now() + ' ' + type(exc).__name__, encoding='utf-8'
                    )
        time.sleep(3)


def status():
    cdir = cache_dir()
    if not cdir.exists():
        print('尚无 Codex 桌面端记录')
        return
    for f in sorted(cdir.glob('*.json'), key=lambda p: -p.stat().st_mtime)[:10]:
        d = json.loads(f.read_text(encoding='utf-8'))
        print(
            '线程',
            d['sid'],
            '检索',
            d['ready'],
            '有摘录' if d['context'] else '无摘录',
            '读取',
            d['read'] or '未读取',
            '归档',
            d['saved'] or '待回复',
        )
        for k in ['UserPromptSubmit', 'Stop']:
            a = f.with_suffix('.' + k)
            if a.exists():
                print('原生', k, a.read_text(encoding='utf-8').strip())


if __name__ == '__main__':
    paths.configure_cli()
    if sys.argv[1:] == ['watch']:
        watch()
    elif sys.argv[1:] == ['status']:
        status()
    elif sys.argv[1:] == ['read']:
        sid = os.environ.get('CODEX_THREAD_ID', '')
        if not sid or pause_file().exists() or Path.cwd().resolve() != b.root_dir():
            sys.exit('无当前项目线程或已暂停')
        path_for(sid)
        if paths.codex_sessions_dir().exists():
            for f in paths.codex_sessions_dir().rglob('rollout-*-' + sid + '.jsonl'):
                process(f, True)
