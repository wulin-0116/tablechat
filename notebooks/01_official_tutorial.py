"""D1：LangGraph 官方教程「Build a custom SQL agent」本地可运行版。

来源：https://docs.langchain.com/oss/python/langgraph/sql-agent （2026-12-14 访问）
相对原教程只做了 4 处必要改动，其余逻辑保持原样，方便对照阅读：
  [改1] 模型：init_chat_model("gpt-6.1-sol") → 读 .env 的中转接口，use_responses_api=False（D0 ping 的结论）
  [改2] import：原教程用 `langchain.tools` / `langchain.messages`，它们属于 `langchain` 包，
        我们没装这个包；同样的东西在 `langchain_core` 里，改成从那里导入
  [改3] 下载 Chinook：原教程用 requests，改为标准库 urllib，少装一个包
  [改4] 运行入口：加了命令行参数（问题 / --trace / --mermaid），原教程是写死的一个问题
  [改5] 安全上限：运行时传 recursion_limit=30。langgraph 1.3.3 的默认上限是 10007 步（旧版是 25），
        SQL 一直报错时原教程会循环几千次、调用几千次模型。为什么会这样，见 D1 教程第 4 节。
  [改6] --explain：在 generate_query 的系统提示词末尾追加“必须说明假设”的要求（实验记录 E001）。
        不加 --explain 时与原教程行为一致，方便前后对比。

用法：
  uv run python notebooks/01_official_tutorial.py
  uv run python notebooks/01_official_tutorial.py "哪个国家的客户消费总额最高？"
  uv run python notebooks/01_official_tutorial.py --trace "..."   # 看每个节点的输入输出
"""

from __future__ import annotations

import os
import pathlib
import sqlite3
import sys
import time
import urllib.request
from typing import Literal

from dotenv import load_dotenv
from langchain_core.messages import AIMessage  # [改2]
from langchain_core.tools import tool  # [改2]
from langchain_openai import ChatOpenAI
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode

load_dotenv()

# ─────────────────────────────────────────────────────────────
# 1. 选模型                                         [改1]
# ─────────────────────────────────────────────────────────────
model = ChatOpenAI(
    model=os.environ["LLM_FAST_MODEL"],  # 先用快模型（gpt-6.1-sol），省时间
    base_url=os.environ["LLM_BASE_URL"],
    api_key=os.environ["LLM_API_KEY"],
    use_responses_api=False,
    timeout=60,
    max_retries=1,
)

# ─────────────────────────────────────────────────────────────
# 2. 准备数据库：Chinook（数字音乐商店，11 张表）     [改3]
# ─────────────────────────────────────────────────────────────
DB_PATH = pathlib.Path(__file__).resolve().parents[1] / "data" / "Chinook.db"
if not DB_PATH.exists():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    url = "https://storage.googleapis.com/benchmarks-artifacts/chinook/Chinook.db"
    print(f"下载 {url}")
    urllib.request.urlretrieve(url, DB_PATH)


def connect() -> sqlite3.Connection:
    return sqlite3.connect(DB_PATH)


# ─────────────────────────────────────────────────────────────
# 3. 三个工具：列出表 / 看表结构 / 执行 SQL
#    （原教程原样，只把 "Chinook.db" 换成 DB_PATH）
# ─────────────────────────────────────────────────────────────
@tool
def sql_db_list_tables() -> str:
    """Input is an empty string, output is a comma-separated list of tables in the database."""
    con = connect()
    try:
        cursor = con.cursor()
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table';")
        tables = [row[0] for row in cursor.fetchall() if not row[0].startswith("sqlite_")]
        return ", ".join(tables)
    finally:
        con.close()


