"""Interactive standalone demo using pure fictional graduation-thesis conversations.

Run:
    python3 demo.py
"""
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / 'src'))
import decisions
import links
import store


def run_demo():
    with tempfile.TemporaryDirectory() as tmp:
        raw_dir = Path(tmp) / 'raw'
        raw_dir.mkdir()

        print('=== 1. 写入 3 份虚构的毕业论文跨端会话（模拟 Mac → Windows 换 AI 接力）===')
        sessions = {
            's1.json': (
                {
                    'u1': ['2026-12-20T10:00:00Z', '用户', '你是「05｜毕业论文工作流」。先选实验方案 A 作为初稿，样本量暂定 60。'],
                    'a1': ['2026-12-20T10:00:30Z', '助手', '明白，已先按实验方案 A（样本量 60）记录初稿思路。'],
                },
                {'u1': 't1', 'a1': 't1'},
            ),
            's2.json': (
                {
                    'u2': ['2026-12-20T11:30:00Z', '用户', '导师反馈后，我正式确认改用实验方案 B 替代方案 A，并把样本量提高到 120。'],
                    'a2': ['2026-12-20T11:30:45Z', '助手', '收到！已确认采用实验方案 B 替代方案 A（样本量 120）。后续写论文方法章节均以方案 B 为准，真实实验数据不可编造。'],
                },
                {'u2': 't2', 'a2': 't2'},
            ),
            's3.json': (
                {
                    'u3': ['2026-12-20T14:00:00Z', '用户', '还有其他备选方案吗？'],
                    'a3': ['2026-12-20T14:00:30Z', '助手', '我建议也可以试试实验方案 C（引入对照组），但需要你进一步确认后再决定是否采用。'],
                },
                {'u3': 't3', 'a3': 't3'},
            ),
        }
        for fname, (rows, ids) in sessions.items():
            f = raw_dir / fname
            links.write(f, rows)
            links.build(f, rows, ids)

        sync_stats = store.sync_index(raw_dir)
        print('SQLite 增量建库完成：', sync_stats)

        print('\n=== 2. 主模型登记正式决定（本地程序强制逐字核验用户原话）===')
        decisions.record_decision(
            raw_dir,
            event_id='A',
            topic='实验方案',
            actor='user',
            kind='confirmed',
            summary='初稿暂选实验方案 A（样本量 60）',
            source_file='raw/s1.json',
            message_id='u1',
            quote='先选实验方案 A 作为初稿，样本量暂定 60',
            recorded_by='Demo-Main-Model',
        )
        decisions.add_dependency(raw_dir, 'A', 'draft', 'docs/method.md', 'Demo-Main-Model')
        decisions.record_decision(
            raw_dir,
            event_id='B',
            topic='实验方案',
            actor='user',
            kind='confirmed',
            summary='正式采用实验方案 B 替代方案 A（样本量 120）',
            replaces='A',
            source_file='raw/s2.json',
            message_id='u2',
            quote='我正式确认改用实验方案 B 替代方案 A，并把样本量提高到 120',
            recorded_by='Demo-Main-Model',
        )
        decisions.record_decision(
            raw_dir,
            event_id='C',
            topic='实验方案',
            actor='ai',
            kind='proposal',
            summary='AI 建议考虑实验方案 C（尚未经用户确认）',
            source_file='raw/s3.json',
            message_id='a3',
            quote='我建议也可以试试实验方案 C（引入对照组）',
            recorded_by='Demo-Main-Model',
        )

        print('\n--- 自动生成的正式决定账本（decisions_ledger.md）---')
        print(decisions.ledger_path_for(raw_dir).read_text(encoding='utf-8'))

        print('=== 3. 验证登记规则会拒绝已知的小模型自报名 ===')
        try:
            decisions.record_decision(
                raw_dir,
                event_id='ILLEGAL',
                topic='实验方案',
                actor='user',
                kind='confirmed',
                summary='自报名过滤测试',
                source_file='raw/s2.json',
                message_id='u2',
                quote='我正式确认改用实验方案 B 替代方案 A',
                recorded_by='Qwen2.5-1.5B',
            )
        except decisions.DecisionError as exc:
            print('已成功拦截：', exc)

        print('\n=== 4. 模拟换到新 AI 窗口后提问，查看自动组装的「记忆餐盘」===')
        for q in ['继续写论文的实验方案和方法章节', '回看之前被替代的历史实验方案', '先做第一步吧']:
            picks = store.query_memory(q, raw_dir)
            print(f'\n>>> 用户新提问：{q}')
            if not picks:
                print('（无相关记忆，已拒答防噪声）')
            else:
                for title, parts in picks:
                    print(f'  [{title}]')
                    for label, content in parts:
                        print(f'    - {label}: {content[:120]}' + ('…' if len(content) > 120 else ''))

        print('\n=== 5. 撤回方案 B，核对两份稿件 ===')
        decisions.add_dependency(raw_dir, 'B', 'ppt', 'slides/defense.md', 'Demo-Main-Model')
        withdrawal = '撤回方案 B，暂时不确定新方案。'
        links.write(raw_dir / 's4.json', {'u4': ['2026-12-20T15:00:00Z', '用户', withdrawal]})
        decisions.record_decision(
            raw_dir, event_id='R', topic='实验方案', actor='user', kind='retracted',
            summary='撤回 B，暂不采用其他方案', replaces='B', source_file='raw/s4.json',
            message_id='u4', quote=withdrawal, recorded_by='Demo-Main-Model',
        )
        for state in decisions.compute_states(raw_dir):
            if state['dependencies']:
                print(state['event_id'], decisions.STATUS_LABELS[state['status']], state['dependencies'])

        print('\n=== 6. 账本自检（核对文件链接、总数与原话一致性）===')
        errs = decisions.validate_ledger(raw_dir)
        print('校验结果：', '✅ 全部通过' if not errs else f'❌ 发现异常：{errs}')


if __name__ == '__main__':
    run_demo()
