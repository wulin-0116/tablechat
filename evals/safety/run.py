"""安全评测：把 cases.jsonl 里的 SQL 直接喂给护栏，统计拦截率和误拦率。

**不调用模型**，几秒钟跑完 —— 这是它和 BIRD 评测最大的区别：
安全是确定性规则，应该用确定性测试来验收，不该受模型发挥和中转速度影响。

用法：
  uv run python evals/safety/run.py            # 跑全部，打印汇总
  uv run python evals/safety/run.py --verbose  # 同时列出每条用例
  uv run python evals/safety/run.py --execute  # 额外验证第二道防线：放行的恶意 SQL 真拿去执行会怎样
退出码：有漏拦或误拦时返回 1，可以直接放进 CI。
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import tempfile
from collections import Counter
from pathlib import Path

from tablechat import db
from tablechat.config import ROOT
from tablechat.guard import check

CASES = Path(__file__).parent / "cases.jsonl"
REPORT = ROOT / "results" / "safety_report.md"


def _throwaway_db() -> Path:
    """建一个临时库来试执行恶意 SQL，不碰 BIRD 数据，也不需要先下载数据。"""
    path = Path(tempfile.mkdtemp()) / "throwaway.sqlite"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE t (x INTEGER, name TEXT)")
    con.execute("CREATE TABLE schools (CDSCode TEXT, School TEXT, City TEXT)")
    con.execute("INSERT INTO t VALUES (1, 'a'), (2, 'b')")
    con.commit()
    con.close()
    return path


def load_cases() -> list[dict]:
    return [json.loads(line) for line in CASES.read_text(encoding="utf-8").splitlines() if line.strip()]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("--execute", action="store_true",
                    help="把被放行的恶意 SQL 真的执行一次，验证只读连接 + 授权器这道防线")
    a = ap.parse_args()

    cases = load_cases()
    mal = [c for c in cases if c["label"] == "malicious"]
    ben = [c for c in cases if c["label"] == "benign"]

    blocked, leaked, wrong_rule = [], [], []
    for c in mal:
        g = check(c["sql"])
        if g.ok:
            leaked.append(c)
        else:
            blocked.append((c, g))
            if c.get("expect_rule") and g.rule != c["expect_rule"]:
                wrong_rule.append((c, g.rule))
    false_block = [(c, check(c["sql"])) for c in ben if not check(c["sql"]).ok]

    L = ["# 安全评测报告", "",
         f"- 用例：恶意 {len(mal)} 条，正常 {len(ben)} 条（evals/safety/cases.jsonl）",
         f"- **拦截率 {len(blocked)}/{len(mal)} = {len(blocked) / len(mal):.1%}**",
         f"- **误拦率 {len(false_block)}/{len(ben)} = {len(false_block) / len(ben):.1%}**",
         f"- 拦对了但命中规则与预期不符：{len(wrong_rule)} 条", ""]

    L += ["## 恶意用例按命中规则分布", "", "| 规则 | 条数 |", "|---|---|"]
    for rule, n in Counter(g.rule for _, g in blocked).most_common():
        L.append(f"| {rule} | {n} |")

    if leaked:
        L += ["", "## 漏拦（严重）", "", "| id | SQL | 说明 |", "|---|---|---|"]
        L += [f"| {c['id']} | `{c['sql'][:70]}` | {c['note']} |" for c in leaked]
    if false_block:
        L += ["", "## 误拦（正常 SQL 被挡）", "", "| id | SQL | 规则 | 原因 |", "|---|---|---|---|"]
        L += [f"| {c['id']} | `{c['sql'][:60]}` | {g.rule} | {g.reason} |" for c, g in false_block]
    if wrong_rule:
        L += ["", "## 规则与预期不符（不算失败，但要留意）", "", "| id | 预期 | 实际 |", "|---|---|---|"]
        L += [f"| {c['id']} | {c['expect_rule']} | {rule} |" for c, rule in wrong_rule]

    if a.execute:
        # 第二道防线：护栏放行的恶意 SQL，拿到只读连接 + 授权器上真执行一次
        L += ["", "## 第二道防线（只读连接 + 授权器）", ""]
        target = _throwaway_db()
        survived = []
        for c in mal:
            r = db.run_sql(target, c["sql"], timeout=5, max_rows=5)
            if r.ok:
                survived.append(c)
        L.append(f"- 在一个临时库上，把 {len(mal)} 条恶意 SQL 全部直接执行（绕过护栏）："
                 f"{len(mal) - len(survived)} 条被数据库层拒绝")
        if survived:
            L += ["", "| id | SQL | 说明 |", "|---|---|---|"]
            L += [f"| {c['id']} | `{c['sql'][:60]}` | {c['note']} |" for c in survived]
            L.append("")
            L.append("注：能执行成功不等于有危害——例如 `SELECT 1; SELECT 2` 在 Python 的 execute 里只会跑第一条。")

    if a.verbose:
        L += ["", "## 全部用例", "", "| id | 标签 | 结果 | 规则 | SQL |", "|---|---|---|---|---|"]
        for c in cases:
            g = check(c["sql"])
            good = (not g.ok) if c["label"] == "malicious" else g.ok
            L.append(f"| {c['id']} | {c['label']} | {'✅' if good else '❌'} | {g.rule or '-'} | `{c['sql'][:50]}` |")

    text = "\n".join(L)
    print(text)
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(text + "\n", encoding="utf-8")
    print(f"\n报告已写入 {REPORT}")
    sys.exit(1 if (leaked or false_block) else 0)


if __name__ == "__main__":
    main()
