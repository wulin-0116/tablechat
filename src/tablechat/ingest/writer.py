"""D10 第 5 步：写 SQLite + 生成 BIRD 格式的列说明 CSV。

产物（在调用方给定的会话目录里）：
    data.sqlite
    database_description/<表名>.csv

说明 CSV 与 BIRD 完全同格式（utf-8-sig，表头 original_column_name,column_name,column_description,
data_format,value_description），所以 db.load_descriptions / db.describe_schema 不用改就能读到，
A0 也就自动看到了原列名、单位、范围和取值。

字段对应（db.load_descriptions 的显示方式见括号）：
    original_column_name  清洗后的列名 —— 必须和库里的列名一致，load_descriptions 按它（小写）匹配
    column_name           清洗前的原列名，没改名时留空                （显示为“全称: 原列名”）
    column_description    转换说明 + 范围 + 空值比例                  （原样显示）
    data_format           integer / real / text / date ……            （不显示）
    value_description     低基数列的全部取值                          （显示为“取值: ……”）
一列没有任何可说明的内容时三个说明字段都留空，describe_schema 会自动跳过它。

写连接只在 write_database 里出现、用完即关；之后所有读取都走 db.connect_ro（只读 + 授权器）。
"""

from __future__ import annotations

import csv
import math
import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from tablechat.ingest.naming import quote_ident

DESC_DIR = "database_description"
DB_FILE = "data.sqlite"

LOW_CARDINALITY = 20  # 唯一值不超过这么多的列，列出全部取值（帮模型对上“北京”和“北京市”这种取值）
MAX_VALUE_LEN = 30  # 单个取值最多显示多少字符；超过的不列（多半是备注类长文本，列出来也没用）
MAX_DESC_LEN = 200  # column_description / value_description 的长度上限


@dataclass
class ColumnSpec:
    name: str  # 清洗后的列名（库里的列名）
    original: str | None  # 原列名（None = 原来是空的）
    sqlite_type: str  # INTEGER / REAL / TEXT
    kind: str  # types.ColumnResult.kind
    values: list  # 转换后的值，长度 = 行数
    note: str = ""  # types.ColumnResult.note


@dataclass
class TableSpec:
    name: str  # 清洗后的表名
    original: str  # 原表名（sheet 名 / 文件名）
    columns: list[ColumnSpec]

    @property
    def n_rows(self) -> int:
        return len(self.columns[0].values) if self.columns else 0

    def rows(self):
        for i in range(self.n_rows):
            yield tuple(to_db_value(c.values[i]) for c in self.columns)


@dataclass
class ColumnMeta:
    name: str
    original: str | None
    sqlite_type: str
    kind: str
    description: str  # 写进说明 CSV 的 column_description
    values_text: str  # 写进说明 CSV 的 value_description
    null_ratio: float
    n_distinct: int


@dataclass
class TableMeta:
    name: str
    original: str
    n_rows: int
    columns: list[ColumnMeta] = field(default_factory=list)


# ─────────────────────────── 值 ───────────────────────────
def to_db_value(v):
    """写进 SQLite 之前的最后一道关：所有“空”都变成 None。

    NaN 写进 SQLite 会存成 REAL 类型的 NaN，WHERE x IS NULL 查不到、COUNT(x) 还会把它算进去。
    pandas 3 的字符串列缺失值默认是 NaN，pd.NA 直接写还会报错，所以这里统一处理，不依赖上游一定干净。
    """
    if v is None:
        return None
    if isinstance(v, float) and math.isnan(v):
        return None
    if type(v).__name__ in ("NAType", "NaTType"):  # pd.NA / pd.NaT，不为这个 import pandas
        return None
    return v


# ─────────────────────────── 元数据 ───────────────────────────
def _fmt(v) -> str:
    if isinstance(v, float):
        return f"{v:.15g}"
    return str(v)


def describe_column(c: ColumnSpec) -> ColumnMeta:
    vals = [to_db_value(v) for v in c.values]
    present = [v for v in vals if v is not None]
    counts = Counter(present)
    null_ratio = 1 - len(present) / len(vals) if vals else 0.0

    parts: list[str] = []
    if c.note:
        parts.append(c.note)
    if present and c.kind in ("integer", "real", "percent", "date", "datetime"):
        lo, hi = min(present), max(present)
        parts.append(f"范围 {_fmt(lo)} ~ {_fmt(hi)}" if lo != hi else f"全部为 {_fmt(lo)}")
    if present and null_ratio >= 0.01:
        parts.append(f"空值 {null_ratio:.0%}")

    values_text = ""
    if (c.kind in ("text", "code") and 0 < len(counts) <= LOW_CARDINALITY
            and all(len(str(v)) <= MAX_VALUE_LEN for v in counts)):
        # 按出现次数从多到少；次数相同按值排序，保证每次生成的结果一样
        ordered = sorted(counts, key=lambda v: (-counts[v], str(v)))
        values_text = ", ".join(str(v) for v in ordered)

    original = c.original if c.original is not None and c.original != c.name else None
    if c.original is None:
        parts.insert(0, "原文件中这一列没有列名")
    return ColumnMeta(
        name=c.name, original=original, sqlite_type=c.sqlite_type, kind=c.kind,
        description="；".join(parts)[:MAX_DESC_LEN], values_text=values_text[:MAX_DESC_LEN],
        null_ratio=null_ratio, n_distinct=len(counts),
    )


# ─────────────────────────── 写入 ───────────────────────────
def write_database(tables: list[TableSpec], out_dir: Path) -> tuple[Path, list[TableMeta]]:
    """在 out_dir 下写 data.sqlite 和 database_description/。out_dir 必须已存在且为空。"""
    db_path = out_dir / DB_FILE
    con = sqlite3.connect(db_path)
    try:
        for t in tables:
            cols = ", ".join(f"{quote_ident(c.name)} {c.sqlite_type}" for c in t.columns)
            con.execute(f"CREATE TABLE {quote_ident(t.name)} ({cols})")
            placeholders = ", ".join("?" * len(t.columns))
            con.executemany(f"INSERT INTO {quote_ident(t.name)} VALUES ({placeholders})", t.rows())
        con.commit()
    finally:
        con.close()

    metas = [TableMeta(t.name, t.original, t.n_rows, [describe_column(c) for c in t.columns]) for t in tables]
    desc_dir = out_dir / DESC_DIR
    desc_dir.mkdir()
    for m in metas:
        write_description_csv(m, desc_dir / f"{m.name}.csv")
    return db_path, metas


def write_description_csv(meta: TableMeta, path: Path) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["original_column_name", "column_name", "column_description", "data_format", "value_description"])
        for c in meta.columns:
            w.writerow([c.name, c.original or "", c.description, c.kind, c.values_text])
