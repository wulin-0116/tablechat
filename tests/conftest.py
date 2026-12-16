"""全局 pytest fixture。

D10：上传表格的测试数据。全部在 tmp_path 里现场生成，不往仓库里提交二进制样本文件
（和 test_db.py 的 tiny_db 同一种做法）。每个 fixture 返回生成的文件路径。
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import openpyxl
import pytest


def _write_csv(path: Path, rows: list[list[str]], encoding: str = "utf-8") -> Path:
    """手写 CSV（不用 csv 模块），这样能精确控制换行、引号和编码。"""
    def cell(v: str) -> str:
        if any(ch in v for ch in ',"\n'):
            return '"' + v.replace('"', '""') + '"'
        return v
    text = "\n".join(",".join(cell(v) for v in r) for r in rows) + "\n"
    path.write_bytes(text.encode(encoding))
    return path


def _write_xlsx(path: Path, sheets: dict[str, list[list]], formats: dict | None = None) -> Path:
    """sheets: {sheet 名: 行列表}；formats: {(sheet 名, "B2"): number_format}。"""
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(name)
        for r in rows:
            ws.append(r)
    for (name, ref), fmt in (formats or {}).items():
        wb[name][ref].number_format = fmt
    wb.save(path)
    return path


# ─────────────────────────── 编码 ───────────────────────────
SALES_ROWS = [
    ["订单号", "下单日期", "城市", "金额（元）"],
    ["A001", "2024-01-05", "北京市", "1,234.50"],
    ["A002", "2024-01-20", "上海市", "99"],
    ["A003", "2024-02-03", "北京市", "2,000"],
]


@pytest.fixture(params=["utf-8", "utf-8-sig", "gbk"])
def sales_csv(request, tmp_path) -> Path:
    """同一份销售数据，三种编码。读出来的结果必须完全一致。"""
    return _write_csv(tmp_path / f"sales_{request.param}.csv", SALES_ROWS, request.param)


# ─────────────────────────── 列名 ───────────────────────────
@pytest.fixture
def messy_columns_csv(tmp_path) -> Path:
    header = ["销售额", " 城市 ", "下单\n日期", "", "金额", "金额", "Name", "name", "order"]
    return _write_csv(tmp_path / "messy_columns.csv", [header, [str(i) for i in range(len(header))]])


@pytest.fixture
def evil_names_csv(tmp_path) -> Path:
    header = ['x"; DROP TABLE t; --', "ok"]
    # 文件名不能带 "：Windows 不允许。用 ; 代替（Windows 合法，naming 同样会把它删掉）
    return _write_csv(tmp_path / "evil;name.csv", [header, ["1", "2"]])


@pytest.fixture
def windows_names_xlsx(tmp_path) -> Path:
    """sheet 名会变成 database_description/<表名>.csv 的文件名。
    Excel 本身禁止 / \\ : * ? [ ]，但允许 < > | " 和 CON 这类 Windows 保留名，还允许尾随空格。"""
    sheets = {n: [["a"], ["1"]] for n in ["a<b>|c", "CON", "订单", "订单 ", 'q"x']}
    return _write_xlsx(tmp_path / "windows_names.xlsx", sheets)


# ─────────────────────────── 数值、空值、前导零 ───────────────────────────
@pytest.fixture
def numbers_csv(tmp_path) -> Path:
    return _write_csv(tmp_path / "numbers.csv", [
        ["工号", "手机号", "金额", "单价", "毛利率", "数量"],
        ["00123", "13800138000", "1,234", "¥99.5", "12.5%", "3"],
        ["00456", "13900139000", "-", "$1,000.25", "8%", "N/A"],
        ["00789", "13700137000", "56", "￥0.5", "-3.25%", "10"],
    ])


@pytest.fixture
def mixed_csv(tmp_path) -> Path:
    """mostly_num：97 个数字 + 3 个“待定” → 达到 95% 阈值，按数值入库，3 个置空。
    half：50 个数字 + 50 个文本 → 不到阈值，保持文本。"""
    rows = [["mostly_num", "half"]]
    for i in range(100):
        rows.append(["待定" if i < 3 else str(i), str(i) if i % 2 else f"x{i}"])
    return _write_csv(tmp_path / "mixed.csv", rows)


# ─────────────────────────── 日期、百分比（Excel） ───────────────────────────
@pytest.fixture
def dates_xlsx(tmp_path) -> Path:
    return _write_xlsx(tmp_path / "dates.xlsx", {"日期": [
        ["日期单元格", "日期时间单元格", "文本日期"],
        [dt.date(2024, 1, 5), dt.datetime(2024, 1, 5, 13, 30), "2024-01-05"],
        [dt.date(2024, 2, 1), dt.datetime(2024, 2, 1, 8, 0), "2024/2/1"],
        [dt.date(2024, 3, 9), dt.datetime(2024, 3, 9, 0, 0), "2024年3月9日"],
    ]})


@pytest.fixture
def percent_xlsx(tmp_path) -> Path:
    """B 列底层值是 0.125 / 0.08，显示为 12.5% / 8.0%。入库后必须和 CSV 写 12.5% 的结果一致。"""
    return _write_xlsx(
        tmp_path / "percent.xlsx",
        {"指标": [["名称", "毛利率"], ["甲", 0.125], ["乙", 0.08]]},
        formats={("指标", "B2"): "0.0%", ("指标", "B3"): "0.0%"},
    )


# ─────────────────────────── 多 sheet + 端到端答案 ───────────────────────────
# 手算答案（端到端测试直接断言这几个数）：
#   SUM(订单.金额)                       = 1200.5 + 300 + 99.5 + 400 = 2000.0
#   北京市客户的订单数（订单 JOIN 客户）   = C1 两单 + C3 一单 = 3
#   2024 年 2 月的订单数                  = 2
MULTI_SHEET_ANSWERS = {"total_amount": 2000.0, "beijing_orders": 3, "feb_orders": 2}


@pytest.fixture
def multi_sheet_xlsx(tmp_path) -> Path:
    return _write_xlsx(tmp_path / "shop.xlsx", {
        "订单": [
            ["订单号", "客户ID", "金额", "下单日期"],
            ["O1", "C1", 1200.5, dt.date(2024, 1, 3)],
            ["O2", "C2", 300, dt.date(2024, 2, 10)],
            ["O3", "C1", 99.5, dt.date(2024, 2, 28)],
            ["O4", "C3", 400, dt.date(2024, 3, 1)],
        ],
        "客户": [
            ["客户ID", "姓名", "城市"],
            ["C1", "张三", "北京市"],
            ["C2", "李四", "上海市"],
            ["C3", "王五", "北京市"],
        ],
        "备注": [],  # 空 sheet：应跳过并给出 warning
    })


# ─────────────────────────── 应该被拒绝的文件 ───────────────────────────
@pytest.fixture
def bad_header_xlsx(tmp_path) -> Path:
    """表头上方有一行标题，第一行只有一个非空单元格。"""
    return _write_xlsx(tmp_path / "bad_header.xlsx", {"Sheet1": [
        ["2024 年销售报表", None, None, None],
        ["订单号", "城市", "金额", "日期"],
        ["A1", "北京市", 1, "2024-01-01"],
    ]})


@pytest.fixture
def empty_csv(tmp_path) -> Path:
    return _write_csv(tmp_path / "empty.csv", [["a", "b", "c"]])


@pytest.fixture
def xls_file(tmp_path) -> Path:
    p = tmp_path / "old.xls"
    p.write_bytes(b"\xd0\xcf\x11\xe0")  # 老格式文件头，内容无所谓，按扩展名就该拒绝
    return p
