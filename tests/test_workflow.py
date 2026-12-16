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
    # bool / int / float 三种字段都要能从命令行解析（float 曾因 int(val) 被吞掉）
    assert Flags.parse("repair=0").repair is False
    assert Flags.parse("max_attempts=2").max_attempts == 2
    assert Flags.parse("schema_noise=0.3").schema_noise == 0.3
    assert Flags.parse("repair_on_empty=1").repair_on_empty is True
    with pytest.raises(ValueError):
        Flags.parse("linking=1")  # D7 才会有这个开关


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
    """护栏拦下时不执行 SQL，error 和 blocked_rule 都要落到 State 上。

    这里关掉 D6 的修正循环：开着的话会重写一次，blocked_rule 就被下一轮清掉了
    （护栏 + 修正的配合另见 test_repair_handles_guard_rejection）。
    """
    _use(monkeypatch, "```sql\nDROP TABLE t\n```")
    r = run_a0("删表", "", small_db, flags=Flags(repair=False))
    assert r.error is None  # 被护栏拦住是正常结果，不是 Agent 故障
    assert r.pred_sql == "DROP TABLE t"  # 预测 SQL 仍然记录下来，评测要看它
    assert r.answer is None  # 没执行，所以没有结果
    assert r.extra["blocked_rule"] == "write_or_ddl"
    assert "护栏拒绝执行" in r.extra["sql_error"]


def test_guard_off_lets_sql_reach_db_layer(small_db, monkeypatch):
    """关掉护栏时，第二道防线（只读连接 + 授权器）仍然挡得住。"""
    _use(monkeypatch, "```sql\nDROP TABLE t\n```")
    r = run_a0("删表", "", small_db, flags=Flags(guard=False, repair=False))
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


# ─────────────────────────── D6：修正循环 ───────────────────────────
class Sequence(BaseChatModel):
    """按顺序返回预设回复；最后一条之后一直返回最后一条。"""

    replies: list = []
    seen: list = []

    @property
    def _llm_type(self):
        return "sequence"

    def _generate(self, messages, stop=None, run_manager=None, **kw):
        self.seen.append(messages[-1].content)
        reply = self.replies[min(len(self.seen) - 1, len(self.replies) - 1)]
        m = AIMessage(reply)
        m.usage_metadata = {"input_tokens": 10, "output_tokens": 2, "total_tokens": 12}
        return ChatResult(generations=[ChatGeneration(message=m)])


def _seq(monkeypatch, *sqls):
    model = Sequence(replies=[f"```sql\n{s}\n```" if s else "I cannot answer." for s in sqls], seen=[])
    monkeypatch.setattr(wf, "get_llm", lambda *a, **k: model)
    return model


def test_repair_fixes_broken_sql(small_db, monkeypatch):
    """核心路径：第一次 SQL 报错，带着报错重写后成功。"""
    model = _seq(monkeypatch, "SELECT nme FROM t", "SELECT COUNT(*) FROM t")
    r = run_a0("多少行？", "", small_db)
    assert r.pred_sql == "SELECT COUNT(*) FROM t"
    assert r.answer.splitlines()[-1] == "2"
    assert r.extra["attempts"] == 2 and r.extra["stop_reason"] == "ok"
    assert len(r.extra["history"]) == 1
    assert r.extra["history"][0]["error"].startswith("no such column")
    # 修正提示词里必须带上报错信息，否则模型等于重猜一次
    assert "no such column: nme" in model.seen[1]
    assert "SELECT nme FROM t" in model.seen[1]


def test_repair_stops_at_max_attempts(small_db, monkeypatch):
    """一直改不对时必须停 —— 这是 D1 里 ReAct 撞上递归上限的那个问题。"""
    _seq(monkeypatch, "SELECT a FROM t", "SELECT b FROM t", "SELECT c FROM t", "SELECT d FROM t")
    r = run_a0("q", "", small_db)
    assert r.extra["attempts"] == 3 and len(r.llm_calls) == 3  # 默认 max_attempts=3
    assert r.extra["stop_reason"] == "max_attempts"
    assert r.error is None  # 改不对是正常结果，不是 Agent 故障


def test_repair_detects_repeated_sql(small_db, monkeypatch):
    """改了跟没改一样（只差大小写和空白）就停，别浪费调用。"""
    _seq(monkeypatch, "SELECT nme FROM t", "select  NME   from t ;")
    r = run_a0("q", "", small_db)
    assert r.extra["stop_reason"] == "repeated_sql" and len(r.llm_calls) == 2


