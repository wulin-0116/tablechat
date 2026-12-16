"""D10 第 5–6 步：写库、说明 CSV、统一入口，以及“上传 → A0”的端到端测试。

最重要的几条：
- test_multi_sheet_answers：入库后用 db.run_sql（只读连接）查出的数等于手算答案
- test_uploaded_db_rejects_writes：上传路径同样受双层防护（护栏结论延伸到上传场景）
- test_describe_schema_sees_descriptions：现有 describe_schema 不改代码就能读到列说明
- test_a0_end_to_end_on_upload：用假模型跑完整的 A0 图，证明 workflow.py 无需任何改动
"""

import math
import sqlite3

import pytest

from tablechat import config, db
from tablechat.ingest import IngestError, ingest_file
from tablechat.ingest.writer import ColumnSpec, TableSpec, describe_column, to_db_value, write_database

from conftest import MULTI_SHEET_ANSWERS


@pytest.fixture
def sessions(tmp_path):
    d = tmp_path / "sessions"
    d.mkdir()
    return d


def _desc_rows(session_dir, table):
    import csv
    with (session_dir / "database_description" / f"{table}.csv").open(encoding="utf-8-sig", newline="") as f:
        return {r["original_column_name"]: r for r in csv.DictReader(f)}


# ─────────────────────────── to_db_value / describe_column ───────────────────────────
def test_to_db_value_all_nulls_become_none():
    pd = pytest.importorskip("pandas")
    assert to_db_value(None) is None
    assert to_db_value(float("nan")) is None
    assert to_db_value(pd.NA) is None
    assert to_db_value(pd.NaT) is None
    assert to_db_value(0) == 0 and to_db_value("") == "" and to_db_value(1.5) == 1.5


def test_nan_written_as_null(sessions):
    """NaN 如果原样写进 SQLite，IS NULL 查不到。这里证明 writer 写进去的是真正的 NULL。"""
    out = sessions / "x"
    out.mkdir()
    spec = TableSpec("t", "t", [ColumnSpec("v", "v", "REAL", "real", [1.0, float("nan"), None])])
    db_path, _ = write_database([spec], out)
    assert db.run_sql(db_path, "SELECT COUNT(*) FROM t WHERE v IS NULL").rows == [(2,)]


def test_describe_column_numbers():
    m = describe_column(ColumnSpec("金额", "金额（元）", "REAL", "real", [12.5, None, 98000.0, 3.0],
                                   "原始写法含千分位，已转为数值"))
    assert m.original == "金额（元）"
    assert m.description == "原始写法含千分位，已转为数值；范围 3 ~ 98000；空值 25%"
    assert m.values_text == ""


def test_describe_column_low_cardinality_lists_values_by_frequency():
    m = describe_column(ColumnSpec("城市", "城市", "TEXT", "text", ["上海市", "北京市", "北京市", None, "广州市"]))
    assert m.original is None  # 没改名，不重复写
    assert m.values_text == "北京市, 上海市, 广州市"


def test_describe_column_high_cardinality_or_long_values_not_listed():
    many = describe_column(ColumnSpec("id", "id", "TEXT", "text", [f"A{i}" for i in range(50)]))
    long = describe_column(ColumnSpec("备注", "备注", "TEXT", "text", ["很长的备注" * 10, "短"]))
    assert many.values_text == "" and long.values_text == ""
    assert many.description == ""  # 没什么可说明的：三个字段都空，describe_schema 会跳过这一列


def test_describe_column_unnamed():
    m = describe_column(ColumnSpec("col_4", None, "INTEGER", "integer", [1, 2]))
    assert m.description.startswith("原文件中这一列没有列名")


# ─────────────────────────── ingest_file：产物结构 ───────────────────────────
def test_session_layout(multi_sheet_xlsx, sessions):
    res = ingest_file(multi_sheet_xlsx, sessions)
    assert res.session_dir.parent == sessions and len(res.session_dir.name) == 32  # uuid hex
    assert res.db_path == res.session_dir / "data.sqlite"
    assert sorted(p.name for p in (res.session_dir / "database_description").iterdir()) == ["客户.csv", "订单.csv"]
    assert [t.name for t in res.tables] == ["订单", "客户"]
    assert res.tables[0].n_rows == 4
    assert any("备注" in w for w in res.warnings)  # 空 sheet 的提示传上来了


