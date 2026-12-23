"""Optional CPU-only BGE-zh ONNX reader. Never downloads models or stores vectors."""
import os
import re
from functools import lru_cache
from pathlib import Path

import config as cfg


@lru_cache(maxsize=1)
def _encoder(directory):
    import numpy as np
    import onnxruntime as ort

    ort.disable_telemetry_events()
    options = ort.SessionOptions()
    options.intra_op_num_threads = 1
    vocab = {v: i for i, v in enumerate((directory / 'vocab.txt').read_text(encoding='utf-8').splitlines())}
    session = ort.InferenceSession(str(directory / 'model.onnx'), options, providers=['CPUExecutionProvider'])

    def encode(text):
        ids = [vocab['[CLS]']]
        for word in re.findall(r'[a-z0-9]+|[^\s]', text.lower()):
            if word in vocab:
                ids.append(vocab[word])
            else:
                ids.extend(vocab.get(c, vocab['[UNK]']) for c in word)
            if len(ids) >= cfg.BGE_MAX_TOKENS:
                break
        x = np.array([[*ids[:cfg.BGE_MAX_TOKENS], vocab['[SEP]']]], dtype=np.int64)
        inputs = dict(input_ids=x, attention_mask=np.ones_like(x), token_type_ids=np.zeros_like(x))
        output = session.run(None, {i.name: inputs[i.name] for i in session.get_inputs()})[0]
        vector = output[0, 0] if output.ndim == 3 else output[0]
        return vector / np.linalg.norm(vector)
    return encode


def rank(query, candidates):
    directory = os.getenv(cfg.BGE_DIR_ENV)
    if not directory or not candidates:
        return []
    try:
        encode = _encoder(Path(directory).expanduser().resolve(strict=True))
        # Question prefixes can overwhelm short Chinese queries.
        needle = encode(re.sub(r'^(?:请问|如何|怎么|怎样|帮我)+', '', query) or query)
        scores = sorted(((float(needle @ encode(text)), uid)
                         for uid, text in candidates.items()), reverse=True)
    except Exception:
        # Model availability and ONNX runtime errors must not break core retrieval.
        return []
    best = scores[0][0]
    if len(scores) > 1 and best - scores[1][0] < cfg.BGE_MIN_MARGIN:
        return []
    return [uid for score, uid in scores
            if score >= max(cfg.BGE_MIN_COSINE, best - cfg.BGE_MAX_GAP)][:cfg.RANKED_LIMIT]


def fuse(*rankings):
    scores = {}
    for ranking in rankings:
        for position, uid in enumerate(ranking, 1):
            scores[uid] = scores.get(uid, 0.0) + 1 / (cfg.RRF_K + position)
    return sorted(scores, key=scores.get, reverse=True)[:cfg.RANKED_LIMIT]
