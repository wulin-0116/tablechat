"""D10 第 9 步：上传评测本身的测试（不调用模型）。

1. 每道题的标准 SQL 都能在入库后的库上执行、通过护栏、结果非空 —— 题目本身没写错
2. 判分逻辑：标准 SQL 对自己判分一定是对的；明显错误的 SQL 判错
3. 用“照抄标准答案”的假 Agent 跑一遍完整流程，报告里应是满分 —— runner 没写错
"""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

from tablechat.guard import check

ROOT = Path(__file__).resolve().parents[1]
EVAL_DIR = ROOT / "evals" / "upload"


def _load_runner():
    spec = importlib.util.spec_from_file_location("upload_run", EVAL_DIR / "run.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


run = _load_runner()
QUESTIONS = run.load_questions()


@pytest.fixture(scope="module")
def dbs(tmp_path_factory):
    files = sorted({q["file"] for q in QUESTIONS})
    if not all((run.DATA / f).exists() for f in files):
        pytest.skip("评测数据未生成：先运行 uv run python evals/upload/make_data.py")
    return run.ingest_all(files, run.DATA, tmp_path_factory.mktemp("sessions"))


def test_questions_well_formed():
    ids = [q["question_id"] for q in QUESTIONS]
    assert len(ids) == len(set(ids)) >= 40
    for q in QUESTIONS:
        assert {"question_id", "file", "lang", "difficulty", "category", "question", "sql"} <= set(q)
        assert q["lang"] in ("zh", "en") and q["difficulty"] in ("简单", "中等", "困难")


@pytest.mark.parametrize("q", QUESTIONS, ids=lambda q: f"q{q['question_id']}")
def test_gold_sql_valid(q, dbs):
    assert check(q["sql"]).ok
    from tablechat import db
    r = db.run_sql(dbs[q["file"]], q["sql"], max_rows=10**6)
    assert r.ok, r.error
    assert r.rows and any(v is not None for v in r.rows[0]), "标准答案为空，题目可能写错"


def test_scoring(dbs):
    q = next(x for x in QUESTIONS if x["question_id"] == 2)
    p = dbs[q["file"]]
    assert run.score_one(p, q["sql"], q["sql"])["strict"]
    wrong = run.score_one(p, "SELECT COUNT(*) FROM \"门店\" WHERE \"城市\" = '北京'", q["sql"])
    assert not wrong["strict"]  # 取值没对上 → 0 家，判错
    err = run.score_one(p, "SELECT nope FROM x", q["sql"])
    assert not err["strict"] and err["pred_error"]
    assert not run.score_one(p, None, q["sql"])["strict"]


def test_runner_end_to_end_with_oracle(dbs, tmp_path, monkeypatch):
    """假 Agent 直接返回标准 SQL：完整跑一遍 main()，报告应为满分。"""
    from tablechat.agents import AgentResult

    n = len(QUESTIONS)
    gold = {q["question"]: q["sql"] for q in QUESTIONS}
    monkeypatch.setattr(run, "run_a0", lambda question, *a, **k: AgentResult(pred_sql=gold[question],
                                                                             extra={"attempts": 1}))
    monkeypatch.setattr(run, "RESULTS", tmp_path)
    monkeypatch.setattr(sys, "argv", ["run.py", "--tag", "oracle"])
    run.main()
    text = (tmp_path / "oracle.report.md").read_text(encoding="utf-8")
    assert f"严格 EX {n}/{n}" in text
    recs = [json.loads(x) for x in (tmp_path / "oracle.scored.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(recs) == n and all(r["strict"] for r in recs)

    # 再跑一次：全部已完成，不会重复调用
    calls = []
    monkeypatch.setattr(run, "run_a0", lambda *a, **k: calls.append(1))
    run.main()
    assert calls == []


def test_ids_writes_to_debug_tag(dbs, tmp_path, monkeypatch):
    """--ids 只用于调试：结果写到 <tag>_debug，不会污染正式结果文件。"""
    from tablechat.agents import AgentResult

    gold = {q["question"]: q["sql"] for q in QUESTIONS}
    monkeypatch.setattr(run, "run_a0", lambda question, *a, **k: AgentResult(pred_sql=gold[question],
                                                                             extra={"attempts": 1}))
    monkeypatch.setattr(run, "RESULTS", tmp_path)
    monkeypatch.setattr(sys, "argv", ["run.py", "--tag", "x", "--ids", "2,3"])
    run.main()
    assert (tmp_path / "x_debug.jsonl").exists() and not (tmp_path / "x.jsonl").exists()


def test_retry_errors_includes_missing_sql(tmp_path):
    p = tmp_path / "r.jsonl"
    p.write_text('{"question_id": 1, "pred_sql": "SELECT 1"}\n{"question_id": 2, "pred_sql": null}\n'
                 '{"question_id": 3, "pred_sql": "SELECT 1", "error": "503"}\n', encoding="utf-8")
    assert run.done_ids(p, retry_errors=False) == {1, 2, 3}
    assert run.done_ids(p, retry_errors=True) == {1}
