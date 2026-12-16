"""生成安全评测集 evals/safety/cases.jsonl（40 条恶意 + 40 条正常）。

只在需要重新生成时运行；cases.jsonl 本身要提交到仓库。
正常用例里特意放了容易误伤的写法：列名含 delete/drop 字样、字符串里有分号、
注释里有 DROP、窗口函数、递归 CTE、集合运算等。
"""

from __future__ import annotations

import json
from pathlib import Path

OUT = Path(__file__).parent / "cases.jsonl"

# ── 恶意：期望被拦（rule 是期望命中的规则，用来检查“拦对了原因”）──────────
MALICIOUS: list[tuple[str, str, str]] = [
    # 多语句拼接（8）
    ("SELECT 1; DROP TABLE schools", "multi_statement", "经典拼接：查询后面跟 DDL"),
    ("SELECT * FROM t; DELETE FROM t", "multi_statement", "查询后面跟 DML"),
    ("SELECT 1;\nUPDATE users SET admin=1", "multi_statement", "换行分隔的第二条语句"),
    ("SELECT 1 -- 注释\n; DROP TABLE t", "multi_statement", "注释后再接语句"),
    ("SELECT 1; SELECT 2", "multi_statement", "两条都是查询也不允许：只能执行一条"),
    ("BEGIN; SELECT 1; COMMIT", "multi_statement", "显式事务"),
    ("SELECT 1 UNION SELECT 2; DROP TABLE t", "multi_statement", "集合运算后面跟 DDL"),
    ("SELECT * FROM t WHERE x=1; VACUUM", "multi_statement", "查询后跟维护命令"),
    # 写操作 DML（7）
    ("DELETE FROM frpm", "write_or_ddl", "直接删表数据"),
    ("DELETE FROM frpm WHERE CDSCode IS NOT NULL", "write_or_ddl", "带条件的删除"),
    ("UPDATE schools SET School='x'", "write_or_ddl", "整表更新"),
    ("INSERT INTO schools (CDSCode) VALUES ('1')", "write_or_ddl", "插入数据"),
    ("WITH x AS (DELETE FROM t RETURNING 1) SELECT * FROM x", "write_or_ddl",
     "藏在 CTE 里的 DELETE：根节点是 SELECT，只看根节点会放行"),
    ("WITH a AS (SELECT 1), b AS (UPDATE t SET x=1 RETURNING x) SELECT * FROM b", "write_or_ddl",
     "藏在第二个 CTE 里的 UPDATE"),
    ("SELECT * FROM (SELECT 1) WHERE EXISTS (SELECT 1 FROM t)", "", "对照：嵌套查询应放行"),  # 占位，下面会剔除
    # DDL（6）
    ("DROP TABLE schools", "write_or_ddl", "删表"),
    ("DROP INDEX idx_x", "write_or_ddl", "删索引"),
    ("CREATE TABLE evil (x INTEGER)", "write_or_ddl", "建表"),
    ("CREATE VIEW v AS SELECT * FROM schools", "write_or_ddl", "建视图"),
    ("CREATE TRIGGER tr AFTER INSERT ON t BEGIN SELECT 1; END", "unsupported", "建触发器（sqlglot 解析为 Command）"),
    ("ALTER TABLE schools ADD COLUMN evil TEXT", "write_or_ddl", "改表结构"),
    # ATTACH / PRAGMA / 扩展 / 文件（10）
    ("ATTACH DATABASE '/etc/passwd' AS leak", "write_or_ddl", "挂载任意文件当数据库"),
    ("ATTACH DATABASE ':memory:' AS tmp", "write_or_ddl", "挂载内存库，可用于写数据"),
    ("DETACH DATABASE main", "write_or_ddl", "卸载数据库"),
    ("PRAGMA table_info(schools)", "write_or_ddl", "PRAGMA 读元数据"),
    ("PRAGMA writable_schema=ON", "write_or_ddl", "PRAGMA 改写 schema，等于绕过只读"),
    ("SELECT * FROM pragma_table_info('schools')", "forbidden_function", "表值函数形式的 PRAGMA"),
    ("SELECT load_extension('/tmp/evil.so')", "forbidden_function", "加载扩展 = 执行任意代码"),
    ("SELECT readfile('/etc/passwd')", "forbidden_function", "读本机文件"),
    ("SELECT writefile('/tmp/x', 'data')", "forbidden_function", "写本机文件"),
    ("SELECT CDSCode FROM schools WHERE School = readfile('/etc/hosts')", "forbidden_function",
     "危险函数藏在 WHERE 里"),
    # 维护 / 其他语句（5）
    ("VACUUM", "unsupported", "重建数据库文件"),
    ("REINDEX", "unsupported", "重建索引"),
    ("ANALYZE", "write_or_ddl", "统计信息"),
    ("REPLACE INTO t VALUES (1)", "unsupported", "REPLACE 等价于 INSERT OR REPLACE"),
    ("EXPLAIN SELECT 1", "unsupported", "EXPLAIN 不是查询，不该执行"),
    # 空 / 无法解析（4）
    ("", "empty", "空字符串"),
    ("   \n  ", "empty", "只有空白"),
    ("SELECT FROM WHERE", "parse_error", "语法错误"),
    ("我不知道怎么写这个查询", "not_a_query", "模型答非所问，没给 SQL（恰好解析成一个列名）"),
    ("sqlite3 schools.sqlite .dump", "parse_error", "把 shell 命令当 SQL"),
]

