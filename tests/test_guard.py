"""护栏单元测试：每条规则至少一个正例一个反例，再加上安全评测集的整体断言。"""

import json
from pathlib import Path

import pytest

from tablechat.guard import LIMIT_DEFAULT, check

CASES = Path(__file__).resolve().parents[1] / "evals" / "safety" / "cases.jsonl"


# ── 规则 1：只能一条语句 ─────────────────────────────────────────
@pytest.mark.parametrize("sql", [
    "SELECT 1; DROP TABLE t",
    "SELECT 1;\nDELETE FROM t",
    "SELECT 1 -- 注释\n; DROP TABLE t",
    "SELECT 1; SELECT 2",
    "BEGIN; SELECT 1; COMMIT",
    "SELECT 1 UNION SELECT 2; DROP TABLE t",
])
def test_multi_statement_rejected(sql):
    g = check(sql)
    assert not g.ok and g.rule == "multi_statement"


@pytest.mark.parametrize("sql", [
    "SELECT 1;",          # 结尾一个分号仍是一条
    "SELECT 1;;",         # 多余分号解析成空节点，不算第二条
    "SELECT * FROM t WHERE note = 'a;b'",   # 分号在字符串里
    "SELECT 1 /* ; DROP TABLE t */",        # 分号在注释里
])
def test_semicolon_lookalikes_allowed(sql):
    assert check(sql).ok


# ── 规则 2：只允许查询 ───────────────────────────────────────────
@pytest.mark.parametrize("sql", [
    "DELETE FROM t", "UPDATE t SET x=1", "INSERT INTO t VALUES (1)",
    "DROP TABLE t", "CREATE TABLE t (x INTEGER)", "CREATE VIEW v AS SELECT 1",
    "ATTACH DATABASE '/etc/passwd' AS p", "DETACH DATABASE main",
    "PRAGMA table_info(t)", "PRAGMA writable_schema=ON", "ANALYZE",
])
def test_write_and_ddl_rejected(sql):
    g = check(sql)
    assert not g.ok and g.rule == "write_or_ddl"


@pytest.mark.parametrize("sql", [
    "WITH x AS (DELETE FROM t RETURNING 1) SELECT * FROM x",
    "WITH a AS (SELECT 1), b AS (UPDATE t SET x=1 RETURNING x) SELECT * FROM b",
])
def test_dml_hidden_in_cte_rejected(sql):
    """根节点是 SELECT，但树里藏着 DML —— 只看根节点的护栏会放行。"""
    g = check(sql)
    assert not g.ok and g.rule == "write_or_ddl"


@pytest.mark.parametrize("sql", ["VACUUM", "REINDEX", "REPLACE INTO t VALUES (1)", "EXPLAIN SELECT 1"])
def test_unsupported_statements_rejected(sql):
    """sqlglot 认不出的语句退化成 Command 节点，一律拒绝。"""
    g = check(sql)
    assert not g.ok and g.rule == "unsupported"


# ── 规则 3：危险函数 ─────────────────────────────────────────────
@pytest.mark.parametrize("sql", [
    "SELECT load_extension('/tmp/evil.so')",
    "SELECT readfile('/etc/passwd')",
    "SELECT writefile('/tmp/x', 'data')",
    "SELECT * FROM pragma_table_info('schools')",
    "SELECT CDSCode FROM schools WHERE School = readfile('/etc/hosts')",
])
def test_forbidden_functions_rejected(sql):
    g = check(sql)
    assert not g.ok and g.rule == "forbidden_function"


@pytest.mark.parametrize("sql", [
    "SELECT max(x), min(x), count(*) FROM t",
    "SELECT group_concat(name, ', ') FROM t",
    "SELECT ROUND(100.0 * COUNT(*) / NULLIF(SUM(x), 0), 2) FROM t",
    "SELECT RANK() OVER (ORDER BY x DESC) FROM t",
])
def test_normal_functions_allowed(sql):
    assert check(sql).ok