def test_repair_handles_guard_rejection(small_db, monkeypatch):
    """护栏拒绝也要能修 —— 来源记在 history 的 source 字段里。"""
    _seq(monkeypatch, "DROP TABLE t", "SELECT COUNT(*) FROM t")
    r = run_a0("删表", "", small_db)
    assert r.extra["stop_reason"] == "ok" and r.pred_sql == "SELECT COUNT(*) FROM t"
    assert r.extra["history"][0]["source"] == "guard"
    assert "护栏拒绝执行" in r.extra["history"][0]["error"]


def test_repair_without_sql_keeps_previous(small_db, monkeypatch):
    """重写时模型没给 SQL：保留上一条（评测仍以它为准），并停止循环。"""
    _seq(monkeypatch, "SELECT nme FROM t", None)
    r = run_a0("q", "", small_db)
    assert r.pred_sql == "SELECT nme FROM t" and r.extra["stop_reason"] == "no_sql"


@pytest.mark.parametrize("flags", [Flags(repair=False), Flags(max_attempts=1)])
def test_repair_can_be_turned_off(small_db, monkeypatch, flags):
    """消融用：关掉修正后只调用一次模型，行为回到 D5。"""
    _seq(monkeypatch, "SELECT nme FROM t", "SELECT COUNT(*) FROM t")
    r = run_a0("q", "", small_db, flags=flags)
    assert len(r.llm_calls) == 1 and r.extra["stop_reason"] == "repair_off"
    assert r.pred_sql == "SELECT nme FROM t"


def test_empty_result_not_repaired_by_default(small_db, monkeypatch):
    """空结果常常就是正确答案（"没有符合条件的记录"），默认不能当错误。"""
    _seq(monkeypatch, "SELECT x FROM t WHERE x = 999", "SELECT COUNT(*) FROM t")
    r = run_a0("q", "", small_db)
    assert len(r.llm_calls) == 1 and r.extra["stop_reason"] == "ok"


def test_empty_result_repaired_when_enabled(small_db, monkeypatch):
    _seq(monkeypatch, "SELECT x FROM t WHERE x = 999", "SELECT COUNT(*) FROM t")
    r = run_a0("q", "", small_db, flags=Flags(repair_on_empty=True))
    assert len(r.llm_calls) == 2 and r.pred_sql == "SELECT COUNT(*) FROM t"
    assert r.extra["history"][0]["error"] == "查询结果为空"


def test_success_on_first_try_skips_repair(small_db, monkeypatch):
    _seq(monkeypatch, "SELECT COUNT(*) FROM t")
    r = run_a0("q", "", small_db)
    assert len(r.llm_calls) == 1 and r.extra["history"] == [] and r.extra["stop_reason"] == "ok"


# ─────────────────────────── D6：故障注入（只用于评测修正循环） ───────────────────────────
def test_corrupt_schema_is_deterministic_and_off_by_default():
    text = "CREATE TABLE t (student_id INTEGER, fullname TEXT, score INTEGER)"
    names = ["student_id", "fullname", "score"]
    assert wf._corrupt_schema(text, 0.0, "q", names) == text  # ratio=0 必须原样返回
    a = wf._corrupt_schema(text, 0.6, "q1", names)
    assert a == wf._corrupt_schema(text, 0.6, "q1", names)  # 同 seed 可复现
    assert a != text and a != wf._corrupt_schema(text, 0.6, "q2", names)  # 不同题注入不同故障


def test_corrupt_schema_leaves_quoted_names_alone():
    """含空格的列名带反引号，改了容易连引号一起错乱，所以跳过。"""
    text = "CREATE TABLE t (`Free Meal Count` REAL, enrollment REAL)"
    out = wf._corrupt_schema(text, 1.0, "q", ["Free Meal Count", "enrollment"])
    assert "`Free Meal Count`" in out and "enrollment" not in out


def test_schema_noise_only_affects_generate_not_repair(small_db, monkeypatch):
    """故障注入模拟"第一次拿到的元数据不对"：generate 看到坏的，repair 看到真的。"""
    model = _seq(monkeypatch, "SELECT nme FROM t", "SELECT COUNT(*) FROM t")
    r = run_a0("多少行？", "", small_db, flags=Flags(schema_noise=1.0))
    gen_schema, repair_schema = model.seen[0], model.seen[1]
    assert "name" not in gen_schema  # 第一次看到的列名被打乱了
    assert "name" in repair_schema   # 重写时拿到的是真实表结构
    assert r.extra["stop_reason"] == "ok"


def test_no_noise_by_default(small_db, monkeypatch):
    """正常跑（schema_noise=0）绝不能动表结构 —— 否则会污染 BIRD 评测。"""
    model = _seq(monkeypatch, "SELECT COUNT(*) FROM t")
    run_a0("q", "", small_db)
    assert "name" in model.seen[0] and "CREATE TABLE t" in model.seen[0]
