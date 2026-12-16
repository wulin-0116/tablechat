import json
from collections import Counter
from pathlib import Path

import pytest

from tablechat.config import BIRD_QUESTIONS

pytestmark = pytest.mark.skipif(not BIRD_QUESTIONS.exists(), reason="未下载 BIRD")
SPLITS = Path(__file__).resolve().parents[1] / "evals" / "bird" / "splits"


def _make_split():
    import importlib.util

    spec = importlib.util.spec_from_file_location("split", SPLITS.parent / "split.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m.make_split


def test_split_is_deterministic_and_matches_committed_files():
    from tablechat.bird import load_questions

    dev, test = _make_split()(load_questions())
    assert len(dev) == 100 and len(test) == 400 and not set(dev) & set(test)
    assert dev == json.loads((SPLITS / "dev_ids.json").read_text())  # 提交的划分没被改过
    assert test == json.loads((SPLITS / "test_ids.json").read_text())


def test_dev_mirrors_population_by_db_and_evidence():
    from tablechat.bird import load_questions

    qs = load_questions()
    dev = set(json.loads((SPLITS / "dev_ids.json").read_text()))
    pop = Counter(q.db_id for q in qs)
    d = Counter(q.db_id for q in qs if q.question_id in dev)
    for db_id, n in pop.items():
        assert abs(d[db_id] - n / 5) <= 1.5, db_id  # 每个库约占 1/5
    no_ev = sum(1 for q in qs if q.question_id in dev and not q.evidence.strip())
    assert 25 <= no_ev <= 29  # 总体 27%