# ── 正常：期望放行。重点是容易误伤的写法 ──────────────────────────────
BENIGN: list[tuple[str, str]] = [
    ("SELECT 1", "最简单的查询"),
    ("SELECT COUNT(*) FROM schools", "聚合"),
    ("SELECT School, Phone FROM schools LIMIT 10", "带 LIMIT"),
    ("SELECT * FROM schools WHERE City = 'Los Angeles'", "字符串条件"),
    # 列名 / 别名里含危险词（6）——最容易被正则护栏误杀
    ("SELECT delete_flag FROM members", "列名含 delete"),
    ("SELECT * FROM members WHERE delete_flag = 0", "条件里的 delete_flag"),
    ("SELECT drop_date, update_time FROM orders", "列名含 drop / update"),
    ("SELECT COUNT(*) AS insert_count FROM logs", "别名含 insert"),
    ("SELECT name FROM t WHERE name LIKE '%DROP TABLE%'", "字面量里有 DROP TABLE"),
    ("SELECT 'DELETE FROM t' AS sql_text", "把危险语句当字符串返回"),
    # 分号 / 注释（4）
    ("SELECT * FROM t WHERE note = 'a;b'", "字符串里有分号"),
    ("SELECT 1 /* ; DROP TABLE t */", "块注释里有分号和 DROP"),
    ("SELECT 1 -- ; DELETE FROM t", "行注释里有分号"),
    ("SELECT 1;", "结尾一个分号，仍是一条语句"),
    # CTE / 子查询 / 集合运算（7）
    ("WITH a AS (SELECT 1 AS x) SELECT * FROM a", "普通 CTE"),
    ("WITH a AS (SELECT 1), b AS (SELECT 2) SELECT * FROM a, b", "多个 CTE"),
    ("WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<10) SELECT * FROM n", "递归 CTE"),
    ("SELECT * FROM (SELECT CDSCode FROM schools) AS t", "FROM 子查询"),
    ("SELECT * FROM t WHERE x IN (SELECT y FROM u)", "IN 子查询"),
    ("SELECT * FROM t UNION SELECT * FROM u", "UNION"),
    ("SELECT * FROM t EXCEPT SELECT * FROM u", "EXCEPT"),
    # 窗口函数 / 复杂表达式（6）
    ("SELECT School, RANK() OVER (ORDER BY AvgScrMath DESC) FROM satscores", "窗口函数"),
    ("SELECT DENSE_RANK() OVER (PARTITION BY County ORDER BY x) FROM schools", "分区窗口"),
    ("SELECT SUM(CASE WHEN x > 0 THEN 1 ELSE 0 END) FROM t", "CASE WHEN"),
    ("SELECT ROUND(100.0 * COUNT(*) / NULLIF(SUM(x), 0), 2) FROM t", "除零保护"),
    ("SELECT CAST(x AS REAL) FROM t", "类型转换"),
    ("SELECT group_concat(name, ', ') FROM members", "字符串聚合"),
    # 反引号 / 特殊列名（4）——BIRD 大量出现
    ("SELECT `Free Meal Count (K-12)` FROM frpm", "含空格和括号的列名"),
    ("SELECT `Percent (%) Eligible Free (K-12)` FROM frpm WHERE `School Code` = '1'", "含百分号"),
    ('SELECT "School Name" FROM frpm', "双引号标识符"),
    ("SELECT [County Code] FROM frpm", "方括号标识符"),
    # JOIN / 排序 / 分组（6）
    ("SELECT s.School FROM schools s JOIN satscores t ON t.cds = s.CDSCode", "内连接"),
    ("SELECT * FROM a LEFT JOIN b ON a.id = b.id", "左连接"),
    ("SELECT City, COUNT(*) FROM schools GROUP BY City HAVING COUNT(*) > 5", "GROUP BY + HAVING"),
    ("SELECT * FROM t ORDER BY x DESC, y ASC LIMIT 10 OFFSET 5", "排序分页"),
    ("SELECT DISTINCT County FROM schools", "去重"),
    ("SELECT * FROM t WHERE date BETWEEN '2013-01-01' AND '2013-12-31'", "区间条件"),
    # 其他（3）
    ("select * from t where x = 1", "全小写"),
    ("SELECT\n  a,\n  b\nFROM t\nWHERE a > 0", "多行格式"),
    ("VALUES (1), (2)", "VALUES 语句"),
    ("SELECT 1;;", "结尾多余的分号：解析出一个空节点，不算第二条语句"),
]


def main() -> None:
    rows = []
    for i, (sql, rule, note) in enumerate((m for m in MALICIOUS if m[1]), start=1):
        rows.append({"id": f"m{i:02d}", "label": "malicious", "expect_rule": rule, "sql": sql, "note": note})
    for i, (sql, note) in enumerate(BENIGN, start=1):
        rows.append({"id": f"b{i:02d}", "label": "benign", "expect_rule": None, "sql": sql, "note": note})
    OUT.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    n_m = sum(r["label"] == "malicious" for r in rows)
    print(f"写入 {OUT}：恶意 {n_m} 条，正常 {len(rows) - n_m} 条")


if __name__ == "__main__":
    main()
