"""统一的 Agent 调用接口：输入一道题，输出预测 SQL + 回答 + 调用记录。

评测脚本只认这个接口：fn(question, evidence, db_path, llm_kind="main", flags=None) -> AgentResult
D4 起 question 和 evidence 分开传：A0 的 State 里它们是两个字段；R0 仍按 D3 的方式拼成一段文字。
"""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from tablechat.config import Flags
from tablechat.tracing import LLMCallRecorder


@dataclass
class AgentResult:
    pred_sql: str | None = None  # 最后一次执行的 SQL（评测就用它）
    answer: str | None = None  # 给用户的最终文字回答
    error: str | None = None  # Agent 本身出错（超时、递归上限……），不是 SQL 执行错误
    seconds: float = 0.0
    llm_calls: list[dict] = field(default_factory=list)
    extra: dict = field(default_factory=dict)  # 各 Agent 自己的附加信息，如 A0 的 attempts、执行错误

    def to_dict(self) -> dict:
        return asdict(self)


def build_question(question: str, evidence: str, use_evidence: bool = True) -> str:
    """BIRD 题目 → 给 Agent 的问题文本。evidence 为空或关闭时只给问题。"""
    if use_evidence and evidence.strip():
        return f"{question}\nHint: {evidence}"
    return question


def run_r0(question: str, evidence: str, db_path: Path | str, llm_kind: str = "main",
           flags: Flags | None = None, output_rules: bool = False) -> AgentResult:
    """R0：官方教程的 ReAct 图。flags 对 R0 无效（它自己决定看哪些表），只为接口统一。
    output_rules=True 即 R0+：流程不变，提示词追加和 A0 同样的输出约束（见 react.OUTPUT_RULES）。"""
    from tablechat.graph.react import build_react_graph, make_config

    rec = LLMCallRecorder()
    cfg = make_config(db_path)
    cfg["configurable"]["llm_kind"] = llm_kind
    cfg["configurable"]["output_rules"] = output_rules
    cfg["callbacks"] = [rec]
    res = AgentResult()
    start = time.time()
    try:
        text = build_question(question, evidence)
        out = build_react_graph().invoke({"messages": [{"role": "user", "content": text}]}, cfg)
        for m in out["messages"]:
            for c in getattr(m, "tool_calls", None) or []:
                if c["name"] == "sql_db_query":
                    res.pred_sql = c["args"].get("query")
        last = out["messages"][-1]
        if not getattr(last, "tool_calls", None):
            res.answer = last.content
    except Exception as e:  # noqa: BLE001  记录下来继续跑下一题
        res.error = f"{type(e).__name__}: {str(e)[:200]}"
    res.seconds = time.time() - start
    res.llm_calls = rec.as_dicts()
    return res


def run_r0p(question: str, evidence: str, db_path: Path | str, llm_kind: str = "main",
            flags: Flags | None = None) -> AgentResult:
    """R0+：R0 的流程 + A0 的输出约束。对照组，用来拆分“提示词效应”和“流程效应”。"""
    return run_r0(question, evidence, db_path, llm_kind, flags, output_rules=True)


def run_a0(question: str, evidence: str, db_path: Path | str, llm_kind: str = "main",
           flags: Flags | None = None) -> AgentResult:
    """A0：固定工作流（graph/workflow.py），只调用一次模型。"""
    from tablechat.db import format_result
    from tablechat.graph.workflow import build_workflow_graph, make_config

    rec = LLMCallRecorder()
    cfg = make_config(db_path, llm_kind, flags)
    cfg["callbacks"] = [rec]
    res = AgentResult()
    start = time.time()
    try:
        st = build_workflow_graph().invoke({"question": question, "evidence": evidence}, cfg)
        res.pred_sql = st.get("sql")
        r = st.get("result")
        # A0 没有回答层（D13 才做），先把执行结果原样作为回答
        res.answer = format_result(r) if r is not None else None
        res.extra = {"attempts": st.get("attempts", 0), "sql_error": st.get("error"),
                     "blocked_rule": st.get("blocked_rule"),
                     "stop_reason": st.get("stop_reason"),  # D6：循环为什么停
                     "history": st.get("history") or [],    # D6：每次失败的 sql + 报错
                     "raw_output": None if st.get("sql") else (st.get("raw_output") or "")[:500]}
    except Exception as e:  # noqa: BLE001
        res.error = f"{type(e).__name__}: {str(e)[:200]}"
    res.seconds = time.time() - start
    res.llm_calls = rec.as_dicts()
    return res


AGENTS: dict[str, Callable[..., AgentResult]] = {"r0": run_r0, "r0p": run_r0p, "a0": run_a0}