@tool
def sql_db_schema(table_names: str) -> str:
    """Input to this tool is a comma-separated list of tables, output is the schema and sample rows for those tables.
    Be sure that the tables actually exist by calling sql_db_list_tables first!
    Example Input: table1, table2, table3"""
    con = connect()
    try:
        cursor = con.cursor()
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table';")
        valid_tables = {row[0] for row in cursor.fetchall() if not row[0].startswith("sqlite_")}
        results = []
        for table in table_names.split(","):
            table = table.strip()
            if table not in valid_tables:
                results.append(f"Error: table_names {{{table!r}}} not found in database")
                continue
            cursor.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?;", (table,))
            schema_row = cursor.fetchone()
            if schema_row:
                results.append(schema_row[0])
                try:
                    quoted_table = '"' + table.replace('"', '""') + '"'
                    cursor.execute(f"SELECT * FROM {quoted_table} LIMIT 3;")
                    rows = cursor.fetchall()
                    if rows:
                        col_names = [d[0] for d in cursor.description]
                        results.append(
                            f"/*\n3 rows from {table} table:\n"
                            + "\t".join(col_names) + "\n"
                            + "\n".join("\t".join(str(x) for x in row) for row in rows)
                            + "\n*/"
                        )
                except Exception as e:  # noqa: BLE001
                    results.append(f"Error fetching sample rows: {e}")
        return "\n\n".join(results)
    finally:
        con.close()


@tool
def sql_db_query(query: str) -> str:
    """Input to this tool is a detailed and correct SQL query, output is a result from the database.
    If the query is not correct, an error message will be returned.
    If an error is returned, rewrite the query, check the query, and try again.
    If you encounter an issue with Unknown column 'xxxx' in 'field list', use sql_db_schema to query the correct table fields."""
    con = connect()
    try:
        cursor = con.cursor()
        cursor.execute(query)
        return str(cursor.fetchall())
    except Exception as e:  # noqa: BLE001
        return f"Error: {e}"
    finally:
        con.close()


tools = [sql_db_list_tables, sql_db_schema, sql_db_query]

# ─────────────────────────────────────────────────────────────
# 4. 节点（原教程原样）
# ─────────────────────────────────────────────────────────────
get_schema_tool = next(t for t in tools if t.name == "sql_db_schema")
get_schema_node = ToolNode([get_schema_tool], name="get_schema")

run_query_tool = next(t for t in tools if t.name == "sql_db_query")
run_query_node = ToolNode([run_query_tool], name="run_query")


# 节点 A：不问模型，直接“伪造”一次工具调用，把所有表名塞进对话
def list_tables(state: MessagesState):
    tool_call = {"name": "sql_db_list_tables", "args": {}, "id": "abc123", "type": "tool_call"}
    tool_call_message = AIMessage(content="", tool_calls=[tool_call])
    list_tables_tool = next(t for t in tools if t.name == "sql_db_list_tables")
    tool_message = list_tables_tool.invoke(tool_call)
    response = AIMessage(f"Available tables: {tool_message.content}")
    return {"messages": [tool_call_message, tool_message, response]}


# 节点 B：强制模型调用 sql_db_schema（tool_choice="any" = 必须调某个工具）
def call_get_schema(state: MessagesState):
    llm_with_tools = model.bind_tools([get_schema_tool], tool_choice="any")
    response = llm_with_tools.invoke(state["messages"])
    return {"messages": [response]}


generate_query_system_prompt = """
You are an agent designed to interact with a SQL database.
Given an input question, create a syntactically correct {dialect} query to run,
then look at the results of the query and return the answer. Unless the user
specifies a specific number of examples they wish to obtain, always limit your
query to at most {top_k} results.

You can order the results by a relevant column to return the most interesting
examples in the database. Never query for all the columns from a specific table,
only ask for the relevant columns given the question.

DO NOT make any DML statements (INSERT, UPDATE, DELETE, DROP etc.) to the database.
""".format(dialect="sqlite", top_k=5)

# [改6] 只在 --explain 时追加。原教程提示词保持不动，方便做前后对比。
EXPLAIN_ASSUMPTIONS = """
When you give the final answer (not when calling a tool), you MUST begin with a section
titled "假设 / Assumptions" that lists every interpretation you made which the user did
not state explicitly, for example:
- a column or table name you corrected or guessed (e.g. user said "Nme", you used "Name");
- which of several similar columns you chose and why (e.g. Customer.Country vs Invoice.BillingCountry);
- any default you applied (time range, row limit, rounding, how ties are handled).
If you made no assumptions, write "假设：无". Then give the answer. Reply in the user's language.
"""
if "--explain" in sys.argv:
    generate_query_system_prompt += EXPLAIN_ASSUMPTIONS


