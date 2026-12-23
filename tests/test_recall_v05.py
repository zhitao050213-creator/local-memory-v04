"""Fictional evidence only. No model required for the default suite."""
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import associations
import config as cfg
import links
import semantic
import store


def write(raw, sid, prompt, answer):
    f = raw / (sid + '.json')
    rows = {'u': ['2026-01-01T00:00:00Z', '用户', prompt],
            'a': ['2026-01-01T00:01:00Z', '助手', answer]}
    links.write(f, rows)
    links.build(f, rows, {'u': 't', 'a': 't'})


def test_generic(raw):
    topics = ['风力发电', '机械钟表', '燃油汽车', '蒸汽机', '制冷机', '液压泵']
    for i, topic in enumerate(topics):
        write(raw, str(i), topic + '的运作原理是什么？', topic + '的工作机制如下。')
    with patch.object(semantic, 'rank', side_effect=AssertionError('unexpected fallback')):
        for suffix in ['运作原理', '工作机制']:
            assert not store.query_memory(suffix, raw)
            for topic in topics:
                hits = store.query_memory(topic + '的' + suffix, raw)
                assert len(hits) == 1 and topic in str(hits), (topic, hits)


def test_entity(raw):
    write(raw, 'a', '方案 A', '旧方法')
    write(raw, 'b', '采用方案 B', '样本量为虚构值 120，[[论文方法]]')
    write(raw, 'b2', '方案 B2', '不可串入')
    write(raw, 'c', '[[论文方法]]', '下一跳内容')
    write(raw, 'd', '<private>方案 B</private>', '不应关联')
    store.sync_index(raw)
    conn = store.connect(raw)
    with conn:
        conn.execute("INSERT INTO turn_files VALUES ('b#t','docs/method.md')")
    conn.close()
    hits = store.query_memory('方案B', raw)
    assert len(hits) == 1 and '120' in str(hits) and 'docs/method.md' in str(hits), hits
    assert all(x not in str(hits) for x in ['旧方法', '不可串入', '下一跳内容', '不应关联'])
    assert '下一跳内容' in str(store.query_memory('[[论文方法]]', raw))
    assert store.get_entry('b#t', raw)['files'] == ['docs/method.md']
    assert not store.query_memory('不带记忆 方案B', raw)
    write(raw, 'b', '方案 D', '已修订')
    assert not store.query_memory('方案B', raw)
    assert 'docs/method.md' in str(store.query_memory('方案D', raw))
    (raw / 'b.json').unlink()
    store.sync_index(raw)
    conn = store.connect(raw)
    assert not associations.files(conn, 'b#t')
    conn.close()


def test_fallback(raw):
    write(raw, 'abc', '校园巴士何时出发', '早上八点开车')
    write(raw, 'def', '红色花朵', '园艺教学')
    q = '通勤班车时刻表'
    assert not store.query_memory(q, raw)
    with patch.dict(os.environ, {cfg.BGE_DIR_ENV: str(raw / 'missing')}):
        assert not store.query_memory(q, raw)
        with patch.object(semantic, 'rank', return_value=['abc#t']) as plugin:
            hits = store.query_memory(q, raw)
            assert '语义候选' in str(hits) and '八点' in str(hits)
            assert store.query_memory('校园巴士', raw)
            assert not store.query_memory('工作机制', raw)
            assert plugin.call_count == 1
    assert semantic.fuse(['a','b'], ['b','c'])[0] == 'b'


if __name__ == '__main__':
    with patch.dict(os.environ, {cfg.BGE_DIR_ENV: ''}):
        for test in [test_generic, test_entity, test_fallback]:
            with tempfile.TemporaryDirectory() as temp:
                raw = Path(temp) / 'raw'
                test(raw)
    print('V0.5 retrieval OK')
    # Explicit opt-in: run a small real ONNX smoke test when a model directory is supplied.
    if os.getenv(cfg.BGE_DIR_ENV):
        with tempfile.TemporaryDirectory() as temp:
            raw = Path(temp) / 'raw'
            for i, doc in enumerate(['节约大模型调用成本 复用缓存降低账单', '毕业论文格式 页面排版规范',
                                     '跨会话保留历史 自动记忆', '如何准备毕业论文答辩PPT 演讲提纲',
                                     '校园巴士何时出发 早上八点开车']):
                write(raw, str(i), *doc.split())
            for query in ['学校大巴发车时间', '校车什么时候发车', '学校大巴几点开']:
                hits = store.query_memory(query, raw)
                assert '语义候选' in str(hits) and '八点' in str(hits), hits
            for query in ['如何压缩模型推理成本', '如何减少大语言模型的开销']:
                assert '答辩PPT' not in str(store.query_memory(query, raw))
            print('Optional BGE smoke OK')
