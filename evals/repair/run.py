"""修正循环评测：量化"出错之后能不能救回来"。

**为什么单独做一个评测？** E004 已经测出，A0 在 dev100 上 SQL 执行出错 0 道、空结果 0 道——
修正循环根本没有触发的机会。再加上 E005 测出同配置重跑有 ±2 个百分点的波动，
就算修正真的提升 1-2 个点，在 dev100 上也证明不了。

所以这里换一种做法：**人为制造故障**（--noise 打乱给模型看的列名，模拟元数据过时），
让第一次生成必然出错，再看修正循环能救回多少。三个指标：

| 指标 | 含义 | 希望 |
|---|---|---|
| 挽回率 | 关修正时答错、开修正后答对的比例 | 越高越好 |
| 改错率 | 关修正时答对、开修正后答错的比例 | 越低越好，这是修正的代价 |
| 循环终止 | stop_reason 分布，验证不会无限重试 | 没有异常终止 |

用法：
  uv run python evals/repair/run.py --noise 0.3 --limit 30 --tag rep_n30
  uv run python evals/repair/run.py --noise 0 --limit 30 --tag rep_clean   # 对照：无故障时修正是否多余
输出：results/<tag>_{on,off}.jsonl + results/<tag>.repair.md
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

from tablechat import db
from tablechat.agents import run_a0
from tablechat.bird import load_questions
from tablechat.config import ROOT, Flags
from tablechat.scoring import strict_match, tolerant_match

sys.path.insert(0, str(ROOT / "evals" / "bird"))
from score import GOLD_TIMEOUT, PRED_TIMEOUT, load_gold_cache, wilson  # noqa: E402

RESULTS = ROOT / "results"
SPLITS = ROOT / "evals" / "bird" / "splits"
ALL_ROWS = 10**8


def run_one(q, flags: Flags, model: str) -> dict:
    """跑一道题，返回扁平字典（含 AgentResult.extra 里的 attempts / history / stop_reason）。"""
    res = run_a0(q.question, q.evidence, db.bird_db_path(q.db_id), llm_kind=model, flags=flags)
    return {"question_id": q.question_id, "db_id": q.db_id,
            "pred_sql": res.pred_sql, "error": res.error, "seconds": res.seconds,
            "llm_calls": len(res.llm_calls), **res.extra}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--noise", type=float, default=0.3, help="列名打乱比例，0 表示不注入故障")
    ap.add_argument("--split", default="dev", choices=["smoke", "dev", "test", "mini"], help="mini 是沙箱自测用的小样本")
    ap.add_argument("--limit", type=int, default=30)
    ap.add_argument("--model", default="fast", choices=["main", "fast"])
    ap.add_argument("--max-attempts", type=int, default=3)
    ap.add_argument("--tag", required=True)
    a = ap.parse_args()

    ids = json.loads((SPLITS / f"{a.split}_ids.json").read_text(encoding="utf-8"))[: a.limit]
    by_id = {q.question_id: q for q in load_questions()}
    questions = [by_id[i] for i in ids]

    off = Flags(repair=False, schema_noise=a.noise)
    on = Flags(repair=True, max_attempts=a.max_attempts, schema_noise=a.noise)

    gold = load_gold_cache()
    rows, t0 = [], time.time()
    for n, q in enumerate(questions, start=1):
        if q.question_id not in gold:
            g = db.run_sql(db.bird_db_path(q.db_id), q.sql, timeout=GOLD_TIMEOUT, max_rows=ALL_ROWS)
            gold[q.question_id] = g.rows
        r_off = run_one(q, off, a.model)
        r_on = run_one(q, on, a.model)
        ok_off, cat_off = _judge(q, r_off, gold[q.question_id])
        ok_on, cat_on = _judge(q, r_on, gold[q.question_id])
        rows.append({"question_id": q.question_id, "db_id": q.db_id,
                     "off": {**r_off, "ok": ok_off, "outcome": cat_off},
                     "on": {**r_on, "ok": ok_on, "outcome": cat_on}})
        eta = (time.time() - t0) / n * (len(questions) - n) / 60
        print(f"  [{n}/{len(questions)}] #{q.question_id:<4}{q.db_id:<24}"
              f"关修正 {'✅' if ok_off else '❌'} {cat_off:<14} "
              f"开修正 {'✅' if ok_on else '❌'} {cat_on:<14} "
              f"{r_on['llm_calls']}次调用 stop={r_on['stop_reason']}  剩余约 {eta:.0f} 分钟", flush=True)

    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / f"{a.tag}.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False, default=str) for r in rows) + "\n", encoding="utf-8")
    print("\n" + report(a, rows))


def _judge(q, r: dict, gold_rows) -> tuple[bool, str]:
    """返回 (是否正确, 结果分类)。判分口径与 BIRD 的严格 EX 完全一致。"""
    if r.get("error"):
        return False, "agent_error"
    if not r.get("pred_sql"):
        return False, "no_sql"
    p = db.run_sql(db.bird_db_path(q.db_id), r["pred_sql"], timeout=PRED_TIMEOUT, max_rows=ALL_ROWS)
    if not p.ok:
        return False, "exec_error"
    if strict_match(p.rows, gold_rows):
        return True, "correct"
    return (False, "correct_tolerant") if tolerant_match(p.rows, gold_rows) else (False, "wrong_result")


def report(a, rows: list[dict]) -> str:
    n = len(rows)
    off_ok = sum(r["off"]["ok"] for r in rows)
    on_ok = sum(r["on"]["ok"] for r in rows)
    saved = [r["question_id"] for r in rows if not r["off"]["ok"] and r["on"]["ok"]]
    broke = [r["question_id"] for r in rows if r["off"]["ok"] and not r["on"]["ok"]]
    failed_off = [r for r in rows if not r["off"]["ok"]]
    correct_off = [r for r in rows if r["off"]["ok"]]
    triggered = [r for r in rows if r["on"]["history"]]

    lo, hi = wilson(on_ok, n)
    L = [f"# 修正循环评测：{a.tag}", "",
         f"- 题数 {n}，模型 {a.model}，故障注入 schema_noise={a.noise}，max_attempts={a.max_attempts}",
         f"- 日期 {datetime.now():%Y-%m-%d %H:%M}", "",
         "## 主要指标", "",
         "| 指标 | 数值 |", "|---|---|",
         f"| 关修正 EX | {off_ok}/{n} = {off_ok / n:.1%} |",
         f"| 开修正 EX | {on_ok}/{n} = {on_ok / n:.1%}（95% CI {lo:.0%}–{hi:.0%}） |",
         f"| 修正被触发 | {len(triggered)}/{n} 题 |",
         f"| 平均调用次数 | 关 {sum(r['off']['llm_calls'] for r in rows) / n:.1f} → "
         f"开 {sum(r['on']['llm_calls'] for r in rows) / n:.1f} |",
         ]
    # 修正一次都没触发时，"挽回/改错"只是同题重跑的模型随机性，报出来会被误读（见 E006）。
    if triggered:
        L += [f"| **挽回率** | {len(saved)}/{len(failed_off)} = "
              f"{len(saved) / len(failed_off) if failed_off else 0:.1%}（关修正时答错的题里救回多少） |",
              f"| **改错率** | {len(broke)}/{len(correct_off)} = "
              f"{len(broke) / len(correct_off) if correct_off else 0:.1%}（关修正时答对的题里改坏多少） |",
              f"| 救回的题 | {saved} |",
              f"| 改坏的题 | {broke} |", ""]
    else:
        L += ["", f"> 修正一次都没有触发，因此不报挽回率/改错率：两边的 {len(saved) + len(broke)} 处差异"
                  f"（{sorted(saved + broke)}）是同一道题跑两遍的模型随机性，不是修正造成的。", ""]

    L += ["## 循环终止原因（开修正）", "", "| stop_reason | 题数 | 说明 |", "|---|---|---|"]
    why = {"ok": "成功结束", "max_attempts": "用完次数仍未修好", "repeated_sql": "改了跟没改一样，提前停",
           "no_sql": "重写时没给出 SQL", "repair_off": "未触发修正"}
    for k, v in Counter(r["on"]["stop_reason"] for r in rows).most_common():
        L.append(f"| {k} | {v} | {why.get(k, '')} |")

    L += ["", "## 结果分类对比", "", "| 分类 | 关修正 | 开修正 |", "|---|---|---|"]
    co, cn = Counter(r["off"]["outcome"] for r in rows), Counter(r["on"]["outcome"] for r in rows)
    for k in sorted(set(co) | set(cn)):
        L.append(f"| {k} | {co.get(k, 0)} | {cn.get(k, 0)} |")

    if triggered:
        L += ["", "## 触发修正的题（前 15 条）", "", "| qid | 第一次报错 | 尝试次数 | 结果 |", "|---|---|---|---|"]
        for r in triggered[:15]:
            first = r["on"]["history"][0]
            L.append(f"| {r['question_id']} | {str(first['error'])[:60]} | "
                     f"{r['on']['attempts']} | {'✅ 修好' if r['on']['ok'] else '❌ 仍错'} |")

    text = "\n".join(L)
    (RESULTS / f"{a.tag}.repair.md").write_text(text + "\n", encoding="utf-8")
    return text


if __name__ == "__main__":
    main()
