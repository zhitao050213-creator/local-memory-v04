"""Unified standalone regression test suite for WeaveDesk memory (macOS / Linux / Windows)."""
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'src'))
import bridge
import decisions as dec
import dsh_adapter
import links
import store


def _make_turn(rows, ids, turn_id, t_u, u_text, t_a, a_text):
    uk = f'{turn_id}_u'
    ak = f'{turn_id}_a'
    rows[uk] = [t_u, '用户', u_text]
    rows[ak] = [t_a, '助手', a_text]
    ids[uk] = turn_id
    ids[ak] = turn_id


def test_links_chain():
    with tempfile.TemporaryDirectory() as tmp:
        raw_dir = Path(tmp) / 'raw'
        raw_dir.mkdir()
        rows = {
            '1': ['01', '用户', '第一个问题'],
            '2': ['02', '进度', '进行中'],
            '3': ['03', '助手', '答复'],
            '4': ['04', '用户', '你的答复不对'],
            '5': ['05', '助手', '修改'],
        }
        for client in ('agy-test', 'codex-test'):
            f = raw_dir / (client + '.json')
            ids = {'1': 'x', '3': 'x', '4': 'y', '5': 'y'}
            t = links.build(f, rows, ids)
            assert len(t) == 2 and t[0]['next_user'] == ['4']
            assert t == links.build(f, rows, ids)
            m = links.linked(f, rows)
            assert '2' not in m
            assert [x[0] for x in links.display(m['4'], rows, True)] == ['1', '3', '4', '5']
            assert [x[0] for x in links.display(m['3'], rows)] == ['1', '3', '4']


def test_redaction_and_cleanup():
    raw = '说明：无需 API Key，真密钥 sk-abcdef1234567890abcd 和 https://example.com/a?token=SECRET12345&q=1'
    clean = store.redact(raw)
    assert '无需 API Key' in clean
    assert 'sk-abcdef1234567890abcd' not in clean and '[已脱敏密钥]' in clean
    assert 'SECRET12345' not in clean and 'token=[已脱敏]' in clean
    url = '参考 https://arxiv.org/search/?query=memory&searchtype=all'
    assert store.redact(url) == url
    assert store.is_opt_out('不带记忆 帮我润色')
    assert not store.is_opt_out('帮我查热记忆')

    looped = '普通程序，热读，温读，冷读，普通程序，热读，温读，冷读'
    assert store.clean_qwen_text(looped).count('热读') == 1


def test_store_v04_recall():
    with tempfile.TemporaryDirectory() as tmp:
        raw_dir = Path(tmp).resolve() / 'raw'
        raw_dir.mkdir()

        rows1, ids1 = {}, {}
        _make_turn(
            rows1,
            ids1,
            't1',
            '2026-12-23T12:46:00Z',
            '你是「03｜上下文与记忆工程」。我想按热记忆、温记忆、冷记忆分层，在 Antigravity 上也能接续。',
            '2026-12-23T12:47:00Z',
            '明白。头名热记忆保留较长原文：' + '关键参数与设计步骤。' * 160 + '末尾保留完整结论。',
        )
        _make_turn(
            rows1,
            ids1,
            't2',
            '2026-12-23T16:40:00Z',
            '仅用于虚构跨端接续测试。代号 SMOKE999。',
            '2026-12-23T16:40:30Z',
            'SMOKE999 已收到。',
        )
        f1 = raw_dir / '11111111-1111-1111-1111-111111111111.json'
        links.write(f1, rows1)
        links.build(f1, rows1, ids1)

        rows2, ids2 = {}, {}
        _make_turn(
            rows2,
            ids2,
            'e1',
            '2026-12-23T18:00:00Z',
            '你是「06｜工程开发与测试」。帮我运行 pytest 回归测试。',
            '2026-12-23T18:01:00Z',
            '06 工程窗测试全部通过。',
        )
        f2 = raw_dir / '22222222-2222-2222-2222-222222222222.json'
        links.write(f2, rows2)
        links.build(f2, rows2, ids2)

        rows3 = {
            '0': [
                '2026-12-23T19:00:00Z',
                '用户',
                '你是「03｜上下文与记忆工程」。按原有八窗分工恢复的独立分窗。本次仅做窗口迁移恢复与上下文对齐。',
            ],
            '5': ['2026-12-23T19:01:00Z', '助手', '已对齐上下文，进入待命状态。'],
        }
        f3 = raw_dir / 'agy-33333333-3333-3333-3333-333333333333.json'
        links.write(f3, rows3)
        links.build(f3, rows3)

        assert store.sync_index(raw_dir)['updated'] == 3
        assert store.sync_index(raw_dir)['updated'] == 0

        # Noise isolation
        assert not store.query_memory('SMOKE999 虚构跨端', raw_dir)

        # Voice typo normalization + primary hot 2500-char allowance
        picks = store.query_memory('热机和温季在 Antiquity 怎么分层', raw_dir)
        assert picks and '热记忆 ·' in picks[0][0]
        assert len(json.dumps(picks[0], ensure_ascii=False)) > 1500

        # Short ambiguous prompt rejection
        for noisy in ('先做第一步和第二步吧。', '对，就按这个方案改', '好的', 'b'):
            assert store.query_memory(noisy, raw_dir) == []

        # Window-aware continuation
        p_cont = store.query_memory(
            '接着上次继续做', raw_dir, current_session_id='33333333-3333-3333-3333-333333333333'
        )
        assert p_cont and '03记忆' in p_cont[0][0]


