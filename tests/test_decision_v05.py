"""Fictional V0.5 withdrawal, dependency, and one-hop acceptance tests."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / 'src'
sys.path.insert(0, str(SRC))
import decisions as dec
import store


class TestDecisions(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.raw = Path(td.name) / 'raw'
        self.raw.mkdir()
        self.rows = {
            'A': ['2026-01-01', '用户', '确认采用方案A'],
            'B': ['2026-01-02', '用户', '改用方案B替代A'],
            'R': ['2026-01-03', '用户', '撤回方案B，暂不设替代'],
            'X': ['2026-01-04', '助手', '建议撤回方案B'],
            'S': ['2026-01-05', '用户', '撤回方案A，暂不设替代'],
        }
        (self.raw / 'paper.json').write_text(json.dumps(self.rows), encoding='utf-8')

    def record(self, key, replaces='', **changes):
        text = self.rows[key][2]
        event = dict(event_id=key, topic='实验方案', actor='user', kind='confirmed' if key in 'AB' else 'retracted',
                     summary=text, quote=text, source_file='paper.json', message_id=key,
                     recorded_by='GPT', replaces=replaces)
        return dec.record_decision(self.raw, **{**event, **changes})

    def statuses(self):
        return {s['event_id']: s['status'] for s in dec.compute_states(self.raw)}

    def test_replacement_and_withdrawal(self):
        self.record('A')
        for kind in ('draft', 'card', 'ppt'):
            dep = dec.add_dependency(self.raw, 'A', kind, f'docs/{kind}.md', 'GPT')
            self.assertTrue(all(d['status'] == 'current' for d in dep['dependencies']))
        self.record('B', 'A')
        self.assertEqual(self.statuses(), {'A': 'superseded', 'B': 'active'})
        blob = str(store.query_memory('继续方案B', self.raw))
        for kind in ('draft', 'card', 'ppt'):
            self.assertIn(f'前提已变更（stale） · {kind} · docs/{kind}.md', blob)
        self.assertIn('B｜实验方案｜现行', str(dec.relevant_decisions(self.raw, 'docs/draft.md')))
        cmd = [sys.executable, '-I', '-B', '-X', 'utf8', str(SRC / 'decisions.py'), '--data-dir', str(self.raw.parent),
               'depend', '--id', 'B', '--ref', 'docs/revised.md', '--type', 'draft', '--by', 'GPT']
        for _ in range(2):
            self.assertEqual(len(json.loads(subprocess.check_output(cmd))['dependencies']), 1)
        self.record('R', 'B')
        self.assertEqual(self.record('R', 'B')['action'], 'skipped_duplicate')
        self.assertEqual(self.statuses(), {'A': 'superseded', 'B': 'retracted', 'R': 'retracted'})
        db = store.connect(self.raw)
        try:
            self.assertEqual(db.execute("SELECT count(*) FROM decision_deps WHERE status='stale'").fetchone()[0], 4)
        finally:
            db.close()
        self.assertIn('已撤回', str(dec.relevant_decisions(self.raw, 'docs/revised.md')))
        self.assertEqual(dec.ledger_path_for(self.raw).read_text(encoding='utf-8').count('前提已变更'), 4)
        self.assertEqual(dec.validate_ledger(self.raw), [])

    def test_conflicts_and_guards(self):
        self.record('A')
        for ref in ('../outside', 'D:/outside', '/outside', '<private>hidden</private>'):
            with self.assertRaises(dec.DecisionError):
                dec.add_dependency(self.raw, 'A', 'draft', ref, 'GPT')
        with self.assertRaises(dec.DecisionError):
            dec.add_dependency(self.raw, 'A', 'draft', 'paper.md', 'Qwen')
        dec.add_dependency(self.raw, 'A', 'draft', 'paper.md', 'GPT')
        for changes in ({'actor': 'ai'}, {'recorded_by': 'Qwen'}, {'quote': '用户从未这样说过'}):
            with self.assertRaises(dec.DecisionError):
                self.record('S', 'A', **changes)
        with self.assertRaises(dec.DecisionError):
            self.record('X', 'A')
        with self.assertRaises(dec.DecisionError):
            self.record('S')
        self.record('S', 'A')
        self.record('B', 'A')
        self.assertEqual(set(self.statuses().values()), {'conflict'})
        self.assertIn('前提冲突待裁定', str(dec.relevant_decisions(self.raw, 'paper.md')))

    def test_ascii_identifier_boundaries(self):
        self.record('A')
        self.record('B', 'A')
        self.record('R', 'B')
        self.assertEqual(dec.relevant_decisions(self.raw, 'AGENT B2 XR'), [])
        self.assertIn('替代 A · 已被 R 撤回', str(dec.relevant_decisions(self.raw, '查B状态')))

    def test_out_of_order(self):
        self.record('S', 'A')
        self.assertEqual(self.statuses(), {'S': 'conflict'})
        self.record('A')
        self.assertEqual(self.statuses(), {'A': 'retracted', 'S': 'retracted'})
        state = dec.add_dependency(self.raw, 'A', 'draft', 'old.md', 'GPT')
        self.assertEqual(state['dependencies'][0]['status'], 'stale')


if __name__ == '__main__':
    unittest.main()
