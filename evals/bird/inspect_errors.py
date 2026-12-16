"""错题自动归类：对 score.py 判为“结果不同”的题，比较预测结果和标准结果的形状，归到几类常见错误。

用法：uv run python evals/bird/inspect_errors.py r0_fast_smoke          # 归类汇总 + 每题一行
      uv run python evals/bird/inspect_errors.py r0_fast_smoke --sql    # 同时打印两条 SQL
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from itertools import permutations

from tablechat import db
from tablechat.bird import load_questions
from tablechat.config import ROOT
from tablechat.scoring import tolerant_match

ALL = 10**8


def classify(pred: db.QueryResult, gold: db.QueryResult) -> str:
    pc, gc = len(pred.columns), len(gold.columns)
    if not pred.rows:
        return "预测结果为空"
    if pc > gc:
        # 预测多了列：如果从预测里挑出 gc 列就能和标准答案一致，说明只是“多返回了列”
        for idx in permutations(range(pc), gc):
            if tolerant_match([tuple(r[i] for i in idx) for r in pred.rows], gold.rows):
                return "多返回了列（其余正确）"
        return "列数更多，且内容也不同"
    if pc < gc:
        return "少返回了列"
    if len(set(pred.rows)) != len(set(gold.rows)):
        return "行数不同（过滤条件 / LIMIT / 去重）"
    return "形状相同但值不同（口径 / 计算方式）"


def main() -> None:
    tag, show_sql = sys.argv[1], "--sql" in sys.argv
    by_id = {q.question_id: q for q in load_questions()}
    rows = [json.loads(l) for l in (ROOT / "results" / f"{tag}.scored.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    cats = Counter()
    for r in rows:
        if r["outcome"] != "wrong_result":
            continue
        q = by_id[r["question_id"]]
        path = db.bird_db_path(q.db_id)
        p = db.run_sql(path, r["pred_sql"], max_rows=ALL)
        g = db.run_sql(path, q.sql, timeout=120, max_rows=ALL)
        c = classify(p, g)
        cats[c] += 1
        print(f"#{q.question_id:<4}{q.db_id:<24}{c}  | 预测 {len(p.columns)}列×{len(set(p.rows))}行，标准 {len(g.columns)}列×{len(set(g.rows))}行")
        if show_sql:
            print(f"   问题：{q.question}\n   预测：{' '.join(r['pred_sql'].split())}\n   标准：{' '.join(q.sql.split())}\n")
    print("\n汇总：", dict(cats.most_common()))


if __name__ == "__main__":
    main()
