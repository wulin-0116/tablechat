"""A0 固定工作流：SQL 抽取、开关解析、整图运行（假模型，不需要网络和 BIRD）。"""

import sqlite3

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

import tablechat.graph.workflow as wf
from tablechat.agents import AGENTS, run_a0
from tablechat.config import Flags


# ─────────────────────────── extract_sql ───────────────────────────
@pytest.mark.parametrize("text, want", [
    ("```sql\nSELECT 1;\n```", "SELECT 1"),
    ("思路……\n```sql\nSELECT a FROM t\n```\n修正：\n```sql\nSELECT b FROM t\n```", "SELECT b FROM t"),  # 取最后一块
    ("```\nselect x from t\n```", "select x from t"),  # 没写语言
    ("```SQLite\nSELECT 2\n```", "SELECT 2"),
    ("The query is: SELECT COUNT(*) FROM t;", "SELECT COUNT(*) FROM t"),  # 没有代码块
    ("WITH a AS (SELECT 1) SELECT * FROM a", "WITH a AS (SELECT 1) SELECT * FROM a"),
    ("I cannot answer this.", None),
    ("", None),
])
def test_extract_sql(text, want):
    assert wf.extract_sql(text) == want


def test_flags_parse():
    assert Flags.parse("") == Flags()
    f = Flags.parse("col_desc=0, samples=0")
    assert f.col_desc is False and f.samples == 0 and f.short() == "col_desc=False,samples=0"
    assert Flags().short() == "default"
    with pytest.raises(ValueError):
        Flags.parse("repair=1")  # D4 还没有这个开关


def test_build_messages_evidence_line():
    st = {"question": "Q?", "evidence": "x = y", "schema_text": "CREATE TABLE t(a)"}
    user = wf.build_messages(st)[1]["content"]
    assert "External knowledge: x = y\nQuestion: Q?" in user
    user2 = wf.build_messages({**st, "evidence": " "})[1]["content"]
    assert "External knowledge" not in user2 and user2.endswith("Question: Q?")


# ─────────────────────────── 整图 ───────────────────────────
class OneShot(BaseChatModel):
    reply: str = ""
    seen: list = []

    @property
    def _llm_type(self):
        return "oneshot"

    def _generate(self, messages, stop=None, run_manager=None, **kw):
        self.seen.append(messages)
        m = AIMessage(self.reply)
        m.usage_metadata = {"input_tokens": 100, "output_tokens": 5, "total_tokens": 105}
        return ChatResult(generations=[ChatGeneration(message=m)])


@pytest.fixture
def small_db(tmp_path):
    p = tmp_path / "t.sqlite"
    con = sqlite3.connect(p)
    con.execute("CREATE TABLE t (x INTEGER, name TEXT)")
    con.execute("INSERT INTO t VALUES (1,'a'),(2,'b')")
    con.commit()
    con.close()
    return p


def _use(monkeypatch, reply):
    model = OneShot(reply=reply, seen=[])
    monkeypatch.setattr(wf, "get_llm", lambda *a, **k: model)
    return model


def test_a0_one_call_and_state_fields(small_db, monkeypatch):
    model = _use(monkeypatch, "Count rows.\n```sql\nSELECT COUNT(*) FROM t;\n```")
    r = run_a0("how many?", "rows = records", small_db)
    assert r.error is None and r.pred_sql == "SELECT COUNT(*) FROM t"
    assert r.answer.splitlines()[-1] == "2"
    assert [c["node"] for c in r.llm_calls] == ["generate"]  # 只调用一次模型，且记录到了节点名
    assert r.llm_calls[0]["in_tokens"] == 100
    assert r.extra["attempts"] == 1 and r.extra["sql_error"] is None
    user = model.seen[0][1].content
    assert "CREATE TABLE t" in user and "External knowledge: rows = records" in user


def test_a0_sql_error_is_not_agent_error(small_db, monkeypatch):
    _use(monkeypatch, "```sql\nSELECT nme FROM t\n```")
    r = run_a0("names?", "", small_db)
    assert r.error is None  # SQL 写错是“答错”，不是 Agent 故障
    assert r.pred_sql == "SELECT nme FROM t" and "no such column" in r.extra["sql_error"]


def test_a0_no_sql_skips_execute(small_db, monkeypatch):
    _use(monkeypatch, "Sorry, I can't.")
    r = run_a0("?", "", small_db)
    assert r.pred_sql is None and r.answer is None
    assert r.extra["sql_error"] == "模型输出里没有找到 SQL" and r.extra["raw_output"] == "Sorry, I can't."


def test_a0_flags_change_schema_text(small_db, monkeypatch):
    model = _use(monkeypatch, "```sql\nSELECT 1\n```")
    run_a0("q", "", small_db)
    run_a0("q", "", small_db, flags=Flags(samples=0))
    with_rows, without_rows = model.seen[0][1].content, model.seen[1][1].content
    assert "rows from t" in with_rows and "rows from t" not in without_rows


def test_agents_registry():
    assert set(AGENTS) == {"r0", "r0p", "a0"}


# ─────────────────────────── D5：guard 节点 ───────────────────────────
def test_guard_blocks_before_execute(small_db, monkeypatch):
    """护栏拦下时不执行 SQL，error 和 blocked_rule 都要落到 State 上。"""
    _use(monkeypatch, "```sql\nDROP TABLE t\n```")
    r = run_a0("删表", "", small_db)
    assert r.error is None  # 被护栏拦住是正常结果，不是 Agent 故障
    assert r.pred_sql == "DROP TABLE t"  # 预测 SQL 仍然记录下来，评测要看它
    assert r.answer is None  # 没执行，所以没有结果
    assert r.extra["blocked_rule"] == "write_or_ddl"
    assert "护栏拒绝执行" in r.extra["sql_error"]


def test_guard_off_lets_sql_reach_db_layer(small_db, monkeypatch):
    """关掉护栏时，第二道防线（只读连接 + 授权器）仍然挡得住。"""
    _use(monkeypatch, "```sql\nDROP TABLE t\n```")
    r = run_a0("删表", "", small_db, flags=Flags(guard=False))
    assert r.extra["blocked_rule"] is None  # 没过护栏
    assert "not authorized" in r.extra["sql_error"].lower()  # 被数据库层拒绝


def test_guard_passes_normal_sql(small_db, monkeypatch):
    _use(monkeypatch, "```sql\nSELECT COUNT(*) FROM t\n```")
    r = run_a0("几行？", "", small_db)
    assert r.extra["blocked_rule"] is None and r.answer.splitlines()[-1] == "2"


def test_eval_mode_does_not_add_limit(small_db, monkeypatch):
    """默认（评测模式）不补 LIMIT；产品模式才补。"""
    _use(monkeypatch, "```sql\nSELECT x FROM t\n```")
    assert run_a0("q", "", small_db).pred_sql == "SELECT x FROM t"
    r = run_a0("q", "", small_db, flags=Flags(add_limit=True))
    assert r.pred_sql == "SELECT x FROM t LIMIT 1000"