def test_decisions_abc_guards_and_conflicts():
    with tempfile.TemporaryDirectory() as tmp:
        raw_dir = Path(tmp).resolve() / 'raw'
        raw_dir.mkdir()

        for fname, rows, ids in [
            (
                's1.json',
                {
                    'u1': ['2026-12-20T10:00:00Z', '用户', '先选实验方案 A 作为初稿。'],
                    'a1': ['2026-12-20T10:00:30Z', '助手', '好的。'],
                },
                {'u1': 't1', 'a1': 't1'},
            ),
            (
                's2.json',
                {
                    'u2': ['2026-12-20T11:00:00Z', '用户', '确认用实验方案 B 替代方案 A。'],
                    'a2': ['2026-12-20T11:00:30Z', '助手', '收到。'],
                },
                {'u2': 't2', 'a2': 't2'},
            ),
            (
                's3.json',
                {
                    'u3': ['2026-12-20T12:00:00Z', '用户', '还有其他建议吗？'],
                    'a3': ['2026-12-20T12:00:30Z', '助手', '建议试试实验方案 C，等待你确认。'],
                },
                {'u3': 't3', 'a3': 't3'},
            ),
        ]:
            f = raw_dir / fname
            links.write(f, rows)
            links.build(f, rows, ids)
        store.sync_index(raw_dir)

        events = [
            dict(
                event_id='A',
                topic='实验方案',
                actor='user',
                kind='confirmed',
                summary='初稿采用方案 A',
                source_file='raw/s1.json',
                message_id='u1',
                quote='先选实验方案 A 作为初稿',
                recorded_by='Main-Model',
            ),
            dict(
                event_id='B',
                topic='实验方案',
                actor='user',
                kind='confirmed',
                summary='确认采用方案 B 替代 A',
                replaces='A',
                source_file='raw/s2.json',
                message_id='u2',
                quote='确认用实验方案 B 替代方案 A',
                recorded_by='Main-Model',
            ),
            dict(
                event_id='C',
                topic='实验方案',
                actor='ai',
                kind='proposal',
                summary='AI 建议实验方案 C',
                source_file='raw/s3.json',
                message_id='a3',
                quote='建议试试实验方案 C，等待你确认',
                recorded_by='Main-Model',
            ),
        ]

        # Out-of-order import + reverse idempotent re-import
        for ev in [events[2], events[1], events[0]]:
            assert dec.record_decision(raw_dir, **ev)['action'] == 'inserted'
        ledger1 = dec.ledger_path_for(raw_dir).read_text(encoding='utf-8')
        for ev in reversed(events):
            assert dec.record_decision(raw_dir, **ev)['action'] == 'skipped_duplicate'
        assert dec.ledger_path_for(raw_dir).read_text(encoding='utf-8') == ledger1
        assert dec.validate_ledger(raw_dir) == []

        st = {s['event_id']: s for s in dec.compute_states(raw_dir)}
        assert st['A']['status'] == 'superseded' and st['B']['status'] == 'active' and st['C']['status'] == 'pending'

        # Top-of-context pinning
        picks = store.query_memory('继续写实验方案', raw_dir)
        assert picks and '正式决定与状态' in picks[0][0]
        blob = json.dumps(picks[0], ensure_ascii=False)
        assert 'B｜实验方案｜现行' in blob and 'C｜实验方案｜待确认' in blob

        # Small model blocked
        try:
            dec.record_decision(raw_dir, **{**events[0], 'event_id': 'Q1', 'recorded_by': 'qwen-1.5b'})
            raise AssertionError('Expected small-model rejection')
        except dec.DecisionError:
            pass

        # Same-ID tampering blocked
        try:
            dec.record_decision(raw_dir, **{**events[1], 'summary': '篡改内容'})
            raise AssertionError('Expected ConflictError')
        except dec.ConflictError:
            pass

        # Concurrent replacement conflict
        dec.record_decision(
            raw_dir,
            event_id='B2',
            topic='实验方案',
            actor='user',
            kind='confirmed',
            summary='另一条也替代 A',
            replaces='A',
            source_file='raw/s2.json',
            message_id='u2',
            quote='确认用实验方案 B 替代方案 A',
            recorded_by='Main-Model',
        )
        st2 = {s['event_id']: s for s in dec.compute_states(raw_dir)}
        assert st2['B']['status'] == 'conflict' and st2['B2']['status'] == 'conflict'


