"""命令行问答：对任意 BIRD 数据库提问，或者直接跑某道 BIRD 题并和标准答案对比。

用法：
  uv run python scripts/ask.py --db financial "How many accounts are there?"
  uv run python scripts/ask.py --qid 0            # 跑第 0 题（自动带上 evidence），并和标准 SQL 结果对比
  uv run python scripts/ask.py --qid 0 --trace    # 打印每个节点的输出
  uv run python scripts/ask.py --list-dbs         # 列出 11 个库及题数
"""

from __future__ import annotations

import argparse
import time
from collections import Counter

from tablechat import db
from tablechat.bird import get_question, load_questions
from tablechat.graph.react import build_react_graph, make_config


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("question", nargs="?")
    ap.add_argument("--db", help="BIRD 数据库名，如 financial")
    ap.add_argument("--qid", type=int, help="BIRD 题号 0-499")
    ap.add_argument("--trace", action="store_true")
    ap.add_argument("--list-dbs", action="store_true")
    a = ap.parse_args()

    if a.list_dbs:
        for name, n in Counter(q.db_id for q in load_questions()).most_common():
            print(f"{name:<26}{n:>4} 题   {len(db.list_tables(db.bird_db_path(name)))} 张表")
        return

    gold = None
    if a.qid is not None:
        q = get_question(a.qid)
        db_id, gold = q.db_id, q
        question = q.question + (f"\nHint: {q.evidence}" if q.evidence else "")
        print(f"[BIRD #{q.question_id}] 库={q.db_id} 难度={q.difficulty}")
    elif a.db and a.question:
        db_id, question = a.db, a.question
    else:
        ap.error("用法：--db 库名 \"问题\"  或  --qid 题号")

    path = db.bird_db_path(db_id)
    print(f"问题：{question}\n")
    graph = build_react_graph()
    start, last_sql, final = time.time(), None, None
    for chunk in graph.stream({"messages": [{"role": "user", "content": question}]},
                              make_config(path), stream_mode="updates"):
        for node, update in chunk.items():
            for m in update["messages"]:
                if a.trace:
                    print(f"━━ {node} ━━")
                    m.pretty_print()
                for c in getattr(m, "tool_calls", None) or []:
                    if c["name"] == "sql_db_query":
                        last_sql = c["args"]["query"]
                if node == "generate_query" and not getattr(m, "tool_calls", None):
                    final = m.content
    print(f"\n最终 SQL：\n{last_sql}\n\n回答：\n{final}\n\n耗时 {time.time() - start:.1f}s")

    if gold:  # 预览 D3 的判分规则：两条 SQL 的结果集合是否相同
        pred = db.run_sql(path, last_sql or "SELECT 1 WHERE 0", max_rows=10**6)
        ref = db.run_sql(path, gold.sql, max_rows=10**6)
        same = pred.ok and set(pred.rows) == set(ref.rows)
        print(f"\n标准 SQL：\n{gold.sql}\n标准结果前 5 行：{ref.rows[:5]}")
        print(f"预测结果前 5 行：{pred.rows[:5] if pred.ok else pred.error}")
        print("判定（结果集合是否一致）：", "✅ 一致" if same else "❌ 不一致")


if __name__ == "__main__":
    main()
