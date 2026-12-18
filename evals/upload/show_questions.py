"""把 questions.jsonl 导成便于阅读/审阅的 Markdown（questions.md）。

questions.jsonl 始终是唯一的事实来源；questions.md 只是它的只读视图，改完题重新生成即可。
带 --check 时会额外在数据上跑一遍标准 SQL，把答案写进表格，顺便验证题目没写错。

用法：
  uv run python evals/upload/show_questions.py            # 只导出题面
  uv run python evals/upload/show_questions.py --check    # 同时跑标准 SQL 并写入答案
"""

from __future__ import annotations

import argparse
import tempfile
from collections import Counter
from pathlib import Path

HERE = Path(__file__).parent
OUT = HERE / "questions.md"
FILE_CN = {"retail_2024h1.xlsx": "连锁零售（生成数据）", "staff.csv": "员工表（生成数据，GBK）",
           "uci_retail_2011q1.xlsx": "英国电商（UCI 改造）"}


def answers(questions: list[dict]) -> dict[int, str]:
    from tablechat import db
    from tablechat.ingest import ingest_file

    out = {}
    with tempfile.TemporaryDirectory() as tmp:
        dbs = {f: ingest_file(HERE / "data" / f, Path(tmp)).db_path
               for f in sorted({q["file"] for q in questions})}
        for q in questions:
            r = db.run_sql(dbs[q["file"]], q["sql"], max_rows=10**6)
            if not r.ok:
                out[q["question_id"]] = f"**执行出错：{r.error}**"
            elif len(r.rows) <= 4:
                out[q["question_id"]] = str(r.rows)
            else:
                out[q["question_id"]] = f"{r.rows[:3]} …… 共 {len(r.rows)} 行"
    return out


def render(questions: list[dict], ans: dict[int, str]) -> str:
    n = len(questions)
    lines = [
        "# 上传表格小评测：题目一览", "",
        "> 本文件由 `evals/upload/show_questions.py` 从 `questions.jsonl` 生成，不要直接改这里。",
        "> 改题请改 `questions.jsonl`，然后重新运行脚本。", "",
        f"共 {n} 题　"
        f"语言：{dict(Counter(q['lang'] for q in questions))}　"
        f"难度：{dict(Counter(q['difficulty'] for q in questions))}", "",
    ]
    for f, title in FILE_CN.items():
        sub = [q for q in questions if q["file"] == f]
        if not sub:
            continue
        lines += [f"## {title} —— `{f}`（{len(sub)} 题）", ""]
        for q in sorted(sub, key=lambda x: x["question_id"]):
            lines += [f"### #{q['question_id']}　{q['difficulty']}｜{q['category']}｜{q['lang']}", "",
                      f"**问题**：{q['question']}", ""]
            if q["question_id"] in ans:
                lines += [f"**标准答案**：`{ans[q['question_id']]}`", ""]
            lines += [f"**标准 SQL**：\n```sql\n{q['sql']}\n```", ""]
            if q.get("note"):
                lines += [f"**出题意图 / 易错点**：{q['note']}", ""]
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="在数据上跑一遍标准 SQL，把答案写进表格")
    a = ap.parse_args()

    import json

    # 不从 run.py 导入：那会连带导入 Agent 和模型客户端，只为看题不值当
    qs = [json.loads(line) for line in (HERE / "questions.jsonl").read_text(encoding="utf-8").splitlines()
          if line.strip()]
    OUT.write_text(render(qs, answers(qs) if a.check else {}), encoding="utf-8")
    print(f"已写入 {OUT}（{len(qs)} 题）")


if __name__ == "__main__":
    main()
