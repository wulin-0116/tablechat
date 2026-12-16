"""命令行问答：对任意 BIRD 数据库提问，或者直接跑某道 BIRD 题并和标准答案对比。

用法：
  uv run python scripts/ask.py --db financial "How many accounts are there?"
  uv run python scripts/ask.py --qid 0            # 跑第 0 题（自动带上 evidence），并和标准 SQL 结果对比
  uv run python scripts/ask.py --qid 0 --trace    # 打印每个节点的输出
  uv run python scripts/ask.py --list-dbs         # 列出 11 个库及题数
  uv run python scripts/ask.py --qid 0 --agent a0 --trace   # D4：A0 固定工作流，看每个节点写了哪些字段
  uv run python scripts/ask.py --qid 0 --agent a0 --model fast --flags col_desc=0
  uv run python scripts/ask.py --qid 197 --agent r0p --model fast --trace   # R0+：R0 流程 + 输出约束

D10：对上传的 CSV / Excel 提问（只支持 A0）。先入库到 sessions/<uuid>/，再走和 BIRD 完全相同的 A0 流程：
  uv run python scripts/ask.py --file D:/demo/sales.xlsx --agent a0 --model fast "各城市的总销售额是多少？"
  uv run python scripts/ask.py --file sales.xlsx --agent a0 --model fast --show-schema "..."   # 看模型拿到的表结构
  uv run python scripts/ask.py --session <uuid> --agent a0 --model fast "..."   # 复用上次入库的结果，不重新入库
"""

from __future__ import annotations

import argparse
import time
from collections import Counter
from pathlib import Path

from tablechat import config, db
from tablechat.bird import get_question, load_questions
from tablechat.config import Flags
from tablechat.graph import workflow
from tablechat.graph.react import build_react_graph, make_config


def run_r0_stream(question: str, evidence: str, path, kind: str, trace: bool, output_rules: bool = False):
    """R0 / R0+（D2 的写法不变）。返回 (sql, 回答文本)。"""
    text = question + (f"\nHint: {evidence}" if evidence else "")
    cfg = make_config(path)
    cfg["configurable"]["llm_kind"] = kind
    cfg["configurable"]["output_rules"] = output_rules
    last_sql, final = None, None
    for chunk in build_react_graph().stream({"messages": [{"role": "user", "content": text}]},
                                            cfg, stream_mode="updates"):
        for node, update in chunk.items():
            for m in update["messages"]:
                if trace:
                    print(f"━━ {node} ━━")
                    m.pretty_print()
                for c in getattr(m, "tool_calls", None) or []:
                    if c["name"] == "sql_db_query":
                        last_sql = c["args"]["query"]
                if node == "generate_query" and not getattr(m, "tool_calls", None):
                    final = m.content
    return last_sql, final


