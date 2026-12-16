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
D6 已加入 repair 节点：出错（护栏拒绝 / SQL 报错 / 可选的空结果）时带着报错让模型重写，
最多 max_attempts 次，并检测"改了跟没改一样"的重复 SQL。
"""

from __future__ import annotations

import hashlib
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
    attempts: int  # 已经生成过几次 SQL（含第一次）。D6 的修正循环用它限制次数
    history: list[dict]  # D6：每次尝试的 {sql, error, source}，评测和排查都靠它
    stop_reason: str | None  # D6：循环为什么停 —— ok / max_attempts / repeated_sql / no_sql


def _cfg(config: RunnableConfig) -> dict:
    return config.get("configurable") or {}


def _flags(config: RunnableConfig) -> Flags:
    return _cfg(config).get("flags") or Flags()


# ─────────────────────────── 故障注入（只用于评测修正循环） ───────────────────────────
def _corrupt_schema(text: str, ratio: float, seed: str, names: list[str]) -> str:
    """按比例改掉表结构文本里的列名（删掉中间一个字母），模拟过时/错误的元数据。

    列名由 db.column_names() 从数据库直接读出，不去解析 DDL 文本 —— DDL 的排版各库不同，
    靠正则提取很脆弱。只改给模型看的文本，数据库本身不动，所以模型照着写的 SQL 会报
    "no such column"，正好用来测修正循环。seed 固定，同一道题每次注入的故障相同，实验可复现。
    只动不含空格的列名：含空格的列名必定带反引号，改了容易连引号一起错乱。
    """
    names = [n for n in names if len(n) > 3 and " " not in n]
    if not names or ratio <= 0:
        return text
    k = max(1, round(len(names) * ratio))
    digest = hashlib.sha256(seed.encode()).digest()
    picked = sorted(names, key=lambda n: hashlib.sha256((seed + n).encode()).hexdigest())[:k]
    out = text
    for i, name in enumerate(picked):
        cut = 1 + digest[i % len(digest)] % max(1, len(name) - 2)
        out = re.sub(rf"\b{re.escape(name)}\b", name[:cut] + name[cut + 1:], out)
    return out


# ─────────────────────────── 节点 1：取表结构（不调用模型） ───────────────────────────
def _true_schema(state: A0State, config: RunnableConfig) -> str:
    f = _flags(config)
    return db.describe_schema(_cfg(config)["db_path"], sample_rows=f.samples, with_descriptions=f.col_desc)


def load_schema(state: A0State, config: RunnableConfig) -> dict:
    f = _flags(config)
    text = _true_schema(state, config)
    if f.schema_noise > 0:  # 故障注入：只影响第一次生成，repair 节点读真实表结构
        text = _corrupt_schema(text, f.schema_noise, state.get("question", ""),
                               db.column_names(_cfg(config)["db_path"]))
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
    out = {"raw_output": text, "sql": sql, "attempts": state.get("attempts", 0) + 1,
           "error": None if sql else "模型输出里没有找到 SQL", "blocked_rule": None}
    if sql is None:
        out["stop_reason"] = "no_sql"
    return out


def after_generate(state: A0State, config: RunnableConfig) -> str:
    if not state.get("sql"):
        return END  # 模型没给 SQL，重写也多半给不出，直接结束（stop_reason=no_sql）
    return "guard" if _flags(config).guard else "execute"


# ─────────────────────────── 节点 2.5：护栏（不调用模型） ───────────────────────────
def guard_node(state: A0State, config: RunnableConfig) -> dict:
    """执行前的最后一道解析层检查。详见 guard.py 的模块说明。"""
    f = _flags(config)
    g = guard.check(state["sql"], add_limit=f.add_limit)
    if not g.ok:
        out = {"error": f"护栏拒绝执行：{g.reason}", "blocked_rule": g.rule}
        _, reason = _repair_decision({**state, **out}, config)
        return {**out, "stop_reason": reason}
    # 产品模式下护栏可能补了 LIMIT，把改写后的 SQL 写回 State，执行的就是这一条
    return {"sql": g.sql, "error": None, "blocked_rule": None}


def _route_after_failure(state: A0State, config: RunnableConfig) -> str:
    go, _ = _repair_decision(state, config)
    return "repair" if go else END


def after_guard(state: A0State, config: RunnableConfig) -> str:
    return "execute" if not state.get("blocked_rule") else _route_after_failure(state, config)


# ─────────────────────────── 节点 3：执行（不调用模型） ───────────────────────────
def execute(state: A0State, config: RunnableConfig) -> dict:
    r = db.run_sql(_cfg(config)["db_path"], state["sql"], SQL_TIMEOUT, MAX_ROWS)
    out: dict = {"result": r, "error": r.error}
    _, reason = _repair_decision({**state, **out}, config)
    out["stop_reason"] = reason
    return out


def after_execute(state: A0State, config: RunnableConfig) -> str:
    return _route_after_failure(state, config)


# ─────────────────────────── 节点 4：修正（调用模型） ───────────────────────────
def _is_empty_result(state: A0State) -> bool:
    r = state.get("result")
    return r is not None and r.ok and not r.rows


def _repair_decision(state: A0State, config: RunnableConfig) -> tuple[bool, str | None]:
    """要不要进修正，以及不进的原因（写进 stop_reason，评测要靠它分类）。"""
    f = _flags(config)
    failed = bool(state.get("error")) or (f.repair_on_empty and _is_empty_result(state))
    if not failed:
        return False, "ok"
    if not f.repair or f.max_attempts <= 1:
        return False, "repair_off"
    if state.get("attempts", 0) >= f.max_attempts:
        return False, "max_attempts"
    return True, None


REPAIR_PROMPT = """The SQLite query you wrote failed. Fix it.

