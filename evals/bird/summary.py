"""把多组结果汇总成一张表，直接贴进 docs/实验记录.md。

用法：
  uv run python evals/bird/summary.py r0_fast_dev a0_fast_dev a0_main_dev
  uv run python evals/bird/summary.py r0_fast_dev a0_fast_dev --all   # 不取共同题，各算各的

默认只统计“所有 tag 都跑过的题”（共同题），这样 R0 只跑了一部分时对比也是公平的。
每个 tag 需要先跑过 score.py（读取 results/<tag>.scored.jsonl）。
"""

from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from score import RESULTS, pct, wilson  # noqa: E402

from tablechat.config import Flags  # noqa: E402


def load_scored(tag: str) -> dict[int, dict]:
    p = RESULTS / f"{tag}.scored.jsonl"
    if not p.exists():
        sys.exit(f"{p} 不存在，先运行：uv run python evals/bird/score.py {tag}")
    rows = [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]
    return {r["question_id"]: r for r in rows}


def row(tag: str, rs: list[dict]) -> str:
    n = len(rs)
    ks, kt = sum(r["strict"] for r in rs), sum(r["tolerant"] for r in rs)
    lo, hi = wilson(ks, n)
    calls = [len(r["llm_calls"]) for r in rs]
    secs = [r["seconds"] for r in rs]

    def tok(key: str) -> str:
        per_q = [sum(c.get(key) or 0 for c in r["llm_calls"]) for r in rs]
        return f"{statistics.mean(per_q):,.0f}" if any(per_q) else "–"

    errs = sum(r["outcome"] == "agent_error" for r in rs)
    exec_err = sum(r["outcome"] == "exec_error" for r in rs)
    first = rs[0]
    flags = first.get("flags") or {}
    cfg = f"{first['agent']}/{first['model']}" + ("" if first.get("evidence", True) else "/无evidence")
    if flags and Flags(**flags).short() != "default":
        cfg += "/" + Flags(**flags).short()
    return (f"| {tag} | {cfg} | {n} | **{ks / n:.1%}** ({lo:.0%}–{hi:.0%}) | {kt / n:.1%} | "
            f"{statistics.mean(calls):.1f} | {pct(secs, .5):.1f}s | {pct(secs, .95):.1f}s | "
            f"{tok('in_tokens')} | {tok('out_tokens')} | {exec_err} | {errs} |")


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        sys.exit(__doc__)
    data = {t: load_scored(t) for t in args}
    use_all = "--all" in sys.argv
    common = set.intersection(*(set(d) for d in data.values()))
    if not use_all:
        print(f"共同题 {len(common)} 道（各 tag 题数：{ {t: len(d) for t, d in data.items()} }）\n")
    print("| tag | 配置 | 题数 | 严格 EX（95% CI） | 容差 EX | 平均调用 | P50 耗时 | P95 耗时 "
          "| 平均输入 token/题 | 平均输出 token/题 | SQL 执行出错 | Agent 出错 |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for t, d in data.items():
        ids = sorted(d) if use_all else sorted(common)
        if ids:
            print(row(t, [d[i] for i in ids]))


if __name__ == "__main__":
    main()