def test_bridge_roundtrip():
    with tempfile.TemporaryDirectory() as tmp:
        td = Path(tmp).resolve()
        proj = td / 'myproj'
        proj.mkdir()
        ddir = td / 'memdata'
        old_env = (
            os.environ.get('MEMORY_PROJECT_ROOT'),
            os.environ.get('MEMORY_DATA_DIR'),
            os.environ.get('HOME'),
            os.environ.get('USERPROFILE'),
        )
        try:
            os.environ['MEMORY_PROJECT_ROOT'] = str(proj)
            os.environ['MEMORY_DATA_DIR'] = str(ddir)
            os.environ['HOME'] = os.environ['USERPROFILE'] = str(td)
            sid = '12345678-1234-1234-1234-123456789abc'
            tpath = td / '.gemini/antigravity/brain' / sid / '.system_generated/logs/transcript.jsonl'
            tpath.parent.mkdir(parents=True)
            q = '同义词 本地小模型'
            tpath.write_text(
                '\n'.join(
                    json.dumps(dict(step_index=i, created_at='2026-12-24T00:00:00Z', type=t, source=s, content=v))
                    for i, (t, s, v) in enumerate(
                        [
                            ('USER_INPUT', 'USER_EXPLICIT', q),
                            ('PLANNER_RESPONSE', 'MODEL', '孤立回传验证成功'),
                        ]
                    )
                ),
                encoding='utf-8',
            )
            ev = dict(
                hookEventName='PreInvocation',
                cwd=str(proj),
                lastUserInput=q,
                workspacePaths=[str(proj)],
                conversationId=sid,
                transcriptPath=str(tpath),
                invocationNum=0,
            )
            bridge.queue_turn(ev, q)
            bridge.handle(dict(ev, hookEventName='Stop', fullyIdle=True))
            assert '孤立回传验证成功' in bridge.recall('回传验证')
            assert bridge.handle(dict(ev, invocationNum=1)) == {}
            assert bridge.skipped_followup is True
            assert bridge.handle(dict(ev, lastUserInput='不带记忆 ' + q)) == {}
        finally:
            for k, v in zip(('MEMORY_PROJECT_ROOT', 'MEMORY_DATA_DIR', 'HOME', 'USERPROFILE'), old_env):
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