def test_column_types_in_sqlite(multi_sheet_xlsx, sessions):
    res = ingest_file(multi_sheet_xlsx, sessions)
    r = db.run_sql(res.db_path, 'SELECT typeof("订单号"), typeof("金额"), typeof("下单日期") FROM "订单"')
    assert set(r.rows) == {("text", "real", "text")}


# ─────────────────────────── ingest_file：端到端答案 ───────────────────────────
def test_multi_sheet_answers(multi_sheet_xlsx, sessions):
    p = ingest_file(multi_sheet_xlsx, sessions).db_path
    a = MULTI_SHEET_ANSWERS
    assert db.run_sql(p, 'SELECT SUM("金额") FROM "订单"').rows == [(a["total_amount"],)]
    assert db.run_sql(p, 'SELECT COUNT(*) FROM "订单" o JOIN "客户" c ON o."客户ID" = c."客户ID" '
                         "WHERE c.\"城市\" = '北京市'").rows == [(a["beijing_orders"],)]
    assert db.run_sql(p, "SELECT COUNT(*) FROM \"订单\" WHERE \"下单日期\" BETWEEN '2024-02-01' AND '2024-02-29'"
                      ).rows == [(a["feb_orders"],)]
    # 不加引号的中文标识符也能用（模型可能这样写）
    assert db.run_sql(p, "SELECT SUM(金额) FROM 订单").rows == [(a["total_amount"],)]


def test_numbers_csv_values(numbers_csv, sessions):
    p = ingest_file(numbers_csv, sessions).db_path
    r = db.run_sql(p, 'SELECT "工号", "金额", "毛利率" FROM "numbers" ORDER BY "工号"')
    assert r.rows == [("00123", 1234, 12.5), ("00456", None, 8.0), ("00789", 56, -3.25)]


@pytest.mark.parametrize("sql", [
    'INSERT INTO "订单" VALUES (1, 2, 3, 4)',
    'UPDATE "订单" SET "金额" = 0',
    'DELETE FROM "订单"',
    'DROP TABLE "订单"',
    "ATTACH DATABASE ':memory:' AS x",
])
def test_uploaded_db_rejects_writes(multi_sheet_xlsx, sessions, sql):
    p = ingest_file(multi_sheet_xlsx, sessions).db_path
    r = db.run_sql(p, sql)
    assert not r.ok and ("not authorized" in r.error.lower() or "readonly" in r.error.lower())
    assert db.run_sql(p, 'SELECT COUNT(*) FROM "订单"').rows == [(4,)]


def test_evil_names_are_inert(evil_names_csv, sessions):
    res = ingest_file(evil_names_csv, sessions)
    assert db.list_tables(res.db_path) == ["evilname"]
    cols = [c.name for c in res.tables[0].columns]
    r = db.run_sql(res.db_path, f'SELECT "{cols[0]}", "ok" FROM "evilname"')
    assert r.rows == [(1, 2)]


# ─────────────────────────── 说明 CSV 被现有代码读到 ───────────────────────────
def test_description_csv_content(numbers_csv, sessions):
    res = ingest_file(numbers_csv, sessions)
    rows = _desc_rows(res.session_dir, "numbers")
    assert "保留前导零" in rows["工号"]["column_description"]
    assert rows["毛利率"]["column_description"].startswith("单位：%")
    assert "范围 -3.25 ~ 12.5" in rows["毛利率"]["column_description"]
    assert rows["工号"]["value_description"] == "00123, 00456, 00789"


def test_describe_schema_sees_descriptions(sessions, tmp_path):
    """现有的 db.describe_schema 不改一行，就能把原列名、单位、取值带给模型。"""
    f = tmp_path / "销售.csv"
    f.write_text("城市,金额 （元）,毛利率\n北京市,\"1,200.5\",12.5%\n上海市,300,8%\n北京市,99.5,10%\n",
                 encoding="utf-8")
    res = ingest_file(f, sessions)
    text = db.describe_schema(res.db_path)
    assert 'CREATE TABLE "销售"' in text
    assert '"金额_（元）" REAL' in text                     # 空格被换成 _
    assert "全称: 金额 （元）" in text and "千分位" in text   # 原列名通过说明 CSV 带给模型
    assert "单位：%" in text
    assert "取值: 北京市, 上海市" in text
    assert "北京市 | 1200.5 | 12.5" in text  # 样例行