def run_a0_stream(question: str, evidence: str, path, kind: str, flags: Flags, trace: bool):
    """A0：按节点打印“这个节点往 State 里写了哪些字段”。返回 (sql, 执行结果文本)。"""
    final: dict = {}
    for chunk in workflow.build_workflow_graph().stream(
            {"question": question, "evidence": evidence},
            workflow.make_config(path, kind, flags), stream_mode="updates"):
        for node, update in chunk.items():
            final.update(update)
            if not trace:
                continue
            print(f"━━ {node} → 写入 {list(update)} ━━")
            for k, v in update.items():
                if k == "schema_text":
                    print(f"  schema_text：{len(v):,} 字符，开头：\n{v[:300]}\n  ……")
                elif k == "result":
                    print(f"  result：\n{db.format_result(v)[:500]}")
                elif k == "raw_output":
                    print(f"  raw_output（模型原文）：\n{v}")
                else:
                    print(f"  {k}：{v}")
    r = final.get("result")
    return final.get("sql"), (db.format_result(r) if r is not None else final.get("error"))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("question", nargs="?")
    ap.add_argument("--db", help="BIRD 数据库名，如 financial")
    ap.add_argument("--qid", type=int, help="BIRD 题号 0-499")
    ap.add_argument("--trace", action="store_true")
    ap.add_argument("--list-dbs", action="store_true")
    ap.add_argument("--agent", default="r0", choices=["r0", "r0p", "a0"])
    ap.add_argument("--model", default="main", choices=["main", "fast"])
    ap.add_argument("--flags", default="", help="A0 功能开关，如 col_desc=0,samples=0")
    ap.add_argument("--file", help="D10：上传的 .csv / .xlsx，入库后提问（只支持 --agent a0）")
    ap.add_argument("--session", help="D10：复用 sessions/ 下已入库的会话（--file 打印的 uuid）")
    ap.add_argument("--show-schema", action="store_true", help="打印模型拿到的完整表结构")
    a = ap.parse_args()

    if a.file or a.session:
        run_upload(a, ap)
        return

    if a.list_dbs:
        for name, n in Counter(q.db_id for q in load_questions()).most_common():
            print(f"{name:<26}{n:>4} 题   {len(db.list_tables(db.bird_db_path(name)))} 张表")
        return

    gold = None
    if a.qid is not None:
        q = get_question(a.qid)
        db_id, question, evidence, gold = q.db_id, q.question, q.evidence, q
        print(f"[BIRD #{q.question_id}] 库={q.db_id} 难度={q.difficulty}")
    elif a.db and a.question:
        db_id, question, evidence = a.db, a.question, ""
    else:
        ap.error("用法：--db 库名 \"问题\"  或  --qid 题号")

    path = db.bird_db_path(db_id)
    print(f"问题：{question}" + (f"\nHint: {evidence}" if evidence else "") + f"\nagent={a.agent} model={a.model}\n")
    start = time.time()
    if a.agent == "a0":
        last_sql, final = run_a0_stream(question, evidence, path, a.model, Flags.parse(a.flags), a.trace)
        label = "执行结果"
    else:
        last_sql, final = run_r0_stream(question, evidence, path, a.model, a.trace,
                                        output_rules=(a.agent == "r0p"))
        label = "回答"
    print(f"\n最终 SQL：\n{last_sql}\n\n{label}：\n{final}\n\n耗时 {time.time() - start:.1f}s")

    if gold:  # 预览判分规则：两条 SQL 的结果集合是否相同（严格 EX）
        pred = db.run_sql(path, last_sql or "SELECT 1 WHERE 0", max_rows=10**6)
        ref = db.run_sql(path, gold.sql, max_rows=10**6)
        same = pred.ok and set(pred.rows) == set(ref.rows)
        print(f"\n标准 SQL：\n{gold.sql}\n标准结果前 5 行：{ref.rows[:5]}")
        print(f"预测结果前 5 行：{pred.rows[:5] if pred.ok else pred.error}")
        print("判定（结果集合是否一致）：", "✅ 一致" if same else "❌ 不一致")


def run_upload(a, ap) -> None:
    """D10：上传文件入库 → A0。和 BIRD 路径的唯一区别是 db_path 指向会话库、evidence 为空。"""
    from tablechat.ingest import IngestError, ingest_file

    if a.file and a.session:
        ap.error("--file 和 --session 只能二选一")
    if a.db or a.qid is not None:
        ap.error("--file / --session 不能和 --db / --qid 一起用")
    if a.agent != "a0":
        ap.error("上传表格目前只支持 --agent a0")

    if a.file:
        try:
            res = ingest_file(Path(a.file))
        except IngestError as e:
            raise SystemExit(f"入库失败：{e}") from None
        path = res.db_path
        print(f"已入库：{a.file}\n会话：{res.session_dir.name}（之后可用 --session 复用）\n{res.summary()}\n")
    else:
        path = config.SESSIONS_DIR / a.session / "data.sqlite"
        if not path.exists():
            raise SystemExit(f"找不到会话库：{path}")
        print(f"复用会话：{a.session}  表：{', '.join(db.list_tables(path))}\n")

    flags = Flags.parse(a.flags)
    if a.show_schema:
        text = db.describe_schema(path, sample_rows=flags.samples, with_descriptions=flags.col_desc)
        print(f"━━ 模型拿到的表结构（{len(text):,} 字符）━━\n{text}\n")
    if not a.question:
        return  # 只入库 / 只看表结构

    print(f"问题：{a.question}\nagent=a0 model={a.model}\n")
    start = time.time()
    last_sql, final = run_a0_stream(a.question, "", path, a.model, flags, a.trace)
    print(f"\n最终 SQL：\n{last_sql}\n\n执行结果：\n{final}\n\n耗时 {time.time() - start:.1f}s")


if __name__ == "__main__":
    main()
