"""A0：固定工作流基线。load_schema → generate → execute → END，只调用一次模型。

和 R0（react.py，ReAct）的区别：
- 流程由代码决定，不由模型决定：先给全部表结构，模型只负责写一条 SQL，代码负责执行。
- State 不再只有 messages，而是显式字段（question / evidence / schema_text / sql / result / error / attempts）。
  好处：每一步读什么、写什么一目了然；后面加护栏、修正、检索时，只是“多一个节点读写几个字段”，
  评测时也能直接从最终 State 里取 sql / attempts，不用像 R0 那样翻消息列表找工具调用。
- 运行时参数（db_path、用哪个模型、功能开关）走 config["configurable"]，不放进 State：
  State 是“这道题的数据”，config 是“这次运行的设置”。

后续每天在这张图上加节点：D5 guard、D6 repair、D7 linking、D8 values、D9 glossary……

D5 已加入 guard 节点：generate → guard → execute，护栏不通过就不执行，直接结束。
"""

from __future__ import annotations

import re
from typing import TypedDict

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph

from tablechat import db, guard
from tablechat.config import MAX_ROWS, SQL_TIMEOUT, Flags
from tablechat.llm import get_llm


# ─────────────────────────── State ───────────────────────────
class A0State(TypedDict, total=False):
    question: str  # 用户问题（不含 evidence）
    evidence: str  # 外部知识 / 业务口径（BIRD 的 evidence），可以为空
    schema_text: str  # 给模型看的表结构文本（load_schema 写入）
    raw_output: str  # 模型原始输出（调试用：SQL 抽取失败时看这里）
    sql: str | None  # 抽取出的 SQL（generate 写入）
    result: db.QueryResult | None  # 执行结果（execute 写入）
    error: str | None  # 没抽到 SQL / 护栏拒绝 / SQL 执行出错时的信息。D6 的修正节点就读这个字段
    blocked_rule: str | None  # D5：被护栏拦下时命中的规则名，便于统计与排查
    attempts: int  # 已经生成过几次 SQL。A0 恒为 1；D6 修正循环用它限制次数


def _cfg(config: RunnableConfig) -> dict:
    return config.get("configurable") or {}


def _flags(config: RunnableConfig) -> Flags:
    return _cfg(config).get("flags") or Flags()


# ─────────────────────────── 节点 1：取表结构（不调用模型） ───────────────────────────
def load_schema(state: A0State, config: RunnableConfig) -> dict:
    f = _flags(config)
    text = db.describe_schema(_cfg(config)["db_path"], sample_rows=f.samples, with_descriptions=f.col_desc)
    return {"schema_text": text}


# ─────────────────────────── 节点 2：生成 SQL（唯一一次模型调用） ───────────────────────────
SYSTEM_PROMPT = """You are a SQLite expert. Given a database schema, optional external knowledge and a question,
write ONE SQLite query that answers the question.

Rules:
- Select only the columns the question asks for, in the order they are mentioned. Do not add extra
  columns such as ids or names unless they are asked for.
- If external knowledge is given, follow its definitions and formulas exactly.
- Quote table/column names containing spaces or special characters with backticks.
- Use only tables and columns that exist in the schema.
- Output the final query in a single ```sql code block. Keep any explanation short."""

USER_TEMPLATE = """Database schema:
{schema}

{evidence_line}Question: {question}"""


def build_messages(state: A0State) -> list[dict]:
    ev = (state.get("evidence") or "").strip()
    user = USER_TEMPLATE.format(schema=state["schema_text"],
                                evidence_line=f"External knowledge: {ev}\n" if ev else "",
                                question=state["question"])
    return [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user}]


_FENCE = re.compile(r"```(?:sqlite|sql)?[ \t]*\n?(.*?)```", re.S | re.I)  # sqlite 要写在 sql 前面
_BARE = re.compile(r"\b(WITH|SELECT)\b.*", re.S | re.I)


def extract_sql(text: str) -> str | None:
    """从模型输出里取 SQL：优先最后一个 ``` 代码块；没有代码块时，取从第一个 SELECT / WITH 开始的部分。"""
    blocks = [b.strip() for b in _FENCE.findall(text or "") if b.strip()]
    sql = blocks[-1] if blocks else None
    if sql is None:
        m = _BARE.search(text or "")
        sql = m.group(0).strip() if m else None
    if not sql:
        return None
    return sql.rstrip().rstrip(";").strip() or None


def generate(state: A0State, config: RunnableConfig) -> dict:
    llm = get_llm(_cfg(config).get("llm_kind", "main"))
    msg = llm.invoke(build_messages(state), config)
    text = msg.content if isinstance(msg.content, str) else str(msg.content)
    sql = extract_sql(text)
    return {"raw_output": text, "sql": sql, "attempts": state.get("attempts", 0) + 1,
            "error": None if sql else "模型输出里没有找到 SQL"}


def after_generate(state: A0State, config: RunnableConfig) -> str:
    if not state.get("sql"):
        return END
    return "guard" if _flags(config).guard else "execute"


# ─────────────────────────── 节点 2.5：护栏（不调用模型） ───────────────────────────
def guard_node(state: A0State, config: RunnableConfig) -> dict:
    """执行前的最后一道解析层检查。详见 guard.py 的模块说明。"""
    f = _flags(config)
    g = guard.check(state["sql"], add_limit=f.add_limit)
    if not g.ok:
        return {"error": f"护栏拒绝执行：{g.reason}", "blocked_rule": g.rule}
    # 产品模式下护栏可能补了 LIMIT，把改写后的 SQL 写回 State，执行的就是这一条
    return {"sql": g.sql, "error": None, "blocked_rule": None}


def after_guard(state: A0State) -> str:
    return END if state.get("blocked_rule") else "execute"


# ─────────────────────────── 节点 3：执行（不调用模型） ───────────────────────────
def execute(state: A0State, config: RunnableConfig) -> dict:
    r = db.run_sql(_cfg(config)["db_path"], state["sql"], SQL_TIMEOUT, MAX_ROWS)
    return {"result": r, "error": r.error}


# ─────────────────────────── 组图 ───────────────────────────
def build_workflow_graph():
    b = StateGraph(A0State)
    b.add_node(load_schema)
    b.add_node(generate)
    b.add_node("guard", guard_node)
    b.add_node(execute)
    b.add_edge(START, "load_schema")
    b.add_edge("load_schema", "generate")
    b.add_conditional_edges("generate", after_generate, ["guard", "execute", END])
    b.add_conditional_edges("guard", after_guard, ["execute", END])
    b.add_edge("execute", END)
    return b.compile()


def make_config(db_path, llm_kind: str = "main", flags: Flags | None = None) -> RunnableConfig:
    return {"configurable": {"db_path": str(db_path), "llm_kind": llm_kind, "flags": flags or Flags()},
            "recursion_limit": 20}
