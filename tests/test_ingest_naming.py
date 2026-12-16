"""D10 第 3 步：naming.py 的测试。

除了检查清洗结果，还要证明两件事：
1. 清洗后的名字真的能在 SQLite 里建表、查询，并被 db.list_tables 列出；
2. 恶意名字经过 quote_ident 后只是一个普通名字，不会被当成 SQL 执行。
"""

import sqlite3

import pytest

from tablechat import db
from tablechat.ingest.naming import MAX_NAME_LEN, clean_column_names, clean_table_names, quote_ident
from tablechat.ingest.reader import read_file


# ─────────────────────────── quote_ident ───────────────────────────
@pytest.mark.parametrize("name, expected", [
    ("金额", '"金额"'),
    ("order", '"order"'),
    ("a b", '"a b"'),
    ('x"y', '"x""y"'),
    ('x"; DROP TABLE t; --', '"x""; DROP TABLE t; --"'),
])
def test_quote_ident(name, expected):
    assert quote_ident(name) == expected


@pytest.mark.parametrize("name", ["金额", "order", "a b", 'x"y', 'x"; DROP TABLE t; --', "Robert'); --"])
def test_quote_ident_roundtrip_in_sqlite(name):
    """任何名字经过 quote_ident 都只是一个标识符：建表、插入、查询都正常，表数量不变。"""
    con = sqlite3.connect(":memory:")
    con.execute(f"CREATE TABLE t ({quote_ident(name)} TEXT)")
    con.execute(f"INSERT INTO t ({quote_ident(name)}) VALUES (?)", ("v",))
    assert con.execute(f"SELECT {quote_ident(name)} FROM t").fetchall() == [("v",)]
    assert con.execute("SELECT name FROM pragma_table_info('t')").fetchall() == [(name,)]
    assert con.execute("SELECT COUNT(*) FROM sqlite_master").fetchone() == (1,)


# ─────────────────────────── 列名 ───────────────────────────
def test_messy_columns(messy_columns_csv):
    tables, _ = read_file(messy_columns_csv)
    assert clean_column_names(tables[0].header) == [
        "销售额",      # 中文保留
        "城市",        # 首尾空白去掉
        "下单_日期",   # 换行 → _
        "col_4",       # 空列名 → 按位置命名（第 4 列）
        "金额",
        "金额_2",      # 重名
        "Name",
        "name_2",      # 只差大小写也算重名（SQLite 不区分）
        "order",       # SQL 关键字不改名，靠引号
    ]


@pytest.mark.parametrize("raw, expected", [
    ("  销售额（元） ", "销售额（元）"),
    ("下单 日期", "下单_日期"),
    ("下单　　日期", "下单_日期"),      # 全角空格也折叠
    ("a\tb\r\nc", "a_b_c"),
    ('x"; DROP TABLE t; --', "x_DROP_TABLE_t_--"),
    ("[备注]", "备注"),
    ("`code`", "code"),
    ("a\x00b\x07c", "abc"),                    # 控制字符删除
    ("2024", "col_2024"),                     # 纯数字：防止模型写成常数
    ("1.5", "col_1.5"),
    ("-3", "col_-3"),
    ("1e5", "col_1e5"),
    ("2024年", "2024年"),                     # 不是数字，不改
    ("_id", "_id"),                           # 用户自己的下划线保留
    (None, "col_1"),
    ("   ", "col_1"),
    ('""', "col_1"),                          # 只有被删除的字符 → 空
])
def test_column_rules(raw, expected):
    assert clean_column_names([raw]) == [expected]


def test_column_dedupe_avoids_new_collisions():
    assert clean_column_names(["a", "a", "a_2"]) == ["a", "a_2", "a_2_2"]
    assert clean_column_names(["a_2", "a", "a"]) == ["a_2", "a", "a_3"]
    assert clean_column_names(["", "col_1"]) == ["col_1", "col_1_2"]


def test_column_length_capped_and_still_unique():
    long = "长" * 100
    out = clean_column_names([long, long])
    assert all(len(n) <= MAX_NAME_LEN for n in out)
    assert out[0] == "长" * MAX_NAME_LEN and out[1].endswith("_2") and out[0] != out[1]


def test_column_names_create_valid_table():
    """清洗结果放进一张表里不会出现 duplicate column name。"""
    raw = ["Name", "name", "NAME", "金额", "金额 ", " 金额", "", "", "order", "2024"]
    cols = clean_column_names(raw)
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE t (" + ", ".join(f"{quote_ident(c)} TEXT" for c in cols) + ")")
    assert len(con.execute("SELECT * FROM t").description) == len(raw)


# ─────────────────────────── 表名 ───────────────────────────
def test_windows_names(windows_names_xlsx):
    tables, _ = read_file(windows_names_xlsx)
    got = dict(zip([t.name for t in tables], clean_table_names([t.name for t in tables])))
    assert got == {"a<b>|c": "abc", "CON": "CON_t", "订单": "订单", "订单 ": "订单_2", 'q"x': "qx"}


@pytest.mark.parametrize("raw, expected", [
    ("销售明细", "销售明细"),
    ("2024 销售", "2024_销售"),
    ("a/b\\c:d*e?f", "abcdef"),
    ("data.v2", "data_v2"),                   # . → _
    ("报表.", "报表"),                         # 结尾的 . 去掉（Windows 文件名不允许）
    ("con", "con_t"),
    ("Com3", "Com3_t"),
    ("LPT9", "LPT9_t"),
    ("console", "console"),                   # 只是以 con 开头，不是保留名
    ("sqlite", "t_sqlite"),
    ("SQLite_master", "t_SQLite_master"),
    ("sqliteX", "t_sqliteX"),
    ("2024", "2024"),                         # 表名是纯数字没关系：FROM 2024 是语法错误，不会静默出错
    ('evil"name', "evilname"),
    ("", "table_1"),
    (None, "table_1"),
    ("...", "table_1"),
])
def test_table_rules(raw, expected):
    assert clean_table_names([raw]) == [expected]


def test_table_dedupe_casefold():
    assert clean_table_names(["订单", "Orders", "orders", "订单"]) == ["订单", "Orders", "orders_2", "订单_2"]


@pytest.mark.parametrize("raw", ["sqliteX", "sqlite_x", "SQLITE", "CON", "a.b", "订单 ", 'q"x', ""])
def test_table_names_creatable_listable_and_valid_filenames(tmp_path, raw):
    """清洗后的表名：能建表、能被 db.list_tables 看到、能当文件名写出说明 CSV。"""
    name = clean_table_names([raw])[0]
    p = tmp_path / "t.sqlite"
    con = sqlite3.connect(p)
    con.execute(f"CREATE TABLE {quote_ident(name)} (a TEXT)")
    con.commit()
    con.close()
    assert db.list_tables(p) == [name]

    desc = tmp_path / "database_description"
    desc.mkdir()
    f = desc / f"{name}.csv"
    f.write_text("original_column_name\n", encoding="utf-8")
    assert [x.name for x in desc.iterdir()] == [f"{name}.csv"]  # 文件名没有被系统改写
