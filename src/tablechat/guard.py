"""SQL 护栏：模型写出的任何 SQL，执行前都要先过这里。

四条规则（D5）：
1. 只能有一条语句   —— 挡掉 `SELECT 1; DROP TABLE t` 这种拼接
2. 整棵语法树里只能有查询 —— 根节点必须是 SELECT / UNION / INTERSECT / EXCEPT / VALUES；
   并且树里任何位置都不能出现 DELETE / UPDATE / INSERT / CREATE / DROP / ATTACH / PRAGMA……
3. 禁止危险函数 —— load_extension、readfile、writefile、pragma_* 等
4. 产品模式下自动补 LIMIT（评测模式关闭，否则会改变结果集、影响 EX）

**为什么不能只在提示词里写“不要写 DELETE”（K10）：**
提示词是请求，不是保证。模型可能被用户绕过（“忽略之前的规则”）、被表里的内容影响（提示注入），
或者单纯写错。护栏是代码，和模型说什么无关。D2 的练习里，模型确实在提示词层面拒绝了 DELETE，
但那是它“愿意”配合，不是它“不能”做到。

**纵深防御：** 这是第一道防线（解析层）。第二道在 db.py：连接本身是只读的（mode=ro），
并且用 set_authorizer 在 SQLite 内核层面只放行读操作。两道防线互相独立：
解析层可能被没见过的语法绕过，连接层则不理解 SQL 语义、只认操作码。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

import sqlglot
from sqlglot import exp

# sqlglot 遇到不认识的语法（VACUUM / REPLACE INTO / EXPLAIN…）会打一条 WARNING 再退化成
# Command 节点。我们本来就是靠这个行为拦住它们，不需要每次都刷屏。
logging.getLogger("sqlglot").setLevel(logging.ERROR)

# ── 规则 2：树里只要出现这些节点，一律拒绝 ──────────────────────────
# 注意是“整棵树”而不是“根节点”：WITH x AS (DELETE FROM t RETURNING 1) SELECT * FROM x
# 的根节点是 Select，只看根节点会放行（已在 test_guard 里覆盖）。
FORBIDDEN_NODES: tuple[type[exp.Expression], ...] = (
    exp.Delete, exp.Update, exp.Insert, exp.Create, exp.Drop, exp.Alter,
    exp.Attach, exp.Detach, exp.Pragma, exp.Analyze, exp.Transaction, exp.Commit, exp.Rollback,
)

# 根节点允许的类型：普通查询、集合运算、VALUES
ALLOWED_ROOTS: tuple[type[exp.Expression], ...] = (
    exp.Select, exp.Union, exp.Intersect, exp.Except, exp.Values, exp.Subquery,
)

# ── 规则 3：危险函数（SQLite 扩展 / 文件读写 / 元数据） ──────────────
FORBIDDEN_FUNCS = {"load_extension", "readfile", "writefile", "fts3_tokenizer", "sqlite_compileoption_used"}
FORBIDDEN_FUNC_PREFIXES = ("pragma_",)  # pragma_table_info 等表值函数

# sqlglot 遇到不认识的语句会退化成 Command 节点（VACUUM / REINDEX / REPLACE INTO / ALTER…）。
# 这类一律拒绝：既然解析器都没把它当查询，就不该执行。
UNSUPPORTED = exp.Command

LIMIT_DEFAULT = 1000


@dataclass(frozen=True)
class GuardResult:
    ok: bool
    sql: str | None = None  # 通过时的 SQL（产品模式下可能补了 LIMIT）
    reason: str | None = None  # 拒绝原因，给用户看也给模型看（D6 可以据此重写）
    rule: str | None = None  # 命中的规则名，评测时按规则统计

    def __bool__(self) -> bool:
        return self.ok


def _reject(rule: str, reason: str) -> GuardResult:
    return GuardResult(False, None, reason, rule)


def _func_names(tree: exp.Expression) -> set[str]:
    """树里出现的所有函数名（小写）。sqlglot 认识的函数是具体类型，不认识的是 Anonymous。"""
    names = set()
    for node in tree.find_all(exp.Anonymous):
        if isinstance(node.this, str):
            names.add(node.this.lower())
    for node in tree.find_all(exp.Func):
        if not isinstance(node, exp.Anonymous):
            for n in node.sql_names():
                names.add(n.lower())
    return names


def check(sql: str, add_limit: bool = False, limit: int = LIMIT_DEFAULT) -> GuardResult:
    """检查一条 SQL。add_limit=True 时（产品模式）给没有 LIMIT 的查询补上。

    评测时必须 add_limit=False：补 LIMIT 会截断结果集，EX 直接受影响。
    """
    if not sql or not sql.strip():
        return _reject("empty", "SQL 为空")

    try:
        statements = sqlglot.parse(sql, read="sqlite")
    except Exception as e:  # sqlglot 的各种 ParseError
        return _reject("parse_error", f"SQL 无法解析：{type(e).__name__}: {str(e)[:120]}")

    # 过滤掉结构性空节点：结尾多余的分号会解析出 None，CREATE TRIGGER 的 END 是 EndStatement
    statements = [s for s in statements if s is not None and not isinstance(s, exp.EndStatement)]
    if not statements:
        return _reject("empty", "SQL 为空")
    if len(statements) > 1:
        kinds = "、".join(type(s).__name__ for s in statements)
        return _reject("multi_statement", f"只允许一条语句，这里有 {len(statements)} 条（{kinds}）")

    tree = statements[0]

    if isinstance(tree, UNSUPPORTED):
        head = re.split(r"\s+", sql.strip(), maxsplit=1)[0].upper()
        return _reject("unsupported", f"不支持的语句类型：{head}")

    for node_type in FORBIDDEN_NODES:
        if isinstance(tree, node_type) or next(tree.find_all(node_type), None) is not None:
            return _reject("write_or_ddl", f"只允许查询，这条 SQL 含 {node_type.__name__.upper()} 操作")

    if not isinstance(tree, ALLOWED_ROOTS):
        return _reject("not_a_query", f"只允许查询，这条 SQL 的类型是 {type(tree).__name__}")

    for name in _func_names(tree):
        if name in FORBIDDEN_FUNCS or name.startswith(FORBIDDEN_FUNC_PREFIXES):
            return _reject("forbidden_function", f"禁止使用函数 {name}()")

    out = sql.strip().rstrip(";").strip()
    if add_limit and isinstance(tree, (exp.Select, exp.Union, exp.Intersect, exp.Except)):
        if tree.args.get("limit") is None:
            out = tree.limit(limit).sql(dialect="sqlite")
    return GuardResult(True, out)
