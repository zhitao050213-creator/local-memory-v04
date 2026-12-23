"""Local turn pointers: link user prompts, assistant replies, and following user turns."""
import json
import os
import tempfile
from pathlib import Path

import paths


def write(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, ensure_ascii=False, indent=1)
    if path.exists() and path.read_text(encoding='utf-8') == text:
        return
    with tempfile.NamedTemporaryFile(
        mode='w', dir=path.parent, delete=False, encoding='utf-8'
    ) as f:
        f.write(text)
    os.replace(f.name, path)


def location(path: Path) -> Path:
    return paths.links_dir_for(path.parent) / path.name


def build(path: Path, rows: dict, ids: dict = None) -> list:
    turns = {}
    ag = path.stem.startswith('agy-')
    active = None
    for key in sorted(rows, key=(int if ag else lambda k: rows[k][0])):
        date, role, _ = rows[key]
        if role == '进度':
            continue
        if ag:
            if role == '用户' or active is None:
                active = key
            tid = active
        else:
            tid = (ids or {}).get(key) or key
        t = turns.setdefault(tid, dict(turn=tid, prompts=[], answers=[], next_user=[]))
        t['prompts' if role == '用户' else 'answers'].append(key)
    chain = list(turns.values())
    for a, b in zip(chain, chain[1:]):
        if a['answers'] and b['prompts']:
            a['next_user'] = b['prompts']
            b['previous_turn'] = a['turn']
    write(location(path), chain)
    return chain


def linked(path: Path, rows: dict) -> dict:
    dest = location(path)
    if not dest.exists():
        return {}
    turns = json.loads(dest.read_text(encoding='utf-8'))
    out = {}
    by_id = {t['turn']: t for t in turns}
    for t in turns:
        t['previous'] = by_id.get(t.get('previous_turn'))
        for key in t['prompts'] + t['answers']:
            out[key] = t
    return out


def display(t: dict, rows: dict, reverse: bool = False) -> list:
    parts = []
    if reverse and t.get('previous'):
        for field, label in [('prompts', '上一轮提问'), ('answers', '上一轮 AI 回复')]:
            for k in t['previous'][field]:
                if k in rows:
                    parts.append((k, label, rows[k][2]))
    for field, label in [
        ('prompts', '我的提问'),
        ('answers', 'AI 回复'),
        ('next_user', '下一轮用户原话（可能是反馈，也可能是新任务）'),
    ]:
        for k in t[field]:
            if k in rows:
                parts.append((k, label, rows[k][2]))
    return parts
