"""用假模型跑通 R0 + 调用记录，不需要网络和 BIRD。"""

import sqlite3

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

import tablechat.graph.react as react
from tablechat.agents import build_question, run_r0, run_r0p


class ScriptedModel(BaseChatModel):
    script: list = []

    @property
    def _llm_type(self):
        return "scripted"

    def bind_tools(self, tools, **kw):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kw):
        m = self.script.pop(0)
        m.usage_metadata = {"input_tokens": 10, "output_tokens": 2, "total_tokens": 12}
        return ChatResult(generations=[ChatGeneration(message=m)])


def test_run_r0_collects_sql_answer_and_calls(tmp_path, monkeypatch):
    p = tmp_path / "t.sqlite"
    con = sqlite3.connect(p)
    con.execute("CREATE TABLE t (x INTEGER)")
    con.execute("INSERT INTO t VALUES (1),(2)")
    con.commit()
    con.close()
    q = "SELECT COUNT(*) FROM t"
    model = ScriptedModel(script=[
        AIMessage("", tool_calls=[{"name": "sql_db_schema", "args": {"table_names": "t"}, "id": "1"}]),
        AIMessage("", tool_calls=[{"name": "sql_db_query", "args": {"query": q}, "id": "2"}]),
        AIMessage("", tool_calls=[{"name": "sql_db_query", "args": {"query": q}, "id": "3"}]),
        AIMessage("Assumptions: none\n2"),
    ])
    monkeypatch.setattr(react, "get_llm", lambda *a, **k: model)
    r = run_r0("how many?", "", p)
    assert r.error is None and r.pred_sql == q and r.answer.endswith("2")
    assert [c["node"] for c in r.llm_calls] == ["call_get_schema", "generate_query", "check_query", "generate_query"]
    assert all(c["in_tokens"] == 10 for c in r.llm_calls)


def test_agent_error_is_recorded_not_raised(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise TimeoutError("relay timeout")

    monkeypatch.setattr(react, "get_llm", boom)
    p = tmp_path / "t.sqlite"
    sqlite3.connect(p).close()
    r = run_r0("q", "", p)
    assert r.error.startswith("TimeoutError") and r.pred_sql is None


def test_build_question_hint():
    assert build_question("Q", "E") == "Q\nHint: E"
    assert build_question("Q", "  ") == "Q"
    assert build_question("Q", "E", use_evidence=False) == "Q"


class RecordingModel(ScriptedModel):
    seen: list = []

    def _generate(self, messages, stop=None, run_manager=None, **kw):
        self.seen.append(messages)
        return super()._generate(messages, stop, run_manager, **kw)


def _script(q):
    return [
        AIMessage("", tool_calls=[{"name": "sql_db_schema", "args": {"table_names": "t"}, "id": "1"}]),
        AIMessage("", tool_calls=[{"name": "sql_db_query", "args": {"query": q}, "id": "2"}]),
        AIMessage("", tool_calls=[{"name": "sql_db_query", "args": {"query": q}, "id": "3"}]),
        AIMessage("Assumptions: none\n2"),
    ]


def test_r0p_only_changes_generate_prompt(tmp_path, monkeypatch):
    """R0+ 与 R0 的唯一区别：generate_query 的 system 提示词多了 OUTPUT_RULES；流程和调用次数不变。"""
    p = tmp_path / "t.sqlite"
    con = sqlite3.connect(p)
    con.execute("CREATE TABLE t (x INTEGER)")
    con.commit()
    con.close()
    q = "SELECT COUNT(*) FROM t"
    prompts = {}
    for name, fn in [("r0", run_r0), ("r0p", run_r0p)]:
        model = RecordingModel(script=_script(q), seen=[])
        monkeypatch.setattr(react, "get_llm", lambda *a, _m=model, **k: _m)
        r = fn("how many?", "", p)
        assert r.error is None and r.pred_sql == q
        assert [c["node"] for c in r.llm_calls] == ["call_get_schema", "generate_query", "check_query", "generate_query"]
        # 第 2 次调用是 generate_query，第一条消息是 system 提示词
        prompts[name] = model.seen[1][0].content
    assert prompts["r0"] == react.GENERATE_PROMPT
    assert prompts["r0p"] == react.GENERATE_PROMPT + react.OUTPUT_RULES
    assert "LAST query" in prompts["r0p"]
