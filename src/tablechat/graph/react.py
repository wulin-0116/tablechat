"""R0：官方教程的 ReAct 图，结构不变，换成项目自己的 db / llm 模块。

与 D1 notebook 的区别：
- 工具不再写死数据库：db_path 通过运行时 config 传入（config["configurable"]["db_path"]），
  模型看不到这个参数，也改不了它。
- 执行用 db.run_sql：只读、30s 超时、最多返回 50 行。
- 表结构用 db.describe_schema：附带 BIRD 的列说明。
- 提示词加入 evidence（BIRD 的外部知识提示），并要求说明假设（E001 的提示词方案，保留作为基线）。

D4 会在这个文件旁边新建 workflow.py（A0 固定工作流），两者在 BIRD 上对比。

D4 补充 R0+：流程完全不变，只在 generate_query 的提示词后追加 OUTPUT_RULES（和 A0 同样的输出约束），
由 config["configurable"]["output_rules"]=True 打开。用来把 R0 与 A0 的差距拆成
“提示词/输出约束”（R0 → R0+）和“流程本身”（R0+ → A0）两部分。
"""

from __future__ import annotations

from typing import Literal

from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode

from tablechat import db
from tablechat.config import MAX_ROWS, SQL_TIMEOUT
from tablechat.llm import get_llm


def _db_path(config: RunnableConfig) -> str:
    try:
        return config["configurable"]["db_path"]
    except (KeyError, TypeError):
        raise ValueError('运行时必须传 config={"configurable": {"db_path": ...}}') from None


# ─────────────────────────── 工具 ───────────────────────────
# 参数里的 config: RunnableConfig 会由 LangChain 自动注入，不会出现在给模型看的工具说明里。
@tool
def sql_db_list_tables(config: RunnableConfig) -> str:
    """Output is a comma-separated list of tables in the database."""
    return ", ".join(db.list_tables(_db_path(config)))


@tool
def sql_db_schema(table_names: str, config: RunnableConfig) -> str:
    """Input is a comma-separated list of tables, output is the schema, sample rows and
    column descriptions for those tables. Example Input: table1, table2"""
    tables = [t.strip() for t in table_names.split(",") if t.strip()]
    text = db.describe_schema(_db_path(config), tables)
    return text or f"Error: none of {tables} found. Call sql_db_list_tables first."


@tool
def sql_db_query(query: str, config: RunnableConfig) -> str:
    """Input is a correct SQLite query, output is the result (header + rows).
    If an error is returned, rewrite the query and try again."""
    return db.format_result(db.run_sql(_db_path(config), query, SQL_TIMEOUT, MAX_ROWS))


# ─────────────────────────── 节点 ───────────────────────────
def list_tables(state: MessagesState, config: RunnableConfig):
    call = {"name": "sql_db_list_tables", "args": {}, "id": "list_tables_0", "type": "tool_call"}
    tool_msg = sql_db_list_tables.invoke(call, config)
    return {"messages": [AIMessage(content="", tool_calls=[call]), tool_msg,
                         AIMessage(f"Available tables: {tool_msg.content}")]}


def _kind(config: RunnableConfig) -> str:
    """用主模型还是快模型：评测时通过 config["configurable"]["llm_kind"] 切换，默认主模型。"""
    return (config.get("configurable") or {}).get("llm_kind", "main")


def call_get_schema(state: MessagesState, config: RunnableConfig):
    llm = get_llm(_kind(config)).bind_tools([sql_db_schema], tool_choice="any")
    return {"messages": [llm.invoke(state["messages"])]}


GENERATE_PROMPT = """You are an agent designed to interact with a SQLite database.
Given an input question, create a syntactically correct SQLite query to run, then look at
the results of the query and return the answer.
Only select the columns needed to answer the question. Never query all columns of a table.
DO NOT make any DML statements (INSERT, UPDATE, DELETE, DROP etc.) to the database.

When you give the final answer (not when calling a tool), first list under "Assumptions"
any interpretation the user did not state explicitly (corrected names, which of several
similar columns you chose, defaults such as ordering or limits). If none, write "Assumptions: none".
Answer in the same language as the user's question."""


# R0+ 追加的输出约束：前两条与 A0 的 SYSTEM_PROMPT 对应，后三条针对 E004 里 R0 的错误形状
# （把 SQL 当中间步骤、在文字里算最终数字、把上一步查到的 id 写死进最后一条 SQL）。
OUTPUT_RULES = """

Output rules — the LAST query you execute is returned to the user as the answer table:
- Select only the columns the question asks for, in the order they are mentioned. Do not add extra
  columns such as ids, names, counts or intermediate values unless they are asked for.
- If a hint / external knowledge is given, follow its definitions and formulas exactly.
- The last query must by itself compute the final answer (percentages, differences, comparisons,
  "which one" decisions). Do not finish the calculation in your text.
- Exploratory queries are fine, but do not hard-code ids or values you looked up earlier into the last
  query; express them with joins, subqueries or filters instead.
- After exploring, always run the final answer query before writing your final answer."""


def _prompt(config: RunnableConfig) -> str:
    rules = (config.get("configurable") or {}).get("output_rules", False)
    return GENERATE_PROMPT + (OUTPUT_RULES if rules else "")


def generate_query(state: MessagesState, config: RunnableConfig):
    llm = get_llm(_kind(config)).bind_tools([sql_db_query])
    return {"messages": [llm.invoke([{"role": "system", "content": _prompt(config)}] + state["messages"])]}


CHECK_PROMPT = """You are a SQLite expert. Double check the query for common mistakes:
NOT IN with NULL values, UNION vs UNION ALL, BETWEEN for exclusive ranges, data type mismatch,
quoting identifiers (use double quotes or backticks for names with spaces), wrong number of
function arguments, casting, join columns.
If there are mistakes, rewrite the query; otherwise reproduce it exactly. Then call the tool."""


def check_query(state: MessagesState, config: RunnableConfig):
    last = state["messages"][-1]
    llm = get_llm(_kind(config)).bind_tools([sql_db_query], tool_choice="any")
    resp = llm.invoke([{"role": "system", "content": CHECK_PROMPT},
                       {"role": "user", "content": last.tool_calls[0]["args"]["query"]}])
    resp.id = last.id  # 同 id → 替换 generate_query 那条消息（D1 教程 3.3 节）
    return {"messages": [resp]}


def should_continue(state: MessagesState) -> Literal["check_query", "__end__"]:
    return "check_query" if state["messages"][-1].tool_calls else END


# ─────────────────────────── 组图 ───────────────────────────
def build_react_graph():
    b = StateGraph(MessagesState)
    b.add_node(list_tables)
    b.add_node(call_get_schema)
    b.add_node("get_schema", ToolNode([sql_db_schema], name="get_schema"))
    b.add_node(generate_query)
    b.add_node(check_query)
    b.add_node("run_query", ToolNode([sql_db_query], name="run_query"))
    b.add_edge(START, "list_tables")
    b.add_edge("list_tables", "call_get_schema")
    b.add_edge("call_get_schema", "get_schema")
    b.add_edge("get_schema", "generate_query")
    b.add_conditional_edges("generate_query", should_continue)
    b.add_edge("check_query", "run_query")
    b.add_edge("run_query", "generate_query")
    return b.compile()


def make_config(db_path, recursion_limit: int = 30) -> RunnableConfig:
    return {"configurable": {"db_path": str(db_path)}, "recursion_limit": recursion_limit}
