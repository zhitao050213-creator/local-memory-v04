"""Evidence links only. A matching label is not a verified decision."""
import re

import config as cfg

LABEL = re.compile(r'方案[ \t]*[A-Za-z0-9_-]+|\[\[([^\[\]\n]+)\]\]')
GENERIC = re.compile(
    r'(?:请问|请|给我|告诉我|解释一下|介绍一下|这个|它|一下|的|是|什么|怎么|如何|'
    r'运作|运行|工作|实现|基本|具体|原理|机制|方式|流程|[？?！!。，,\s])+'
)


def labels(text):
    for match in LABEL.finditer(text):
        label = match.group(1) or match.group()
        if 0 < len(label.strip()) <= cfg.ENTITY_LIMIT:
            yield ''.join(label.casefold().split())


def index_turn(conn, row):
    text = row['prompt_clean'] + '\n' + row['answer_clean']
    conn.executemany(
        "INSERT OR IGNORE INTO entity_edges(src, rel, dst, source_turn_uid) VALUES (?, 'mention', ?, ?)",
        ((key, row['turn_uid'], row['turn_uid']) for key in set(labels(text)))
    )


def refresh(conn, changed):
    version = LABEL.pattern + str(cfg.ENTITY_LIMIT)
    fresh = conn.execute("SELECT 1 FROM meta WHERE key='entity_version' AND value=?", (version,)).fetchone()
    if not fresh:
        conn.execute('DELETE FROM entity_edges')
        conn.execute("INSERT OR REPLACE INTO meta VALUES ('entity_version', ?)", (version,))
    elif not changed:
        return
    conn.execute('DELETE FROM turn_files WHERE turn_uid NOT IN (SELECT turn_uid FROM turns)')
    sql = "SELECT turn_uid,prompt_clean,answer_clean FROM turns WHERE category='normal'"
    if fresh:
        for sid in changed:
            for row in conn.execute(sql + ' AND session_id=?', (sid,)):
                index_turn(conn, row)
    else:
        for row in conn.execute(sql):
            index_turn(conn, row)


def related(conn, query):
    keys = sorted(set(labels(query)))[:cfg.EDGE_LIMIT]
    if not keys:
        return []
    marks = ','.join('?' for _ in keys)
    return conn.execute(
        f"""SELECT DISTINCT t.* FROM entity_edges e JOIN turns t ON t.turn_uid=e.dst
            WHERE e.src IN ({marks}) AND e.rel='mention' AND t.category='normal'
            ORDER BY t.ts DESC, t.turn_uid LIMIT ?""", (*keys, cfg.EDGE_LIMIT)
    ).fetchall()


def files(conn, uid):
    return [r[0] for r in conn.execute('SELECT path FROM turn_files WHERE turn_uid=? ORDER BY path', (uid,))]
