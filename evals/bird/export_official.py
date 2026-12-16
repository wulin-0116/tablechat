"""把结果导出成 BIRD 官方评测脚本要求的格式，用于“对拍”：确认我们的严格 EX 与官方脚本一致。

官方格式（mini_dev/evaluation）：
  预测：JSON {"0": "SQL\t----- bird -----\tdb_id", ...}，键按顺序 0,1,2...
  标准：文本文件，每行 "SQL\tdb_id"，行顺序与预测一一对应
用法：uv run python evals/bird/export_official.py <tag>
      → results/official/<tag>_pred.json、<tag>_gold.sql、<tag>_diff.jsonl
"""

from __future__ import annotations

import json
import sys

from tablechat.bird import load_questions
from tablechat.config import ROOT

tag = sys.argv[1]
by_id = {q.question_id: q for q in load_questions()}
rows = [json.loads(l) for l in (ROOT / "results" / f"{tag}.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
rows = sorted({r["question_id"]: r for r in rows}.values(), key=lambda r: r["question_id"])
out = ROOT / "results" / "official"
out.mkdir(parents=True, exist_ok=True)
pred, gold, diff = {}, [], []
for i, r in enumerate(rows):
    q = by_id[r["question_id"]]
    sql = " ".join((r.get("pred_sql") or "SELECT 0 WHERE 0").split())  # 官方按行读，SQL 不能有换行
    pred[str(i)] = f"{sql}\t----- bird -----\t{q.db_id}"
    gold.append(f"{' '.join(q.sql.split())}\t{q.db_id}")
    diff.append(json.dumps({"question_id": q.question_id, "difficulty": q.difficulty}))
(out / f"{tag}_pred.json").write_text(json.dumps(pred, ensure_ascii=False, indent=1), encoding="utf-8")
(out / f"{tag}_gold.sql").write_text("\n".join(gold) + "\n", encoding="utf-8")
(out / f"{tag}_diff.jsonl").write_text("\n".join(diff) + "\n", encoding="utf-8")
print(f"已导出 {len(rows)} 题到 {out}")
