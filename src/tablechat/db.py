"""数据库访问层：只读连接、执行（带超时和行数上限）、表结构描述。

相对 D1 官方教程的四个改进：
1. 只读：用 URI 的 mode=ro 打开，任何写操作都会被 SQLite 拒绝（不依赖模型听话）。
2. 授权器（D5）：set_authorizer 在 SQLite 内核层面逐操作放行，默认拒绝。见 _authorizer。
3. 超时：用 set_progress_handler 中断跑太久的 SQL（D0 check_gold 里用过同样的写法）。
4. 不再写死数据库：所有函数都接收 db_path，可以指向任意 BIRD 库或用户上传的表。

2 和 3 是护栏（guard.py）之外的第二道防线：护栏在解析层看 SQL 文本，授权器不理解 SQL，
只认 SQLite 执行时实际发出的操作码，所以能挡住解析器没见过的语法。
"""

from __future__ import annotations

import csv
import io
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path

from tablechat.config import BIRD_DB_DIR


# ─────────────────────────── 连接与执行 ───────────────────────────
# 授权器放行的操作：查表、读列、调函数、递归 CTE。其余一律拒绝（白名单，不是黑名单——
# 新版 SQLite 增加新操作码时，默认是拒绝而不是放行）。
_ALLOWED_ACTIONS = frozenset({
    sqlite3.SQLITE_SELECT,     # 执行一个 SELECT
    sqlite3.SQLITE_READ,       # 读某张表的某一列
    sqlite3.SQLITE_FUNCTION,   # 调用函数（具体函数名再查黑名单）
    sqlite3.SQLITE_RECURSIVE,  # WITH RECURSIVE
})

# 这几个函数即使“只是函数调用”也能读写文件 / 加载扩展，必须单独挡掉。
_DENIED_FUNCTIONS = frozenset({"load_extension", "readfile", "writefile", "fts3_tokenizer",
                               "edit", "sqlite_compileoption_used"})


def _authorizer(action: int, arg1, arg2, db_name, trigger_name) -> int:
    """SQLite 每执行一个操作就回调一次；返回 SQLITE_DENY 则整条语句失败。

    注意 PRAGMA、ATTACH、EXPLAIN 这些不在白名单里，会被拒绝；写操作在只读连接上本来就会失败，
    这里再挡一层是为了即使将来换成可写连接（比如 D10 导入上传的表）也不会出事。
    """
    if action == sqlite3.SQLITE_FUNCTION:
        return sqlite3.SQLITE_DENY if str(arg2 or "").lower() in _DENIED_FUNCTIONS else sqlite3.SQLITE_OK
    return sqlite3.SQLITE_OK if action in _ALLOWED_ACTIONS else sqlite3.SQLITE_DENY


def connect_ro(db_path: Path | str, authorize: bool = True) -> sqlite3.Connection:
    """只读连接。文件不存在时直接报错（mode=ro 不会像默认模式那样新建空库）。

    authorize=False 只给内部用（describe_schema 要读 sqlite_master，走的也是普通 SELECT，
    所以其实不需要关；留这个参数是为了排查问题时能单独关掉授权器做对比）。
    """
    p = Path(db_path)
    if not p.exists():
        raise FileNotFoundError(p)
    con = sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True)
    if authorize:
        con.set_authorizer(_authorizer)
    return con


@dataclass
class QueryResult:
    columns: list[str] = field(default_factory=list)
    rows: list[tuple] = field(default_factory=list)
    truncated: bool = False  # 结果是否超过 max_rows 被截断
    error: str | None = None  # 出错时的信息（不抛异常，交给上层决定怎么处理）
    seconds: float = 0.0

    @property
    def ok(self) -> bool:
        return self.error is None


def run_sql(db_path: Path | str, sql: str, timeout: float = 30.0, max_rows: int = 50) -> QueryResult:
    """执行一条 SQL。出错不抛异常，而是写进 QueryResult.error。"""
    start = time.time()
    con = connect_ro(db_path)
    # SQLite 每执行约 1 万条虚拟机指令回调一次；返回非 0 就中断当前查询
    con.set_progress_handler(lambda: int(time.time() - start > timeout), 10_000)
    try:
        cur = con.execute(sql)
        cols = [d[0] for d in cur.description] if cur.description else []
        rows = cur.fetchmany(max_rows + 1)  # 多取一行，用来判断是否被截断
        return QueryResult(cols, rows[:max_rows], len(rows) > max_rows, None, time.time() - start)
    except sqlite3.Error as e:
        msg = str(e)
        if msg == "interrupted":
            msg = f"查询超时（>{timeout:.0f}s）被中断"
        elif "not authorized" in msg:
            msg = f"该操作被只读授权器拒绝：{msg}"
        return QueryResult(error=msg, seconds=time.time() - start)
    finally:
        con.close()


