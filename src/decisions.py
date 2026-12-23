"""Main-model decision ledger with hard local evidence verification, state machine, and conflict detection."""
import argparse
import collections
import datetime as dt
import hashlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path, PureWindowsPath

sys.path.insert(0, str(Path(__file__).resolve().parent))
import paths
import store

DISALLOWED_RECORDER_RE = re.compile(r'qwen|千问|mlx|small|local-small|auto', re.I)
VALID_ACTORS = {'user', 'ai'}
USER_ACTIONS = {'confirmed', 'retracted'}
VALID_KINDS = USER_ACTIONS | {'proposal', 'fact_unverified'}
DEPENDENCY_LABELS = {'current': '现行', 'stale': '⚠️ 前提已变更（stale）', 'conflict': '⚠️ 前提冲突待裁定'}


class DecisionError(ValueError):
    """Raised when a decision fails evidence verification or permission checks."""


class ConflictError(DecisionError):
    """Raised when an existing event_id is re-imported with different content."""


def ledger_path_for(raw_dir: Path) -> Path:
    return paths.ledger_path_for(raw_dir)


def _resolve_raw_file(raw_dir: Path, source_file: str) -> tuple:
    rel = (source_file or '').replace('\\', '/').strip()
    if rel.startswith('raw/'):
        fname = rel[len('raw/') :]
    else:
        fname = rel
    if not fname or '/' in fname or '..' in fname or not fname.endswith('.json'):
        raise DecisionError(f'非法证据路径（必须指向 raw/ 下的单个 JSON 文件）：{source_file}')
    target = (raw_dir / fname).resolve()
    if target.parent != raw_dir.resolve() or not target.is_file():
        raise DecisionError(f'证据文件不存在：{source_file}')
    return f'raw/{fname}', target


def _check_recorder(recorded_by):
    if not recorded_by or not recorded_by.strip():
        raise DecisionError('必须注明登记的主模型名称（recorded_by）')
    if DISALLOWED_RECORDER_RE.search(recorded_by):
        raise DecisionError(f'禁止由本地小模型或自动脚本登记重要决定：{recorded_by}')


def verify_evidence(
    raw_dir: Path,
    *,
    actor: str,
    kind: str,
    source_file: str,
    message_id: str,
    quote: str,
    recorded_by: str,
) -> tuple:
    _check_recorder(recorded_by)
    if actor not in VALID_ACTORS:
        raise DecisionError(f'非法 actor：{actor}（仅允许 user / ai）')
    if kind not in VALID_KINDS:
        raise DecisionError(f'非法 kind：{kind}（仅允许 {sorted(VALID_KINDS)}）')
    if kind in USER_ACTIONS and actor != 'user':
        raise DecisionError('只有用户（actor=user）才能确认或撤回决定；AI 建议请用 proposal')

    q_clean = (quote or '').strip()
    if len(q_clean) < 4:
        raise DecisionError('原话摘录 quote 至少 4 个字符，禁止空摘录或模糊概括')

    norm_rel, fpath = _resolve_raw_file(raw_dir, source_file)
    rows = json.loads(fpath.read_text(encoding='utf-8'))
    msg_key = str(message_id or '').strip()
    if msg_key not in rows:
        raise DecisionError(f'在 {norm_rel} 中找不到消息编号：{msg_key}')

    occurred_at, role, body = rows[msg_key]
    if kind in USER_ACTIONS and role != '用户':
        raise DecisionError(
            f'核验失败：{norm_rel} #{msg_key} 的发言角色为「{role}」，不能作为用户确认或撤回的证据'
        )
    if kind == 'proposal' and actor == 'ai' and role != '助手':
        raise DecisionError(
            f'核验失败：AI 建议（actor=ai）所引用的 {norm_rel} #{msg_key} 发言角色为「{role}」而非助手'
        )
    if q_clean not in body:
        raise DecisionError(
            f'原话核验失败：quote 未逐字出现在 {norm_rel} #{msg_key} 原文中，禁止改写或编造用户原话'
        )
    return norm_rel, occurred_at