Database schema:
{schema}

{evidence_line}Question: {question}

Previous attempts:
{attempts}

Rules:
- Read the error message carefully; it usually names the exact column or table that is wrong.
- Only use tables and columns that appear in the schema above.
- Do not repeat a query you already tried — change what actually caused the error.
- Keep the same output columns the question asks for.
- Output the corrected query in a single ```sql code block."""


def _format_history(history: list[dict]) -> str:
    lines = []
    for i, h in enumerate(history, start=1):
        lines.append(f"Attempt {i}:\n```sql\n{h['sql']}\n```\nError: {h['error']}")
    return "\n\n".join(lines)


def repair(state: A0State, config: RunnableConfig) -> dict:
    """带着报错信息重写 SQL。和 generate 的区别只在提示词：多了历史尝试和报错。"""
    history = list(state.get("history") or [])
    err = state.get("error") or ("查询结果为空" if _is_empty_result(state) else "unknown")
    history.append({"sql": state.get("sql"), "error": err,
                    "source": "guard" if state.get("blocked_rule") else "execute"})

    ev = (state.get("evidence") or "").strip()
    # 修正时用真实表结构：故障注入模拟的是"第一次拿到的元数据不对"，
    # 重写时理应重新取一次。正常跑（schema_noise=0）时两者完全相同。
    schema = _true_schema(state, config) if _flags(config).schema_noise > 0 else state["schema_text"]
    prompt = REPAIR_PROMPT.format(schema=schema,
                                  evidence_line=f"External knowledge: {ev}\n" if ev else "",
                                  question=state["question"],
                                  attempts=_format_history(history))
    llm = get_llm(_cfg(config).get("llm_kind", "main"))
    msg = llm.invoke([{"role": "user", "content": prompt}], config)
    text = msg.content if isinstance(msg.content, str) else str(msg.content)
    new_sql = extract_sql(text)

    out: dict = {"raw_output": text, "history": history,
                 "attempts": state.get("attempts", 0) + 1, "blocked_rule": None}
    if new_sql is None:
        # 重写时没给出 SQL：保留上一条 SQL（评测仍以它为准），停止循环
        return {**out, "sql": state.get("sql"), "error": err, "stop_reason": "no_sql"}
    if any(_norm(new_sql) == _norm(h["sql"]) for h in history):
        # 改了跟没改一样：再循环下去只是浪费调用
        return {**out, "sql": new_sql, "error": err, "stop_reason": "repeated_sql"}
    return {**out, "sql": new_sql, "error": None}


def _norm(sql: str | None) -> str:
    """比较两条 SQL 是否"实质相同"：忽略大小写、空白和末尾分号。"""
    return " ".join((sql or "").split()).rstrip(";").strip().lower()


def after_repair(state: A0State, config: RunnableConfig) -> str:
    if state.get("stop_reason") in ("no_sql", "repeated_sql"):
        return END
    return "guard" if _flags(config).guard else "execute"


# ─────────────────────────── 组图 ───────────────────────────
def build_workflow_graph():
    b = StateGraph(A0State)
    b.add_node(load_schema)
    b.add_node(generate)
    b.add_node("guard", guard_node)
    b.add_node(execute)
    b.add_node("repair", repair)
    b.add_edge(START, "load_schema")
    b.add_edge("load_schema", "generate")
    b.add_conditional_edges("generate", after_generate, ["guard", "execute", END])
    b.add_conditional_edges("guard", after_guard, ["execute", "repair", END])
    b.add_conditional_edges("execute", after_execute, ["repair", END])
    b.add_conditional_edges("repair", after_repair, ["guard", "execute", END])
    return b.compile()


def make_config(db_path, llm_kind: str = "main", flags: Flags | None = None) -> RunnableConfig:
    return {"configurable": {"db_path": str(db_path), "llm_kind": llm_kind, "flags": flags or Flags()},
            "recursion_limit": 40}  # 修正循环每轮 3 个节点，max_attempts=3 时最多约 12 步