# 节点 C：生成 SQL；不强制调工具 —— 模型觉得能回答了就直接回文字，图就结束
def generate_query(state: MessagesState):
    system_message = {"role": "system", "content": generate_query_system_prompt}
    llm_with_tools = model.bind_tools([run_query_tool])
    response = llm_with_tools.invoke([system_message] + state["messages"])
    return {"messages": [response]}


check_query_system_prompt = """
You are a SQL expert with a strong attention to detail.
Double check the {dialect} query for common mistakes, including:
- Using NOT IN with NULL values
- Using UNION when UNION ALL should have been used
- Using BETWEEN for exclusive ranges
- Data type mismatch in predicates
- Properly quoting identifiers
- Using the correct number of arguments for functions
- Casting to the correct data type
- Using the proper columns for joins

If there are any of the above mistakes, rewrite the query. If there are no mistakes,
just reproduce the original query.

You will call the appropriate tool to execute the query after running this check.
""".format(dialect="sqlite")


# 节点 D：让模型“自查”一遍 SQL，再强制以工具调用形式输出
def check_query(state: MessagesState):
    system_message = {"role": "system", "content": check_query_system_prompt}
    tool_call = state["messages"][-1].tool_calls[0]
    user_message = {"role": "user", "content": tool_call["args"]["query"]}
    llm_with_tools = model.bind_tools([run_query_tool], tool_choice="any")
    response = llm_with_tools.invoke([system_message, user_message])
    response.id = state["messages"][-1].id  # 用同一个 id → 覆盖上一条消息，而不是追加
    return {"messages": [response]}


# ─────────────────────────────────────────────────────────────
# 5. 组图（原教程原样）
# ─────────────────────────────────────────────────────────────
def should_continue(state: MessagesState) -> Literal[END, "check_query"]:
    last_message = state["messages"][-1]
    if not last_message.tool_calls:
        return END
    return "check_query"


builder = StateGraph(MessagesState)
builder.add_node(list_tables)
builder.add_node(call_get_schema)
builder.add_node(get_schema_node, "get_schema")
builder.add_node(generate_query)
builder.add_node(check_query)
builder.add_node(run_query_node, "run_query")

builder.add_edge(START, "list_tables")
builder.add_edge("list_tables", "call_get_schema")
builder.add_edge("call_get_schema", "get_schema")
builder.add_edge("get_schema", "generate_query")
builder.add_conditional_edges("generate_query", should_continue)
builder.add_edge("check_query", "run_query")
builder.add_edge("run_query", "generate_query")

agent = builder.compile()


# ─────────────────────────────────────────────────────────────
# 6. 运行                                           [改4]
# ─────────────────────────────────────────────────────────────
def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    trace = "--trace" in sys.argv
    question = args[0] if args else "Which genre on average has the longest tracks?"
    print(f"问题：{question}\n")

    start, llm_calls = time.time(), 0
    config = {"recursion_limit": 30}  # [改5] 最多 30 个节点步，约等于 9 轮“生成→自查→执行”
    if trace:
        # updates 模式：每个节点跑完，打印“这个节点往 State 里加了什么”
        for chunk in agent.stream({"messages": [{"role": "user", "content": question}]},
                                  config, stream_mode="updates"):
            for node, update in chunk.items():
                print(f"━━━━━━━━ 节点：{node} ━━━━━━━━")
                for m in update["messages"]:
                    m.pretty_print()
                if node in {"call_get_schema", "generate_query", "check_query"}:
                    llm_calls += 1
    else:
        # values 模式（原教程用法）：每一步打印 State 里最新的一条消息
        for step in agent.stream({"messages": [{"role": "user", "content": question}]},
                                 config, stream_mode="values"):
            step["messages"][-1].pretty_print()
    print(f"\n耗时 {time.time() - start:.1f}s" + (f"，大模型调用 {llm_calls} 次" if trace else ""))
    # 画图：把 Mermaid 文本贴到 https://mermaid.live 就能看到图（不需要联网渲染）
    if "--mermaid" in sys.argv:
        print(agent.get_graph().draw_mermaid())


if __name__ == "__main__":
    main()