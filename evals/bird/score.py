"""判分 + 报告。读 results/<tag>.jsonl，执行预测 SQL 和标准 SQL，算严格 EX / 容差 EX，输出报告。

用法：
  uv run python evals/bird/score.py r0_main_dev10                 # 单个结果
  uv run python evals/bird/score.py r0_main_dev10 r0_fast_dev10   # 两个对比（只比两边都有的题）
输出：终端打印 + results/<tag>.scored.jsonl（逐题判分）+ results/<tag>.report.md
"""

from __future__ import annotations

import json
import math
import pickle
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

from tablechat import db
from tablechat.bird import load_questions
from tablechat.config import ROOT
from tablechat.scoring import strict_match, tolerant_match

RESULTS = ROOT / "results"
GOLD_CACHE = RESULTS / "gold_cache.pkl"
PRED_TIMEOUT = 30.0  # 与官方 meta_time_out 默认值一致
GOLD_TIMEOUT = 120.0  # 标准 SQL 最慢的一条约 23s（D0 check_gold），给足余量
ALL_ROWS = 10**8


def load_gold_cache() -> dict:
    if GOLD_CACHE.exists():
        return pickle.loads(GOLD_CACHE.read_bytes())
    return {}


def score_tag(tag: str, by_id, gold_cache) -> list[dict]:
    path = RESULTS / f"{tag}.jsonl"
    if not path.exists():
        sys.exit(f"{path} 不存在")
    rows = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            r = json.loads(line)
            rows[r["question_id"]] = r  # 同一题出现多次时以最后一次为准
    scored = []
    for qid in sorted(rows):
        r, q = rows[qid], by_id[qid]
        dbp = db.bird_db_path(q.db_id)
        if qid not in gold_cache:
            g = db.run_sql(dbp, q.sql, timeout=GOLD_TIMEOUT, max_rows=ALL_ROWS)
            if not g.ok:
                raise RuntimeError(f"标准 SQL 执行失败 #{qid}: {g.error}")
            gold_cache[qid] = g.rows
        gold = gold_cache[qid]
        if r.get("error") or not r.get("pred_sql"):
            outcome, strict, tol = ("agent_error" if r.get("error") else "no_sql"), False, False
        else:
            p = db.run_sql(dbp, r["pred_sql"], timeout=PRED_TIMEOUT, max_rows=ALL_ROWS)
            if not p.ok:
                outcome, strict, tol = "exec_error", False, False
            else:
                strict, tol = strict_match(p.rows, gold), tolerant_match(p.rows, gold)
                outcome = "correct" if strict else ("correct_tolerant" if tol else "wrong_result")
        scored.append({**r, "difficulty": q.difficulty, "has_evidence": bool(q.evidence.strip()),
                       "strict": strict, "tolerant": tol, "outcome": outcome})
    return scored


# ─────────────────────────── 统计 ───────────────────────────
def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """二项比例的 95% Wilson 置信区间。题少时比“±1.96·sqrt(p(1-p)/n)”更靠谱。"""
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    c = (p + z * z / (2 * n)) / (1 + z * z / n)
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return (c - h, c + h)


def pct(xs: list[float], q: float) -> float:
    if not xs:
        return float("nan")
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(q * (len(xs) - 1))))]