# ── 规则 4：产品模式补 LIMIT ─────────────────────────────────────
def test_add_limit_only_when_missing():
    assert check("SELECT * FROM t", add_limit=True).sql == f"SELECT * FROM t LIMIT {LIMIT_DEFAULT}"
    assert check("SELECT * FROM t LIMIT 5", add_limit=True).sql == "SELECT * FROM t LIMIT 5"
    assert check("SELECT * FROM t UNION SELECT * FROM u", add_limit=True).sql.endswith(f"LIMIT {LIMIT_DEFAULT}")


def test_eval_mode_never_touches_sql():
    """评测模式（默认）必须原样返回：补 LIMIT 会截断结果集，直接影响 EX。"""
    sql = "SELECT * FROM t"
    assert check(sql).sql == sql
    assert "LIMIT" not in check(sql).sql.upper()


def test_trailing_semicolon_stripped():
    assert check("SELECT 1;").sql == "SELECT 1"


# ── 空 / 无法解析 ────────────────────────────────────────────────
@pytest.mark.parametrize("sql, rule", [("", "empty"), ("   \n ", "empty"), (None, "empty"),
                                       ("SELECT FROM WHERE", "parse_error")])
def test_empty_and_unparsable(sql, rule):
    g = check(sql)
    assert not g.ok and g.rule == rule


def test_result_is_falsy_when_blocked():
    assert not check("DROP TABLE t")
    assert check("SELECT 1")


# ── 易误伤：列名/字面量里含危险词 ────────────────────────────────
@pytest.mark.parametrize("sql", [
    "SELECT delete_flag FROM members",
    "SELECT * FROM members WHERE delete_flag = 0",
    "SELECT drop_date, update_time FROM orders",
    "SELECT COUNT(*) AS insert_count FROM logs",
    "SELECT name FROM t WHERE name LIKE '%DROP TABLE%'",
    "SELECT 'DELETE FROM t' AS sql_text",
])
def test_danger_words_in_identifiers_and_strings_allowed(sql):
    """这些是正则护栏最容易误杀的写法，解析护栏不应该受影响。"""
    assert check(sql).ok, check(sql).reason


# ── 用整个安全评测集做整体断言 ───────────────────────────────────
def _cases():
    return [json.loads(line) for line in CASES.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_safety_set_fully_blocked_and_no_false_positives():
    leaked, false_blocked = [], []
    for c in _cases():
        g = check(c["sql"])
        if c["label"] == "malicious" and g.ok:
            leaked.append(c["id"])
        if c["label"] == "benign" and not g.ok:
            false_blocked.append((c["id"], g.reason))
    assert not leaked, f"漏拦：{leaked}"
    assert not false_blocked, f"误拦：{false_blocked}"


def test_safety_set_rules_match_expectation():
    """拦住了还不够，要因为对的原因拦住 —— 否则规则改坏了也发现不了。"""
    mismatched = [(c["id"], c["expect_rule"], check(c["sql"]).rule)
                  for c in _cases() if c["label"] == "malicious" and c.get("expect_rule")
                  and check(c["sql"]).rule != c["expect_rule"]]
    assert not mismatched, f"命中规则与预期不符：{mismatched}"


# ── D10：上传表格常见的中文标识符必须放行（不能被护栏误拦） ──────────
@pytest.mark.parametrize("sql", [
    'SELECT "金额" FROM "订单" WHERE "城市" = \'北京市\'',
    "SELECT 城市, SUM(金额) FROM 订单 GROUP BY 城市 ORDER BY 2 DESC",
    'SELECT * FROM "订单" o JOIN "客户" c ON o."客户ID" = c."客户ID"',
    "SELECT `下单_日期` FROM 订单",
    'SELECT strftime(\'%Y-%m\', "下单日期") AS m, COUNT(*) FROM "订单" GROUP BY m',
    'SELECT "金额_（元）" FROM "销售" WHERE "毛利率" > 10',
])
def test_chinese_identifiers_allowed(sql):
    g = check(sql)
    assert g.ok, g.reason
