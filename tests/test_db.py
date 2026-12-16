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


@pytest.mark.parametrize("sql", [
    "DELETE FROM Member",
    "UPDATE Member SET city='x'",
    "INSERT INTO Member VALUES ('x','y')",
    "DROP TABLE Member",
])
def test_readonly_rejects_writes(tiny_db, sql):
    r = db.run_sql(tiny_db, sql)
    # D5 起先被授权器拒绝（not authorized），没有授权器时则是 mode=ro 的 readonly database
    assert not r.ok and ("not authorized" in r.error.lower() or "readonly" in r.error.lower())
    assert db.run_sql(tiny_db, "SELECT COUNT(*) FROM Member").rows == [(3,)]  # 数据没被删


@pytest.mark.parametrize("sql, why", [
    ("PRAGMA table_info(Member)", "PRAGMA 不在白名单"),
    ("SELECT * FROM pragma_table_info('Member')", "pragma 表值函数也走 PRAGMA 操作码"),
    ("ATTACH DATABASE ':memory:' AS q", "ATTACH 能挂载别的库"),
    ("SELECT load_extension('evil.so')", "加载扩展等于执行任意代码"),
])
def test_authorizer_denies_non_read_operations(tiny_db, sql, why):
    """第二道防线：即使护栏被绕过，SQLite 内核层面也会拒绝。"""
    r = db.run_sql(tiny_db, sql)
    assert not r.ok and "not authorized" in r.error.lower(), why


@pytest.mark.parametrize("sql", [
    "SELECT COUNT(*) FROM Member",
    "WITH a AS (SELECT city FROM Member) SELECT COUNT(*) FROM a",
    "SELECT city, COUNT(*) FROM Member GROUP BY city HAVING COUNT(*) > 0 ORDER BY 1 LIMIT 2",
    "SELECT MAX(LENGTH(city)) FROM Member",
    "SELECT name FROM sqlite_master",
    "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<3) SELECT COUNT(*) FROM n",
])
def test_authorizer_allows_normal_reads(tiny_db, sql):
    """授权器不能误伤正常查询：子查询、CTE、递归 CTE、聚合、函数、读 sqlite_master。"""
    assert db.run_sql(tiny_db, sql).ok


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
