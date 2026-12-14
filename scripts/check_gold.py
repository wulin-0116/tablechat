"""数据自检：用下载的数据库把 500 条标准 SQL 全部执行一遍。

目的：题目是 2026 修订版（Hugging Face），数据库来自 2024 年的压缩包。
两者版本不同，所以要先确认每条标准 SQL 都能在本地库上执行成功，否则后面的评测数字不可信。

同时打印数据概况（每个库的题数、难度分布、多少题没有 evidence），后面划分 dev/test 时要用。

用法：uv run python scripts/check_gold.py
"""

from __future__ import annotations

import json
import sqlite3
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIRD = ROOT / "data" / "bird"
TIMEOUT_S = 60  # 个别标准 SQL 本身就慢，给宽一点


def run(db_path: Path, sql: str) -> tuple[int, float]:
    # mode=ro：只读打开，保证自检不会改动数据库
    con = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    start = time.time()
    con.set_progress_handler(lambda: int(time.time() - start > TIMEOUT_S), 10_000)
    try:
        rows = con.execute(sql).fetchall()
        return len(rows), time.time() - start
    finally:
        con.close()


def main() -> None:
    rows = [json.loads(l) for l in (BIRD / "mini_dev_sqlite.jsonl").open(encoding="utf-8")]
    print(f"题目数：{len(rows)}")
    print("各库题数：", dict(Counter(r["db_id"] for r in rows).most_common()))
    print("难度分布：", dict(Counter(r["difficulty"] for r in rows)))
    print("evidence 为空：", sum(1 for r in rows if not r["evidence"].strip()))

    failed, empty, slow = [], [], []
    for i, r in enumerate(rows, 1):
        db = BIRD / "dev_databases" / r["db_id"] / f"{r['db_id']}.sqlite"
        try:
            n, t = run(db, r["SQL"])
            if n == 0:
                empty.append(r["question_id"])
            if t > 5:
                slow.append((r["question_id"], round(t, 1)))
        except Exception as e:  # noqa: BLE001
            failed.append((r["question_id"], r["db_id"], repr(e)[:120]))
        if i % 100 == 0:
            print(f"  已执行 {i}/{len(rows)}")

    print(f"\n执行失败：{len(failed)} 条")
    for f in failed[:20]:
        print("  ", f)
    print(f"结果为空：{len(empty)} 条（标准答案就是空集，正常但要知道）{empty[:20]}")
    print(f"耗时 >5s：{len(slow)} 条 {slow[:20]}")
    print("\n结论：", "✅ 数据库与题目版本匹配" if not failed else "❌ 有标准 SQL 执行失败，先发给我看")


if __name__ == "__main__":
    main()