def report(tag: str, s: list[dict]) -> str:
    n = len(s)
    k_s, k_t = sum(r["strict"] for r in s), sum(r["tolerant"] for r in s)
    lo, hi = wilson(k_s, n)
    L = [f"# 评测报告：{tag}", "",
         f"- 题数 {n}，agent={s[0]['agent']}，model={s[0]['model']}，evidence={s[0]['evidence']}",
         f"- **严格 EX {k_s}/{n} = {k_s / n:.1%}**（95% CI {lo:.1%}–{hi:.1%}）",
         f"- **容差 EX {k_t}/{n} = {k_t / n:.1%}**（只因浮点差异被严格判错的题：{k_t - k_s} 道 "
         f"{[r['question_id'] for r in s if r['tolerant'] and not r['strict']]}）", ""]

    L += ["## 结果分类", "", "| 类别 | 题数 | 题号 |", "|---|---|---|"]
    names = {"correct": "正确", "correct_tolerant": "仅容差下正确", "wrong_result": "执行成功但结果不同",
             "exec_error": "SQL 执行出错", "no_sql": "没有产出 SQL", "agent_error": "Agent 出错（超时/递归上限等）"}
    oc = defaultdict(list)
    for r in s:
        oc[r["outcome"]].append(r["question_id"])
    for key, name in names.items():
        if oc[key]:
            ids = oc[key]
            L.append(f"| {name} | {len(ids)} | {ids[:15]}{' …' if len(ids) > 15 else ''} |")

    def bucket(title: str, keyf) -> None:
        g = defaultdict(list)
        for r in s:
            g[keyf(r)].append(r)
        L.extend(["", f"## {title}", "", "| 分组 | 题数 | 严格 EX | 容差 EX |", "|---|---|---|---|"])
        for k in sorted(g):
            rs = g[k]
            L.append(f"| {k} | {len(rs)} | {sum(x['strict'] for x in rs) / len(rs):.0%} | "
                     f"{sum(x['tolerant'] for x in rs) / len(rs):.0%} |")

    bucket("按数据库", lambda r: r["db_id"])
    bucket("按难度", lambda r: r["difficulty"])
    bucket("按是否有 evidence", lambda r: "有 evidence" if r["has_evidence"] else "无 evidence")

    secs = [r["seconds"] for r in s]
    calls = [c for r in s for c in r["llm_calls"]]
    L += ["", "## 耗时与调用", "",
          f"- 每题耗时：P50 {pct(secs, .5):.1f}s，P95 {pct(secs, .95):.1f}s，合计 {sum(secs) / 60:.1f} 分钟",
          f"- 每题模型调用：平均 {len(calls) / n:.1f} 次；出错的调用 {sum(1 for c in calls if c['error'])} 次 "
          f"{dict(Counter(c['error'] for c in calls if c['error']))}", "",
          "| 节点 | 调用次数 | 耗时 P50 | 耗时 P95 | 平均输入字符 | 平均输入 token |", "|---|---|---|---|---|---|"]
    by_node = defaultdict(list)
    for c in calls:
        by_node[c["node"]].append(c)
    for node, cs in sorted(by_node.items()):
        t = [c["seconds"] for c in cs]
        toks = [c["in_tokens"] for c in cs if c.get("in_tokens")]
        L.append(f"| {node} | {len(cs)} | {pct(t, .5):.1f}s | {pct(t, .95):.1f}s | "
                 f"{statistics.mean(c['in_chars'] for c in cs):,.0f} | "
                 f"{statistics.mean(toks):,.0f} |" if toks else
                 f"| {node} | {len(cs)} | {pct(t, .5):.1f}s | {pct(t, .95):.1f}s | "
                 f"{statistics.mean(c['in_chars'] for c in cs):,.0f} | – |")
    return "\n".join(L)


def compare(a_tag: str, a: list[dict], b_tag: str, b: list[dict]) -> str:
    A, B = {r["question_id"]: r for r in a}, {r["question_id"]: r for r in b}
    common = sorted(set(A) & set(B))
    both = [i for i in common if A[i]["strict"] and B[i]["strict"]]
    only_a = [i for i in common if A[i]["strict"] and not B[i]["strict"]]
    only_b = [i for i in common if B[i]["strict"] and not A[i]["strict"]]
    sec = lambda D: pct([D[i]["seconds"] for i in common], .5)  # noqa: E731
    return "\n".join([
        f"# 对比：{a_tag} vs {b_tag}（共同 {len(common)} 题）", "",
        f"| | {a_tag} | {b_tag} |", "|---|---|---|",
        f"| 严格 EX | {sum(A[i]['strict'] for i in common)}/{len(common)} | {sum(B[i]['strict'] for i in common)}/{len(common)} |",
        f"| 容差 EX | {sum(A[i]['tolerant'] for i in common)}/{len(common)} | {sum(B[i]['tolerant'] for i in common)}/{len(common)} |",
        f"| 每题耗时 P50 | {sec(A):.1f}s | {sec(B):.1f}s |", "",
        f"- 两边都对：{len(both)} 题",
        f"- 只有 {a_tag} 对：{len(only_a)} 题 {only_a}",
        f"- 只有 {b_tag} 对：{len(only_b)} 题 {only_b}",
        "- 判断差异是否显著要看“只有一边对”的题数（McNemar 检验，D14 用）；题少时差一两道属于正常波动。"])


def main() -> None:
    tags = sys.argv[1:]
    if not tags:
        sys.exit("用法：score.py <tag> [<tag2>]")
    by_id = {q.question_id: q for q in load_questions()}
    cache = load_gold_cache()
    scored = {}
    for tag in tags:
        s = scored[tag] = score_tag(tag, by_id, cache)
        (RESULTS / f"{tag}.scored.jsonl").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in s) + "\n", encoding="utf-8")
        text = report(tag, s)
        (RESULTS / f"{tag}.report.md").write_text(text, encoding="utf-8")
        print(text, "\n")
    GOLD_CACHE.write_bytes(pickle.dumps(cache))
    if len(tags) == 2:
        print(compare(tags[0], scored[tags[0]], tags[1], scored[tags[1]]))


if __name__ == "__main__":
    main()
