"""D10：把用户上传的 CSV / Excel 转成“BIRD 格式的库”。

产物是一个会话目录：
    sessions/<uuid>/data.sqlite
    sessions/<uuid>/database_description/<表名>.csv   （与 BIRD 同格式的列说明）

这样 A0（graph/workflow.py）、db.py、guard.py 都不需要为上传场景做任何改动：
db.describe_schema 会自动读到列说明，查询照样走只读连接 + 授权器。

用法：
    res = ingest_file("sales.xlsx")
    run_a0("各城市的总销售额是多少？", "", res.db_path, llm_kind="fast")

模块划分（按处理顺序）：
    reader.py   读文件，所有单元格转成文本（第 2 步）
    naming.py   表名 / 列名清洗（第 3 步）
    types.py    类型推断与值清洗（第 4 步）
    writer.py   写 SQLite + 生成说明 CSV（第 5 步）
"""

from __future__ import annotations

import shutil
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from tablechat import config
from tablechat.ingest.errors import IngestError
from tablechat.ingest.naming import clean_column_names, clean_table_names
from tablechat.ingest.reader import read_file
from tablechat.ingest.types import infer_column
from tablechat.ingest.writer import ColumnSpec, TableMeta, TableSpec, write_database

__all__ = ["IngestError", "IngestResult", "ingest_file"]


@dataclass
class IngestResult:
    db_path: Path
    session_dir: Path
    tables: list[TableMeta]
    warnings: list[str] = field(default_factory=list)

    def summary(self) -> str:
        """给命令行 / 界面显示的一段概况。"""
        lines = [f"{t.name}（{t.n_rows} 行 × {len(t.columns)} 列）"
                 + (f"  原名：{t.original}" if t.original != t.name else "") for t in self.tables]
        lines += [f"⚠ {w}" for w in self.warnings]
        return "\n".join(lines)


def ingest_file(path: Path | str, sessions_root: Path | str | None = None) -> IngestResult:
    """读取上传文件，在 sessions_root/<uuid>/ 下生成库和列说明。无法入库时抛 IngestError。

    上限从 config 读取（运行时读，测试可以 monkeypatch）。超出上限直接拒绝，不截断。
    任何一步失败都会删掉已创建的会话目录，不留半成品。
    """
    path = Path(path)
    if not path.is_file():
        raise IngestError(f"找不到文件：{path}")
    size = path.stat().st_size
    if size > config.UPLOAD_MAX_BYTES:
        raise IngestError(f"文件 {size / 1024**2:.1f} MB，超过上限 {config.UPLOAD_MAX_BYTES / 1024**2:.0f} MB")

    raw_tables, warnings = read_file(path)
    _check_limits(raw_tables)

    table_names = clean_table_names([t.name for t in raw_tables])
    specs: list[TableSpec] = []
    for t, tname in zip(raw_tables, table_names):
        col_names = clean_column_names(t.header)
        cols = []
        for j, (orig, cname) in enumerate(zip(t.header, col_names)):
            r = infer_column([row[j] for row in t.rows])
            if r.n_failed:
                ex = "、".join(f"“{v}”" for v in r.failed_examples)
                warnings.append(f"表「{tname}」列「{cname}」有 {r.n_failed} 个值无法按{_KIND_CN[r.kind]}解析，"
                                f"已置为空（例如 {ex}）")
            cols.append(ColumnSpec(cname, orig.strip() if orig else None, r.sqlite_type, r.kind, r.values, r.note))
        specs.append(TableSpec(tname, t.name, cols))

    root = Path(sessions_root) if sessions_root is not None else config.SESSIONS_DIR
    # 目录名只用 uuid：db.connect_ro 用 file:...?mode=ro 的 URI，路径里有 ? # % 会被解析错
    session_dir = root / uuid.uuid4().hex
    session_dir.mkdir(parents=True)
    try:
        db_path, metas = write_database(specs, session_dir)
    except BaseException:
        shutil.rmtree(session_dir, ignore_errors=True)
        raise
    return IngestResult(db_path, session_dir, metas, warnings)


_KIND_CN = {"integer": "数值", "real": "数值", "percent": "百分数", "date": "日期", "datetime": "日期时间"}


def _check_limits(tables) -> None:
    if len(tables) > config.UPLOAD_MAX_TABLES:
        raise IngestError(f"有 {len(tables)} 张非空的表（sheet），超过上限 {config.UPLOAD_MAX_TABLES}")
    for t in tables:
        if len(t.rows) > config.UPLOAD_MAX_ROWS:
            raise IngestError(f"「{t.name}」有 {len(t.rows):,} 行，超过上限 {config.UPLOAD_MAX_ROWS:,} 行")
        if len(t.header) > config.UPLOAD_MAX_COLS:
            raise IngestError(f"「{t.name}」有 {len(t.header)} 列，超过上限 {config.UPLOAD_MAX_COLS} 列")
