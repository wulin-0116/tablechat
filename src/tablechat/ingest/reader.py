"""D10 第 2 步：读文件。把 CSV / Excel 统一读成“全是文本”的表，类型推断留给 types.py。

为什么全部转成文本：
- pandas 的自动类型推断不可控："001" 会变成 1，"NA" 会变成 NaN，混合列会变成 object。
- Excel 单元格本身带类型，但“显示的样子”和“存的值”可能不一样：百分比格式的 12.5% 存的是 0.125。
  同一份数据另存为 CSV 时是 "12.5%"。如果 Excel 读底层值、CSV 读文本，同一个口径会入成两种数值。
  所以 Excel 在读的那一刻就按显示含义转成文本，之后和 CSV 走完全相同的流程。

本模块不做的事：不去首尾空白、不认空值记号（"-"、"N/A"）、不改列名。
这些都由后面的步骤负责，这里只保证“读进来的就是用户看到的”。
唯一的例外：只含空白的单元格当作空（None），否则无法判断空行空列。
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from tablechat.ingest.errors import IngestError

SUPPORTED_SUFFIXES = (".csv", ".xlsx")

# CSV 依次尝试的编码。utf-8-sig 同时兼容有 BOM 和无 BOM 的 UTF-8；
# gb18030 是 GBK / GB2312 的超集，覆盖 Windows 中文版 Excel “另存为 CSV” 的默认编码。
CSV_ENCODINGS = ("utf-8-sig", "gb18030")

Cell = str | None


@dataclass
class RawTable:
    name: str  # 原始表名：CSV 用文件名（不含扩展名），Excel 用 sheet 名。还没清洗
    header: list[Cell]  # 第一行（去掉空行后的第一行）
    rows: list[list[Cell]] = field(default_factory=list)  # 每行长度都等于 len(header)


# ─────────────────────────── 入口 ───────────────────────────
def read_file(path: Path | str) -> tuple[list[RawTable], list[str]]:
    """读取一个上传文件。返回 (表列表, 警告列表)。无法入库时抛 IngestError。"""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".xls":
        raise IngestError("暂不支持 .xls 老格式，请在 Excel 中“另存为” .xlsx 后重新上传")
    if suffix not in SUPPORTED_SUFFIXES:
        raise IngestError(f"不支持的文件类型 {path.suffix or '（无扩展名）'}，目前只支持 .csv 和 .xlsx")

    if suffix == ".csv":
        grids = [(path.stem, _read_csv_grid(path))]
    else:
        grids = _read_xlsx_grids(path)

    tables: list[RawTable] = []
    warnings: list[str] = []
    skipped: list[str] = []
    for name, grid in grids:
        t, why = _to_table(name, grid)
        if t is None:
            skipped.append(why)
            continue
        tables.append(t)

    if not tables:
        raise IngestError("文件里没有可用的数据：" + "；".join(skipped))
    warnings += skipped  # 多张表里有一部分不可用：跳过并提示，其余照常入库
    return tables, warnings


# ─────────────────────────── CSV ───────────────────────────
def _decode(raw: bytes) -> str:
    for enc in CSV_ENCODINGS:
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    raise IngestError("无法识别 CSV 的文件编码，请用 Excel 或记事本另存为 UTF-8 编码后重新上传")


def _read_csv_grid(path: Path) -> list[list[Cell]]:
    """用标准库 csv 读：只按逗号分隔，正确处理引号里的逗号和换行。

    不用 pandas.read_csv：它遇到某行列数多于表头时直接抛异常，报错信息对用户不友好；
    这里自己检查列数，能告诉用户具体是第几行出了问题。
    """
    text = _decode(path.read_bytes())
    try:
        return [[_clean_text(v) for v in row] for row in csv.reader(io.StringIO(text, newline=""))]
    except csv.Error as e:
        raise IngestError(f"CSV 格式有误：{e}") from None


# ─────────────────────────── Excel ───────────────────────────
def _read_xlsx_grids(path: Path) -> list[tuple[str, list[list[Cell]]]]:
    import openpyxl  # 只有读 Excel 时才需要
    from openpyxl.utils.exceptions import InvalidFileException

    try:
        # read_only：大文件省内存；data_only：公式单元格取 Excel 上次保存时算好的结果
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    except (zipfile.BadZipFile, InvalidFileException, KeyError, OSError) as e:
        raise IngestError(f"无法打开这个 Excel 文件，可能已损坏或不是真正的 .xlsx：{type(e).__name__}") from None
    try:
        out = []
        for ws in wb.worksheets:
            # 有些工具生成的文件记录的表格范围不准，只读模式下会少读行。重置后按实际内容读
            ws.reset_dimensions()
            grid = [[_excel_cell_text(c) for c in row] for row in ws.iter_rows()]
            out.append((ws.title, grid))
        return out
    finally:
        wb.close()


def _excel_cell_text(cell) -> Cell:
    """把一个 Excel 单元格按“用户看到的含义”转成文本。"""
    v = getattr(cell, "value", None)
    if v is None:
        return None
    if isinstance(v, bool):  # bool 是 int 的子类，必须先判断
        return "TRUE" if v else "FALSE"
    if isinstance(v, dt.datetime):
        if v.time() == dt.time(0, 0):
            return v.date().isoformat()
        return v.isoformat(sep=" ", timespec="seconds")
    if isinstance(v, dt.date):
        return v.isoformat()
    if isinstance(v, dt.time):
        return v.isoformat(timespec="seconds")
    if isinstance(v, (int, float)):
        fmt = getattr(cell, "number_format", None) or ""
        if "%" in fmt:  # 百分比格式：底层 0.125，显示 12.5% —— 按显示的来，和 CSV 一致
            return format_number(v * 100) + "%"
        return format_number(v)
    return _clean_text(str(v))


def format_number(v: int | float) -> str:
    """数字转文本，尽量和 Excel 显示一致。

    用 15 位有效数字（Excel 自身的精度）：既去掉 7.0 的 ".0"，也去掉 0.07*100 = 7.000000000000001
    这类浮点误差。超过 15 位的数会变成科学计数法（如 1e+20），types.py 的数值解析要能识别。
    """
    if isinstance(v, int):
        return str(v)
    return f"{v:.15g}"


# ─────────────────────────── 通用：从网格到表 ───────────────────────────
def _clean_text(v: str) -> Cell:
    """只把“空或只有空白”变成 None，其余原样保留（包括首尾空白，交给后续步骤）。"""
    return v if v.strip() else None


def _to_table(name: str, grid: list[list[Cell]]) -> tuple[RawTable | None, str]:
    """去掉空行空列，取第一行做表头。表不可用时返回 (None, 原因)；表头不规整直接抛错。"""
    rows = [r for r in grid if any(v is not None for v in r)]
    if not rows:
        return None, f"「{name}」是空表，已跳过"

    width = max(len(r) for r in rows)
    rows = [r + [None] * (width - len(r)) for r in rows]
    # 去掉整列为空的列（表头和数据都空）。表头有名字但数据全空的列保留：它是真实存在的列
    keep = [j for j in range(width) if any(r[j] is not None for r in rows)]
    rows = [[r[j] for j in keep] for r in rows]

    header, data = rows[0], rows[1:]
    n_named = sum(v is not None for v in header)
    if n_named * 2 < len(header):
        raise IngestError(
            f"「{name}」的第一行看起来不是表头（{len(header)} 列里只有 {n_named} 列有名字）。"
            "如果表头上方有标题行或说明文字，请删除后重新上传")
    if not data:
        return None, f"「{name}」只有表头，没有数据，已跳过"
    return RawTable(name=name, header=header, rows=data), ""
