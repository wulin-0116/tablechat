"""db.py 的单元测试。用临时小库，不依赖 BIRD 数据，也不调用模型。"""

import sqlite3

import pytest

from tablechat import db


@pytest.fixture
def tiny_db(tmp_path):
    p = tmp_path / "tiny.sqlite"
    con = sqlite3.connect(p)
    con.executescript("""
        CREATE TABLE "Member" (id INTEGER PRIMARY KEY, name TEXT, city TEXT);
        INSERT INTO "Member" VALUES (1,'Ann','Paris'),(2,'Bob','Oslo'),(3,'Cid','Paris');
    """)
    con.commit()
    con.close()
    d = tmp_path / "database_description"
    d.mkdir()
    # 故意用大写文件名 + cp1252 编码（é），模拟 BIRD 里遇到的两个坑
    (d / "MEMBER.csv").write_bytes(
        "original_column_name,column_name,column_description,data_format,value_description\n"
        "city,,city where the member lives (é),text,\n".encode("cp1252")
    )
    return p


def test_readonly_rejects_writes(tiny_db):
    r = db.run_sql(tiny_db, "DELETE FROM Member")
    assert not r.ok and "readonly" in r.error.lower()
    assert db.run_sql(tiny_db, "SELECT COUNT(*) FROM Member").rows == [(3,)]  # 数据没被删


def test_connect_missing_file_does_not_create(tmp_path):
    missing = tmp_path / "nope.sqlite"
    with pytest.raises(FileNotFoundError):
        db.connect_ro(missing)
    assert not missing.exists()


def test_error_returned_not_raised(tiny_db):
    r = db.run_sql(tiny_db, "SELECT nme FROM Member")
    assert not r.ok and "no such column" in r.error
    assert db.format_result(r).startswith("Error:")


def test_max_rows_truncates(tiny_db):
    r = db.run_sql(tiny_db, "SELECT name FROM Member ORDER BY id", max_rows=2)
    assert r.rows == [("Ann",), ("Bob",)] and r.truncated
    assert "只显示前 2 行" in db.format_result(r)


def test_timeout_interrupts(tiny_db):
    # 递归 CTE 造一个跑不完的查询
    slow = "WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM c) SELECT MAX(x) FROM c"
    r = db.run_sql(tiny_db, slow, timeout=0.5)
    assert not r.ok and "超时" in r.error and r.seconds < 5


def test_describe_schema_has_ddl_samples_and_descriptions(tiny_db):
    text = db.describe_schema(tiny_db, ["member"])  # 小写表名也能找到
    assert 'CREATE TABLE "Member"' in text
    assert "Ann" in text  # 样例行
    assert "city where the member lives (é)" in text  # 大写文件名 + cp1252 都读到了


def test_describe_schema_unknown_table_is_empty(tiny_db):
    assert db.describe_schema(tiny_db, ["nope"]) == ""
