"""划分 dev(100) / test(400)。按数据库分层，固定随机种子，结果提交到 Git，之后不再改动。

分层依据 =（数据库, 是否有 evidence）：
- 2026 版难度极不均衡（challenging 460 / moderate 32 / simple 8），按难度分层意义不大；
- 不同数据库难度差异很大，dev 和 test 的库分布要一致；
- evidence 对正确率影响很大。只按库分层时，dev 里无 evidence 的题只有 14%（总体 27%），
  会让 dev 的分数系统性偏高，所以把“是否有 evidence”也加进分层。

用法：uv run python evals/bird/split.py          （已存在则拒绝覆盖，加 --force 才重写）
生成：splits/dev_ids.json（100）、test_ids.json（400）、smoke_ids.json（11，dev 中每库 1 题）
"""

from __future__ import annotations

import json
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path

from tablechat.bird import load_questions

SEED = 20261215
DEV_SIZE = 100
OUT = Path(__file__).parent / "splits"


def make_split(questions, dev_size: int = DEV_SIZE, seed: int = SEED) -> tuple[list[int], list[int]]:
    by_db: dict[tuple[str, bool], list[int]] = defaultdict(list)
    for q in questions:
        by_db[(q.db_id, bool(q.evidence.strip()))].append(q.question_id)
    total = len(questions)
    # 最大余数法：每个库按比例分配名额，保证总数恰好为 dev_size
    quota = {d: dev_size * len(ids) / total for d, ids in by_db.items()}
    n = {d: int(x) for d, x in quota.items()}
    for d in sorted(quota, key=lambda d: quota[d] - n[d], reverse=True)[: dev_size - sum(n.values())]:
        n[d] += 1
    rng = random.Random(seed)
    dev: list[int] = []
    for d in sorted(by_db):  # 排序保证可复现
        ids = sorted(by_db[d])
        rng.shuffle(ids)
        dev += ids[: n[d]]
    dev_set = set(dev)
    test = [q.question_id for q in questions if q.question_id not in dev_set]
    return sorted(dev), sorted(test)


def main() -> None:
    qs = load_questions()
    if (OUT / "dev_ids.json").exists() and "--force" not in sys.argv:
        sys.exit("划分已存在，不要随意重划（会让之前的实验不可比）。确需重划请加 --force。")
    dev, test = make_split(qs)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "dev_ids.json").write_text(json.dumps(dev), encoding="utf-8")
    (OUT / "test_ids.json").write_text(json.dumps(test), encoding="utf-8")
    # smoke：dev 里每个库取题号最小的一道，共 11 题。用于快速试跑、比较模型，覆盖所有库。
    by_id0 = {q.question_id: q for q in qs}
    smoke = sorted({by_id0[i].db_id: i for i in sorted(dev, reverse=True)}.values())
    (OUT / "smoke_ids.json").write_text(json.dumps(smoke), encoding="utf-8")
    print(f"smoke: {len(smoke)} 题 {smoke}")

    by_id = {q.question_id: q for q in qs}
    for name, ids in (("dev", dev), ("test", test)):
        sub = [by_id[i] for i in ids]
        print(f"{name}: {len(ids)} 题")
        print("  难度：", dict(Counter(q.difficulty for q in sub)))
        print("  evidence 为空：", sum(1 for q in sub if not q.evidence.strip()))
        print("  各库：", dict(sorted(Counter(q.db_id for q in sub).items())))


if __name__ == "__main__":
    main()