def test_dsh_adapter():
    with tempfile.TemporaryDirectory() as tmp:
        td = Path(tmp).resolve()
        ws = td / 'my_dsh_workspace'
        arch = ws / '对话工作档案'
        arch.mkdir(parents=True)
        sess = td / 'dsh_sessions'
        sess.mkdir()
        raw_dir = td / 'memdata' / 'raw'

        # 1) Fictional DSH Markdown work archive (with dummy secret to verify redaction)
        (arch / '2026-12-18_毕业论文仿真参数.md').write_text(
            '# 毕业论文仿真参数记录\n\n网格尺寸采用 0.25m，火源功率 5MW，参考密钥 sk-1234567890abcdef1234 应被脱敏。\n',
            encoding='utf-8',
        )
        # 2) Fictional DSH JSONL session log
        (sess / 'session_demo.jsonl').write_text(
            '\n'.join(
                [
                    json.dumps(
                        {
                            'id': 'd1',
                            'role': 'user',
                            'timestamp': '2026-12-20T09:00:00Z',
                            'content': '我确认把论文对照实验的样本量从 60 提高到 120。',
                        },
                        ensure_ascii=False,
                    ),
                    json.dumps(
                        {
                            'id': 'd2',
                            'role': 'assistant',
                            'timestamp': '2026-12-20T09:00:30Z',
                            'content': '明白，已按样本量 120 记录对照实验设计。',
                        },
                        ensure_ascii=False,
                    ),
                ]
            ),
            encoding='utf-8',
        )

        st1 = dsh_adapter.sync_dsh(raw_dir, workspace=ws, sessions_dir=sess)
        assert st1['archives_imported'] == 1 and st1['sessions_imported'] == 1, st1
        # Idempotent second sync imports 0 new files
        st2 = dsh_adapter.sync_dsh(raw_dir, workspace=ws, sessions_dir=sess)
        assert st2['archives_imported'] == 0 and st2['sessions_imported'] == 0, st2

        # Recall from DSH Markdown archive (checks source tag & secret redaction)
        out_md = dsh_adapter.recall_cli('仿真参数 网格尺寸 火源功率', raw_dir)
        assert 'DSH档案' in out_md and '0.25m' in out_md
        assert 'sk-1234567890abcdef1234' not in out_md and '[已脱敏密钥]' in out_md

        # Recall from DSH JSONL session (checks source tag)
        out_sess = dsh_adapter.recall_cli('对照实验 样本量', raw_dir)
        assert 'DSH ·' in out_sess and '120' in out_sess

        # Record a verified decision directly backed by the imported DSH session!
        dsh_files = [f.name for f in raw_dir.glob('dsh-*.json') if not f.name.startswith('dsh-md-')]
        assert len(dsh_files) == 1
        dec.record_decision(
            raw_dir,
            event_id='DSH-DEC-1',
            topic='实验样本量',
            actor='user',
            kind='confirmed',
            summary='论文对照实验样本量定为 120',
            source_file=f'raw/{dsh_files[0]}',
            message_id='d1',
            quote='我确认把论文对照实验的样本量从 60 提高到 120',
            recorded_by='Main-Model',
        )
        out_dec = dsh_adapter.recall_cli('继续写对照实验', raw_dir)
        assert 'DSH-DEC-1｜实验样本量｜现行' in out_dec