def _content_hash(
    topic: str,
    actor: str,
    kind: str,
    summary: str,
    replaces: str,
    source_file: str,
    message_id: str,
    quote: str,
) -> str:
    payload = '|'.join(
        [
            topic.strip(),
            actor.strip(),
            kind.strip(),
            summary.strip(),
            replaces.strip(),
            source_file.strip(),
            str(message_id).strip(),
            quote.strip(),
        ]
    )
    return hashlib.sha1(payload.encode('utf-8')).hexdigest()


def record_decision(
    raw_dir: Path,
    *,
    event_id: str,
    topic: str,
    actor: str,
    kind: str,
    summary: str,
    source_file: str,
    message_id: str,
    quote: str,
    recorded_by: str,
    replaces: str = '',
    project_id: str = 'default',
    occurred_at: str = '',
) -> dict:
    eid = (event_id or '').strip()
    top = (topic or '').strip()
    summ = (summary or '').strip()
    repl = (replaces or '').strip()
    if not eid or not top or not summ:
        raise DecisionError('event_id、topic、summary 均为必填项')

    if kind == 'retracted' and not repl:
        raise DecisionError('撤回必须通过 replaces 指定目标决定')

    norm_rel, msg_ts = verify_evidence(
        raw_dir,
        actor=actor,
        kind=kind,
        source_file=source_file,
        message_id=message_id,
        quote=quote,
        recorded_by=recorded_by,
    )
    final_ts = (occurred_at or msg_ts or '').strip()
    chash = _content_hash(top, actor, kind, summ, repl, norm_rel, str(message_id), quote)

    conn = store.connect(raw_dir)
    try:
        conn.execute('BEGIN IMMEDIATE')
        existing = conn.execute(
            'SELECT content_hash FROM decisions WHERE event_id = ?',
            (eid,),
        ).fetchone()
        if existing:
            if existing['content_hash'] == chash:
                action = 'skipped_duplicate'
            else:
                raise ConflictError(
                    f'同号异文冲突：event_id={eid} 已存在且内容不同，禁止覆盖旧记录，请使用新编号或人工裁定'
                )
        else:
            now_iso = dt.datetime.now().isoformat(timespec='seconds')
            conn.execute(
                """
                INSERT INTO decisions (
                    event_id, project_id, topic, actor, kind, summary, replaces,
                    source_file, message_id, quote, occurred_at, recorded_by,
                    content_hash, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    eid,
                    project_id,
                    top,
                    actor,
                    kind,
                    summ,
                    repl,
                    norm_rel,
                    str(message_id).strip(),
                    quote.strip(),
                    final_ts,
                    recorded_by.strip(),
                    chash,
                    now_iso,
                ),
            )
            action = 'inserted'
        states = _snapshot(conn, refresh=True)
        conn.commit()
    finally:
        conn.close()

    export_ledger(raw_dir, states)
    cur = next((s for s in states if s['event_id'] == eid), None)
    return {'action': action, 'decision': cur}


def add_dependency(raw_dir: Path, decision_id: str, target_type: str, target_ref: str, recorded_by: str) -> dict:
    """Link an artifact or entity to a confirmed decision without changing its evidence."""
    _check_recorder(recorded_by)
    ref = target_ref.strip().replace('\\', '/')
    if (not re.fullmatch(r'[a-z][a-z0-9_-]*', target_type)
            or not ref or PureWindowsPath(ref).anchor or '..' in ref.split('/')
            or not ref.isprintable() or store.redact(ref) != ref):
        raise DecisionError('依赖目标需为有效类型和项目相对路径或脱敏标识')
    conn = store.connect(raw_dir)
    try:
        conn.execute('BEGIN IMMEDIATE')
        if not conn.execute(
            "SELECT 1 FROM decisions WHERE event_id=? AND kind='confirmed' AND actor='user'", (decision_id,)
        ).fetchone():
            raise DecisionError('只能关联已登记的用户决定')
        conn.execute(
            "INSERT OR IGNORE INTO decision_deps(decision_id,target_type,target_ref,status) VALUES (?,?,?,'current')",
            (decision_id, target_type, ref),
        )
        states = _snapshot(conn, refresh=True)
        conn.commit()
    finally:
        conn.close()
    export_ledger(raw_dir, states)
    return next(s for s in states if s['event_id'] == decision_id)


def compute_states(raw_dir: Path) -> list:
    conn = store.connect(raw_dir)
    try:
        conn.execute('BEGIN')
        return _snapshot(conn)
    finally:
        conn.close()


def _snapshot(conn, refresh=False):
    """Compute decision and dependency states in the same transaction."""
    rows = [dict(r) for r in conn.execute('SELECT * FROM decisions ORDER BY topic, event_id')]
    deps = collections.defaultdict(list)
    for dep in conn.execute('SELECT * FROM decision_deps ORDER BY decision_id, target_type, target_ref'):
        deps[dep['decision_id']].append(dict(dep))

    by_id = {r['event_id']: r for r in rows}
    replacers = collections.defaultdict(list)
    for r in rows:
        if r['kind'] in USER_ACTIONS and r['actor'] == 'user' and r['replaces']:
            replacers[r['replaces']].append(r['event_id'])

    cycle_ids = set()
    for r in rows:
        if r['kind'] not in USER_ACTIONS or not r['replaces']:
            continue
        visited = []
        cur = r['event_id']
        while cur and cur in by_id:
            if cur in visited:
                idx = visited.index(cur)
                cycle_ids.update(visited[idx:])
                break
            visited.append(cur)
            nxt = by_id[cur]['replaces']
            if not nxt or by_id[cur]['kind'] not in USER_ACTIONS:
                break
            cur = nxt

    out = []
    for r in rows:
        eid = r['event_id']
        kind = r['kind']
        repl = r['replaces']
        reasons = []
        status = ''
        superseded_by = []

        if kind == 'proposal':
            status = 'pending'
        elif kind == 'fact_unverified':
            status = 'unverified'
        elif kind in USER_ACTIONS:
            if eid in cycle_ids:
                reasons.append('检测到循环替代关系，暂停自动选择')
            if repl:
                target = by_id.get(repl)
                if not target:
                    reasons.append(f'找不到被替代目标 {repl}')
                elif target['project_id'] != r['project_id']:
                    reasons.append('禁止跨项目替代')
                elif target['topic'] != r['topic']:
                    reasons.append(f'跨主题替代（{r["topic"]} -> {target["topic"]}）')
                elif target['kind'] != 'confirmed':
                    reasons.append(f'被替代目标 {repl} 不是已确认决定（当前类型 {target["kind"]}）')
                if len(replacers[repl]) > 1:
                    rivals = ', '.join(sorted(replacers[repl]))
                    reasons.append(f'多条决定同时替代 {repl}（{rivals}），请用户裁定')

            valid_children = [
                cid
                for cid in sorted(replacers.get(eid, []))
                if kind == 'confirmed' and cid not in cycle_ids and by_id[cid]['topic'] == r['topic']
                and by_id[cid]['project_id'] == r['project_id']
            ]
            if len(valid_children) > 1:
                reasons.append(f'存在多条并发新决定（{", ".join(valid_children)}）同时替代本条，请用户裁定')

            if reasons:
                status = 'conflict'
            elif kind == 'retracted':
                status = 'retracted'
            elif valid_children:
                status = 'retracted' if by_id[valid_children[0]]['kind'] == 'retracted' else 'superseded'
                superseded_by = valid_children
            else:
                status = 'active'

        enriched = dict(r)
        enriched['status'] = status
        enriched['superseded_by'] = superseded_by
        enriched['conflict_reason'] = '；'.join(reasons)
        enriched['dependencies'] = deps[eid]
        dep_status = {'active': 'current', 'conflict': 'conflict'}.get(status, 'stale')
        for dep in deps[eid]:
            if refresh and dep['status'] != dep_status:
                conn.execute(
                    'UPDATE decision_deps SET status=? WHERE decision_id=? AND target_type=? AND target_ref=?',
                    (dep_status, eid, dep['target_type'], dep['target_ref']),
                )
            dep['status'] = dep_status
        out.append(enriched)

    return out


STATUS_LABELS = {
    'active': '现行',
    'retracted': '已撤回',
    'superseded': '历史',
    'pending': '待确认',
    'unverified': '待核实',
    'conflict': '冲突待裁定',
}


def _relation(s, *, incoming=False):
    # A replacement can itself be withdrawn later. The two edges differ.
    return '撤回' if s['status' if incoming else 'kind'] == 'retracted' else '替代'


def _dependency_line(dep):
    return f"{DEPENDENCY_LABELS[dep['status']]} · {dep['target_type']} · {dep['target_ref']}"


def export_ledger(raw_dir: Path, states: list = None) -> Path:
    if states is None:
        states = compute_states(raw_dir)
    dest = ledger_path_for(raw_dir)
    counts = collections.Counter(s['status'] for s in states)
    lines = [
        '# 本地记忆 · 正式决定账本',
        '',
        f'共登记 **{len(states)}** 条记录：现行 **{counts["active"]}** 条｜冲突 **{counts["conflict"]}** 条｜待确认 **{counts["pending"]}** 条｜待核实 **{counts["unverified"]}** 条｜历史 **{counts["superseded"]}** 条｜已撤回（含撤回事件） **{counts["retracted"]}** 条。',
        '',
        '> 本文件由 `decisions.py` 根据 `memory.sqlite` 自动生成；每条记录均经本地原文核验。项目约定由主模型登记。名称过滤无法认证调用者身份。',
        '',
    ]

    if not states:
        lines.append('（当前尚无已登记的正式决定。）')
    else:
        for group_key, heading in [
            ('conflict', '## ⚠️ 冲突待用户裁定'),
            ('active', '## ✅ 现行生效决定'),
            ('pending', '## 🕒 待确认建议（AI 提出，尚未经用户确认）'),
            ('unverified', '## ❓ 待核实事实'),
            ('retracted', '## 已撤回决定及撤回事件'),
            ('superseded', '## 🗂️ 历史已替代决定（保留可追溯）'),
        ]:
            items = [s for s in states if s['status'] == group_key]
            if not items:
                continue
            lines.append(heading)
            lines.append('')
            for s in items:
                rel_link = s['source_file'] if raw_dir.name == 'raw' else Path(s['source_file']).name
                extra = []
                if s['replaces']:
                    extra.append(f"{_relation(s)} `{s['replaces']}`")
                if s['superseded_by']:
                    extra.append(f"已被 `{','.join(s['superseded_by'])}` {_relation(s, incoming=True)}")
                if s['conflict_reason']:
                    extra.append(f"冲突原因：{s['conflict_reason']}")
                extra_txt = ('｜' + '；'.join(extra)) if extra else ''
                lines.append(
                    f"- **[{s['event_id']}]({rel_link})**（{s['topic']}｜{STATUS_LABELS[s['status']]}{extra_txt}）：{s['summary']}"
                )
                lines.append(
                    f"  - 原话依据（`{s['source_file']} #{s['message_id']}`，{s['occurred_at'][:19]}，登记：{s['recorded_by']}）：「{s['quote']}」"
                )
                for dep in s['dependencies']:
                    lines.append(f"  - {_dependency_line(dep)}")
            lines.append('')

    content = '\n'.join(lines).rstrip() + '\n'
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not dest.exists() or dest.read_text(encoding='utf-8') != content:
        with tempfile.NamedTemporaryFile(
            mode='w', dir=dest.parent, delete=False, encoding='utf-8'
        ) as tf:
            tf.write(content)
        os.replace(tf.name, dest)
    return dest


def validate_ledger(raw_dir: Path) -> list:
    errors = []
    states = compute_states(raw_dir)
    for s in states:
        try:
            verify_evidence(
                raw_dir,
                actor=s['actor'],
                kind=s['kind'],
                source_file=s['source_file'],
                message_id=s['message_id'],
                quote=s['quote'],
                recorded_by=s['recorded_by'],
            )
        except DecisionError as exc:
            errors.append(f"{s['event_id']}: {exc}")

    lpath = ledger_path_for(raw_dir)
    if not lpath.exists():
        errors.append(f'缺少决定账本文件：{lpath.name}')
    else:
        md = lpath.read_text(encoding='utf-8')
        m_cnt = re.search(r'共登记 \*\*(\d+)\*\* 条记录', md)
        if not m_cnt or int(m_cnt.group(1)) != len(states):
            errors.append(f'决定账本总数与数据库不一致（DB={len(states)}）')
        for link_target in re.findall(r'\]\(([^)]+\.json)\)', md):
            target_path = (lpath.parent / link_target).resolve()
            if not target_path.is_file():
                errors.append(f'决定账本坏链接：{link_target}')
    return errors


def _direct_match(label: str, query: str) -> bool:
    # ASCII IDs can adjoin Chinese prose, but not a longer ASCII identifier.
    left = r'(?<![A-Za-z0-9_])' if label[:1].isascii() else ''
    right = r'(?![A-Za-z0-9_])' if label[-1:].isascii() else ''
    return bool(label and re.search(left + re.escape(label) + right, query))


def relevant_decisions(raw_dir: Path, q: str, max_items: int = 8) -> list:
    states = compute_states(raw_dir)
    if not states:
        return []

    q_terms = store.extract_terms(q, drop_stop=True)
    q_keys = set(q_terms.keys())
    want_history = bool(re.search(r'历史|之前|旧|回看|替代|原来|最初|为什么改', q or ''))

    def score_item(s: dict) -> float:
        if not q_keys:
            return 0.0
        txt = f"{s['event_id']} {s['topic']} {s['summary']} {s['quote']}"
        t = store.extract_terms(txt, drop_stop=True)
        return float(sum(1 for k in q_keys if k in t))

    conflicts = [s for s in states if s['status'] == 'conflict']
    actives = [s for s in states if s['status'] == 'active']
    pendings = [s for s in states if s['status'] == 'pending']
    histories = [s for s in states if s['status'] == 'superseded']

    chosen = []
    chosen_ids = set()

    def add_entry(s: dict):
        if s['event_id'] in chosen_ids:
            return
        chosen_ids.add(s['event_id'])
        chosen.append(s)

    for s in conflicts:
        add_entry(s)

    if len(actives) <= max_items:
        for s in sorted(actives, key=lambda x: (-score_item(x), x['event_id'])):
            add_entry(s)
    else:
        ranked_a = sorted(actives, key=lambda x: (-score_item(x), x['occurred_at']))
        for s in ranked_a[:max_items]:
            if score_item(s) > 0 or len(chosen) < 3:
                add_entry(s)

    for s in pendings:
        if score_item(s) > 0 or len(states) <= 5:
            add_entry(s)

    if want_history:
        for s in histories:
            if score_item(s) > 0:
                add_entry(s)

    # One hop only: include affected artifacts when querying either endpoint.
    by_id = {s['event_id']: s for s in states}
    for s in states:
        direct = _direct_match(s['topic'], q) or _direct_match(s['event_id'], q) or any(
            _direct_match(dep['target_ref'], q.replace('\\', '/')) for dep in s['dependencies']
        )
        if direct or (s['status'] == 'retracted' and score_item(s) > 0):
            add_entry(s)
            for successor in s['superseded_by']:
                add_entry(by_id[successor])
        if s['dependencies'] and score_item(s) > 0:
            add_entry(s)
    for s in chosen.copy():
        previous = by_id.get(s['replaces'])
        if previous and (previous['dependencies'] or s['kind'] == 'retracted'):
            add_entry(previous)

    if not chosen:
        return []

    lines = []
    for s in chosen:
        tag = STATUS_LABELS[s['status']]
        meta = [f"{s['event_id']}｜{s['topic']}｜{tag}"]
        if s['replaces']:
            meta.append(f"{_relation(s)} {s['replaces']}")
        if s['superseded_by']:
            meta.append(f"已被 {','.join(s['superseded_by'])} {_relation(s, incoming=True)}")
        if s['conflict_reason']:
            meta.append(f"⚠ {s['conflict_reason']}")
        body = f"{s['summary']}（原话依据：「{s['quote']}」｜{s['source_file']} #{s['message_id']}）"
        lines.append([' · '.join(meta), body])
        for dep in s['dependencies']:
            lines.append([f"依赖 {s['event_id']}", _dependency_line(dep)])

    return [('⭐ 正式决定与状态（已核验原文，永不截断）', lines)]


def main():
    paths.configure_cli()
    ap = argparse.ArgumentParser(description='Manage verified main-model decisions in local memory.')
    sub = ap.add_subparsers(dest='cmd')

    p_add = sub.add_parser('add', help='Record a verified decision (main model only)')
    p_add.add_argument('--id', required=True, dest='event_id')
    p_add.add_argument('--topic', required=True)
    p_add.add_argument('--actor', required=True, choices=['user', 'ai'])
    p_add.add_argument('--kind', required=True, choices=sorted(VALID_KINDS))
    p_add.add_argument('--summary', required=True)
    p_add.add_argument('--source', required=True, dest='source_file')
    p_add.add_argument('--msg', required=True, dest='message_id')
    p_add.add_argument('--quote', required=True)
    p_add.add_argument('--by', required=True, dest='recorded_by')
    p_add.add_argument('--replaces', default='')

    p_dep = sub.add_parser('depend', help='Link an artifact to a confirmed decision')
    p_dep.add_argument('--id', required=True)
    p_dep.add_argument('--type', required=True)
    p_dep.add_argument('--ref', required=True)
    p_dep.add_argument('--by', required=True)

    sub.add_parser('list', help='List all decisions with computed states')
    sub.add_parser('validate', help='Verify all links, counts, and verbatim quotes')
    sub.add_parser('export', help='Regenerate decisions_ledger.md from SQLite')

    args = ap.parse_args()
    rdir = paths.raw_dir()
    if args.cmd == 'add':
        res = record_decision(
            rdir,
            event_id=args.event_id,
            topic=args.topic,
            actor=args.actor,
            kind=args.kind,
            summary=args.summary,
            source_file=args.source_file,
            message_id=args.message_id,
            quote=args.quote,
            recorded_by=args.recorded_by,
            replaces=args.replaces,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
    elif args.cmd == 'depend':
        state = add_dependency(rdir, args.id, args.type, args.ref, args.by)
        print(json.dumps(state, ensure_ascii=False, indent=2))
    elif args.cmd == 'validate':
        errs = validate_ledger(rdir)
        if errs:
            print(json.dumps({'ok': False, 'errors': errs}, ensure_ascii=False, indent=2))
            sys.exit(1)
        print(json.dumps({'ok': True, 'count': len(compute_states(rdir))}, ensure_ascii=False))
    elif args.cmd == 'export':
        p = export_ledger(rdir)
        print(str(p))
    else:
        print(json.dumps(compute_states(rdir), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