def format_result(r: QueryResult) -> str:
    """把结果转成给模型看的文本：表头 + 每行一行，用 | 分隔。"""
    if not r.ok:
        return f"Error: {r.error}"
    if not r.rows:
        return "(0 rows)"
    lines = [" | ".join(r.columns)]
    lines += [" | ".join("NULL" if v is None else str(v) for v in row) for row in r.rows]
    if r.truncated:
        lines.append(f"...（只显示前 {len(r.rows)} 行）")
    return "\n".join(lines)


# ─────────────────────────── 表结构 ───────────────────────────
def list_tables(db_path: Path | str) -> list[str]:
    con = connect_ro(db_path)
    try:
        rows = con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
        return [r[0] for r in rows]
    finally:
        con.close()


def column_names(db_path: Path | str) -> list[str]:
    """库里所有列名（去重，保持出现顺序）。D6 的故障注入用它，不依赖 DDL 的排版格式。"""
    con = connect_ro(db_path)
    try:
        out: dict[str, None] = {}
        for t in list_tables(db_path):
            cur = con.execute(f"SELECT * FROM {_quote(t)} LIMIT 0")
            for d in cur.description or []:
                out.setdefault(d[0], None)
        return list(out)
    finally:
        con.close()


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def load_descriptions(db_path: Path | str) -> dict[str, dict[str, str]]:
    """读取 BIRD 自带的列说明：database_description/<表名>.csv。

    返回 {表名小写: {列名小写: 说明文字}}。没有说明文件时返回空字典（用户上传的表就是这种情况）。
    两个坑（都在真实数据上遇到过）：
    - 有的 CSV 是 cp1252 编码（如 european_football_2），有的带 BOM → 依次尝试解码；
    - 文件名大小写和表名不一致（如 student_club 的 Member.csv 对应表 member）→ 一律按小写匹配。
    """
    desc_dir = Path(db_path).parent / "database_description"
    out: dict[str, dict[str, str]] = {}
    if not desc_dir.is_dir():
        return out
    for f in desc_dir.glob("*.csv"):
        raw = f.read_bytes()
        for enc in ("utf-8-sig", "cp1252"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        else:
            continue
        cols: dict[str, str] = {}
        for row in csv.DictReader(io.StringIO(text)):
            row = {(k or "").strip(): (v or "").strip() for k, v in row.items()}
            name = row.get("original_column_name", "")
            if not name:
                continue
            parts = []
            if row.get("column_name") and row["column_name"].lower() != name.lower():
                parts.append(f"全称: {row['column_name']}")
            if row.get("column_description"):
                parts.append(row["column_description"])
            if row.get("value_description"):
                parts.append(f"取值: {row['value_description']}")
            cols[name.lower()] = "；".join(parts).replace("\n", " ")
        out[f.stem.lower()] = cols
    return out


def describe_schema(
    db_path: Path | str,
    tables: list[str] | None = None,
    sample_rows: int = 3,
    with_descriptions: bool = True,
) -> str:
    """生成给模型看的表结构：建表语句 + 样例行 + （可选）列说明。

    相对官方教程的 sql_db_schema：多了列说明；表名大小写不敏感；样例值过长时截断。
    """
    con = connect_ro(db_path)
    try:
        all_tables = {t.lower(): t for t in list_tables(db_path)}
        wanted = [all_tables[t.lower()] for t in (tables or all_tables.values()) if t.lower() in all_tables]
        descs = load_descriptions(db_path) if with_descriptions else {}
        parts = []
        for t in wanted:
            ddl = con.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (t,)).fetchone()[0]
            block = [ddl.strip()]
            if sample_rows:
                cur = con.execute(f"SELECT * FROM {_quote(t)} LIMIT {sample_rows}")
                cols = [d[0] for d in cur.description]
                rows = cur.fetchall()
                if rows:
                    block.append(f"/* {len(rows)} rows from {t}:")
                    block.append(" | ".join(cols))
                    block += [" | ".join(str(v)[:40] for v in r) for r in rows]
                    block.append("*/")
            col_desc = descs.get(t.lower(), {})
            if col_desc:
                block.append(f"/* 列说明 {t}:")
                block += [f"- {c}: {d}" for c, d in col_desc.items() if d]
                block.append("*/")
            parts.append("\n".join(block))
        return "\n\n".join(parts)
    finally:
        con.close()


# ─────────────────────────── BIRD 路径 ───────────────────────────
def bird_db_path(db_id: str) -> Path:
    """BIRD 数据库文件路径，例如 bird_db_path("financial")。"""
    p = BIRD_DB_DIR / db_id / f"{db_id}.sqlite"
    if not p.exists():
        raise FileNotFoundError(f"找不到 BIRD 数据库 {db_id}：{p}（先运行 scripts/download_bird.py）")
    return p