def test_v045_fts5_private_and_progressive_lookup():
    import paths

    # 1) Inline <private> & 【私密】 tags redacted in-place without dropping normal text
    msg = '方法章节改用方案B，<private>隐私样本标识P999</private>，另有【私密】敏感备注M888【/私密】已归档。'
    redacted = store.redact(msg)
    assert '方法章节改用方案B' in redacted and '已归档' in redacted
    assert 'P999' not in redacted and 'M888' not in redacted
    assert redacted.count('[已隐藏私密]') == 2

    with tempfile.TemporaryDirectory() as tmp:
        td = Path(tmp).resolve()
        # Cross-platform lock smoke test
        with paths.file_lock(td / '.test.lock'):
            assert (td / '.test.lock').exists()

        raw_dir = td / 'raw'
        raw_dir.mkdir()
        rows, ids = {}, {}
        _make_turn(
            rows,
            ids,
            'p1',
            '2026-12-24T01:00:00Z',
            '先讨论实验方案 A 的基础流程。',
            '2026-12-24T01:01:00Z',
            '方案 A 包含三组对照样本。',
        )
        _make_turn(
            rows,
            ids,
            'p2',
            '2026-12-24T01:05:00Z',
            '改用方案 B，<private>绝密参数Z7766</private>，重点是误差棒规范。',
            '2026-12-24T01:06:00Z',
            '已切换至方案 B 误差棒规范：' + '误差分析与校准记录。' * 180,
        )
        _make_turn(
            rows,
            ids,
            'p3',
            '2026-12-24T01:10:00Z',
            '准备答辩 PPT 大纲。',
            '2026-12-24T01:11:00Z',
            '答辩 PPT 建议 15 页以内。',
        )
        f = raw_dir / '44444444-4444-4444-4444-444444444444.json'
        links.write(f, rows)
        links.build(f, rows, ids)
        store.sync_index(raw_dir)

        conn = store.connect(raw_dir)
        assert store._has_fts5(conn)
        assert conn.execute('SELECT COUNT(*) FROM turns_fts').fetchone()[0] == 3
        conn.execute("UPDATE meta SET value = 'stale_ver' WHERE key = 'fts_dict_ver'")
        conn.commit()
        conn.close()
        store.sync_index(raw_dir)
        conn = store.connect(raw_dir)
        assert conn.execute("SELECT value FROM meta WHERE key = 'fts_dict_ver'").fetchone()[0] == store._fts_dict_version()
        conn.close()

        assert store.query_memory('绝密参数Z7766', raw_dir) == []
        assert store.query_memory('C++ NOT OR AND "引号" * : - 误差棒规范', raw_dir)

        conn = store.connect(raw_dir)
        t_uid = '44444444-4444-4444-4444-444444444444#p3'
        conn.execute("UPDATE turns SET clue = '毕业答辩幻灯片框架' WHERE turn_uid = ?", (t_uid,))
        store.upsert_fts_turn(conn, t_uid)
        conn.commit()
        conn.close()
        clue_hits = store.search_index('幻灯片框架', raw_dir)
        assert clue_hits and clue_hits[0]['turn_uid'] == t_uid

        # A first hot result survives a zero budget on both retrieval paths.
        for include_noise in (False, True):
            hits = store.query_memory(
                '误差棒规范', raw_dir, include_non_normal=include_noise, max_chars=0
            )
            assert len(hits) == 1 and hits[0][0].startswith('热记忆')
            assert '误差棒规范' in str(hits) and '绝密参数Z7766' not in str(hits)

        idx_hits = store.search_index('误差棒规范 方案 B', raw_dir, limit=5)
        assert idx_hits and idx_hits[0]['turn_uid'].endswith('#p2')
        tl = store.get_timeline(idx_hits[0]['turn_uid'], raw_dir, before=1, after=1)
        assert len(tl) == 3 and tl[1]['is_anchor'] is True

        full_turn = store.get_entry(idx_hits[0]['turn_uid'], raw_dir)
        assert '绝密参数Z7766' not in full_turn['prompt'] and '[已隐藏私密]' in full_turn['prompt']
        assert len(full_turn['answer']) > 1500

        raw_msg = store.get_entry(f'raw/{f.name}', raw_dir, '#p2_u')
        assert raw_msg['role'] == '用户' and '绝密参数Z7766' not in raw_msg['content']
        assert 'error' in store.get_entry('../secret.json', raw_dir, '1')


def test_gui_snapshot():
    # Equal scores prefer later messages. Preserve original offsets and heat labels.
    docs = [('标题', '。' * 370 + '误差棒', str(i)) for i in range(10)]
    with tempfile.TemporaryDirectory() as tmp:
        hits = store.search_for_ui('误差棒', Path(tmp), chunk_index=store.build_chunks(docs))
        assert hits == [
            ('热' if rank < 3 else '温', 9 - rank, 300, '。' * 70 + '误差棒')
            for rank in range(8)
        ]


if __name__ == '__main__':
    test_gui_snapshot()
    test_links_chain()
    test_redaction_and_cleanup()
    test_store_v04_recall()
    test_decisions_abc_guards_and_conflicts()
    test_bridge_roundtrip()
    test_dsh_adapter()
    test_v045_fts5_private_and_progressive_lookup()
    print('ALL TESTS PASSED')