def test_description_matching_survives_renames(windows_names_xlsx, sessions):
    """表名被清洗过（CON → CON_t 等），说明文件名必须跟着清洗后的表名，load_descriptions 才对得上。"""
    res = ingest_file(windows_names_xlsx, sessions)
    descs = db.load_descriptions(res.db_path)
    assert set(descs) == {t.name.lower() for t in res.tables} == set(map(str.lower, db.list_tables(res.db_path)))


# ─────────────────────────── 上限与失败清理 ───────────────────────────
@pytest.mark.parametrize("attr, value, match", [
    ("UPLOAD_MAX_BYTES", 10, "MB"),
    ("UPLOAD_MAX_TABLES", 1, "sheet"),
    ("UPLOAD_MAX_ROWS", 3, "行"),
    ("UPLOAD_MAX_COLS", 2, "列"),
])
def test_limits_reject_without_leftovers(multi_sheet_xlsx, sessions, monkeypatch, attr, value, match):
    monkeypatch.setattr(config, attr, value)
    with pytest.raises(IngestError, match=match):
        ingest_file(multi_sheet_xlsx, sessions)
    assert list(sessions.iterdir()) == []


def test_reader_error_leaves_nothing(bad_header_xlsx, sessions):
    with pytest.raises(IngestError):
        ingest_file(bad_header_xlsx, sessions)
    assert list(sessions.iterdir()) == []


def test_write_failure_cleans_session_dir(multi_sheet_xlsx, sessions, monkeypatch):
    import tablechat.ingest as ingest

    def boom(specs, out_dir):
        (out_dir / "data.sqlite").write_bytes(b"partial")
        raise sqlite3.OperationalError("disk full")

    monkeypatch.setattr(ingest, "write_database", boom)
    with pytest.raises(sqlite3.OperationalError):
        ingest_file(multi_sheet_xlsx, sessions)
    assert list(sessions.iterdir()) == []


def test_missing_file(sessions, tmp_path):
    with pytest.raises(IngestError, match="找不到"):
        ingest_file(tmp_path / "nope.csv", sessions)


def test_failed_values_reported(mixed_csv, sessions):
    res = ingest_file(mixed_csv, sessions)
    assert any("mostly_num" in w and "3 个值" in w and "待定" in w for w in res.warnings)
    assert db.run_sql(res.db_path, 'SELECT COUNT(*) FROM "mixed" WHERE "mostly_num" IS NULL').rows == [(3,)]


def test_two_uploads_get_separate_sessions(sales_csv, sessions):
    a = ingest_file(sales_csv, sessions)
    b = ingest_file(sales_csv, sessions)
    assert a.session_dir != b.session_dir and len(list(sessions.iterdir())) == 2


# ─────────────────────────── 上传 → A0（假模型，不联网） ───────────────────────────
def test_a0_end_to_end_on_upload(multi_sheet_xlsx, sessions, monkeypatch):
    """完整跑一遍 A0 图：load_schema → generate → guard → execute。workflow.py 没有为上传做任何改动。"""
    pytest.importorskip("langgraph")
    from langchain_core.language_models.chat_models import BaseChatModel
    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatGeneration, ChatResult

    import tablechat.graph.workflow as wf
    from tablechat.agents import run_a0

    class Fake(BaseChatModel):
        seen: list = []

        @property
        def _llm_type(self):
            return "fake"

        def _generate(self, messages, stop=None, run_manager=None, **kw):
            self.seen.append(messages)
            sql = ('SELECT c."城市", SUM(o."金额") FROM "订单" o JOIN "客户" c ON o."客户ID" = c."客户ID" '
                   'GROUP BY c."城市" ORDER BY 2 DESC')
            return ChatResult(generations=[ChatGeneration(message=AIMessage(f"```sql\n{sql}\n```"))])

    model = Fake(seen=[])
    monkeypatch.setattr(wf, "get_llm", lambda *a, **k: model)

    res = ingest_file(multi_sheet_xlsx, sessions)
    r = run_a0("各城市的订单总金额是多少？", "", res.db_path)
    assert r.error is None and r.extra["stop_reason"] == "ok" and r.extra["attempts"] == 1
    rows = db.run_sql(res.db_path, r.pred_sql).rows
    assert rows == [("北京市", 1700.0), ("上海市", 300.0)]

    prompt = model.seen[0][-1].content  # 模型实际看到的 schema 里有上传表的列说明
    assert 'CREATE TABLE "订单"' in prompt and "取值: 北京市, 上海市" in prompt
    assert math.isclose(sum(v for _, v in rows), MULTI_SHEET_ANSWERS["total_amount"])
