"""判分：严格 EX（与 BIRD 官方 evaluation_ex.py 相同）和容差 EX（处理浮点末位差异）。

官方做法（mini_dev/evaluation/evaluation_ex.py + evaluation_utils.py）：
    分别 fetchall() 预测 SQL 和标准 SQL 的全部结果，set(pred) == set(gold) 记 1 分；
    任一执行出错或超时（30s）记 0 分。
注意“集合”比较的两个特点：不看行的顺序，也不看重复行的个数。

容差 EX：浮点数先保留 10 位有效数字再比较，用来处理 E002 那种
“0.904907975460123 vs 0.9049079754601227”的情况。其余规则与严格 EX 完全相同。
"""

from __future__ import annotations

from typing import Iterable


def strict_match(pred_rows: Iterable[tuple], gold_rows: Iterable[tuple]) -> bool:
    return set(pred_rows) == set(gold_rows)


def _norm_value(v):
    if isinstance(v, float):
        return float(f"{v:.10g}")  # 10 位有效数字 ≈ 相对误差 1e-9
    return v


def _norm_rows(rows: Iterable[tuple]) -> set[tuple]:
    return {tuple(_norm_value(v) for v in r) for r in rows}


def tolerant_match(pred_rows: Iterable[tuple], gold_rows: Iterable[tuple]) -> bool:
    return _norm_rows(pred_rows) == _norm_rows(gold_rows)
