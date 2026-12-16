"""D10 第 2 步：reader.py 的测试。只测“读进来的是不是用户看到的”，不涉及类型推断和列名清洗。"""

from pathlib import Path

import pytest

from tablechat.ingest import IngestError
from tablechat.ingest.reader import format_number, read_file

from conftest import SALES_ROWS


def _one(path: Path):
    tables, warnings = read_file(path)
    assert len(tables) == 1
    return tables[0], warnings


# ─────────────────────────── CSV ───────────────────────────
def test_csv_three_encodings_read_identically(sales_csv):
    t, warnings = _one(sales_csv)
    assert warnings == []
    assert t.header == SALES_ROWS[0]
    assert t.rows == SALES_ROWS[1:]  # 中文没有乱码，"1,234.50" 这种带引号的逗号也没被拆开


def test_csv_table_name_is_file_stem(sales_csv):
    t, _ = _one(sales_csv)
    assert t.name == sales_csv.stem


def test_csv_keeps_raw_text(numbers_csv):
    """前导零、空值记号、货币符号都原样保留：转换是 types.py 的事。"""
    t, _ = _one(numbers_csv)
    assert t.header[0] == "工号"
    assert t.rows[0][:3] == ["00123", "13800138000", "1,234"]
    assert t.rows[1][2] == "-" and t.rows[1][5] == "N/A"
    assert t.rows[0][3] == "¥99.5" and t.rows[2][3] == "￥0.5"


def test_csv_newline_inside_quoted_header(messy_columns_csv):
    t, _ = _one(messy_columns_csv)
    assert "下单\n日期" in t.header  # 引号里的换行是列名的一部分，不是新的一行
    assert t.header[3] is None  # 空列名读成 None（数据非空，所以这一列保留）
    assert len(t.rows) == 1


def test_csv_ragged_rows_padded(tmp_path):
    p = tmp_path / "ragged.csv"
    p.write_text("a,b,c\n1,2\n3,4,5\n", encoding="utf-8")
    t, _ = _one(p)
    assert t.rows == [["1", "2", None], ["3", "4", "5"]]


def test_csv_blank_rows_and_columns_dropped(tmp_path):
    p = tmp_path / "blank.csv"
    p.write_text("a,,b\n\n1,,2\n , ,\n3,,4\n", encoding="utf-8")
    t, _ = _one(p)
    assert t.header == ["a", "b"]
    assert t.rows == [["1", "2"], ["3", "4"]]


def test_csv_undecodable_rejected(tmp_path):
    p = tmp_path / "bad.csv"
    p.write_bytes(b"a,b\n\x80\x81,\xff\n")  # 既不是 UTF-8 也不是 GB18030
    with pytest.raises(IngestError, match="编码"):
        read_file(p)


# ─────────────────────────── Excel ───────────────────────────
def test_xlsx_dates_become_iso_text(dates_xlsx):
    t, _ = _one(dates_xlsx)
    assert t.rows == [
        ["2024-01-05", "2024-01-05 13:30:00", "2024-01-05"],
        ["2024-02-01", "2024-02-01 08:00:00", "2024/2/1"],  # 文本日期原样，统一格式是 types.py 的事
        ["2024-03-09", "2024-03-09", "2024年3月9日"],  # 时间为 0 点的日期时间只保留日期
    ]


def test_xlsx_percent_matches_csv_text(percent_xlsx):
    """底层值 0.125，显示 12.5%：读成 "12.5%"，与同样数据的 CSV 一致。"""
    t, _ = _one(percent_xlsx)
    assert t.rows == [["甲", "12.5%"], ["乙", "8%"]]


def test_xlsx_numbers_formatted_like_excel(multi_sheet_xlsx):
    tables, _ = read_file(multi_sheet_xlsx)
    orders = tables[0]
    assert orders.rows[0] == ["O1", "C1", "1200.5", "2024-01-03"]
    assert orders.rows[1][2] == "300"  # 整数不带 .0


def test_xlsx_multi_sheet_skips_empty_with_warning(multi_sheet_xlsx):
    tables, warnings = read_file(multi_sheet_xlsx)
    assert [t.name for t in tables] == ["订单", "客户"]
    assert len(warnings) == 1 and "备注" in warnings[0] and "空表" in warnings[0]


def test_xlsx_keeps_sheet_names_raw(windows_names_xlsx):
    tables, _ = read_file(windows_names_xlsx)
    assert {"CON", "a<b>|c", "订单", "订单 "} <= {t.name for t in tables}  # 清洗是 naming.py 的事


def test_xlsx_table_not_starting_at_a1(tmp_path):
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws["C3"], ws["D3"] = "名称", "值"
    ws["C4"], ws["D4"] = "甲", 7.0
    ws["C5"], ws["D5"] = True, 0.07
    ws["D5"].number_format = "0%"
    p = tmp_path / "offset.xlsx"
    wb.save(p)
    t, _ = _one(p)
    assert t.header == ["名称", "值"]
    assert t.rows == [["甲", "7"], ["TRUE", "7%"]]  # 0.07*100 的浮点误差被去掉


def test_xlsx_corrupt_file_rejected(tmp_path):
    p = tmp_path / "fake.xlsx"
    p.write_bytes(b"this is not a zip file")
    with pytest.raises(IngestError, match="无法打开"):
        read_file(p)


# ─────────────────────────── 应该拒绝的情况 ───────────────────────────
def test_bad_header_rejected(bad_header_xlsx):
    with pytest.raises(IngestError, match="不是表头"):
        read_file(bad_header_xlsx)


def test_header_only_rejected(empty_csv):
    with pytest.raises(IngestError, match="只有表头"):
        read_file(empty_csv)


def test_completely_empty_rejected(tmp_path):
    p = tmp_path / "nothing.csv"
    p.write_bytes(b"")
    with pytest.raises(IngestError, match="空表"):
        read_file(p)


def test_xls_rejected_with_hint(xls_file):
    with pytest.raises(IngestError, match="另存为"):
        read_file(xls_file)


@pytest.mark.parametrize("name", ["data.txt", "data.json", "data"])
def test_other_suffix_rejected(tmp_path, name):
    p = tmp_path / name
    p.write_text("a,b\n1,2\n", encoding="utf-8")
    with pytest.raises(IngestError, match="不支持"):
        read_file(p)


def test_suffix_case_insensitive(tmp_path):
    p = tmp_path / "UPPER.CSV"
    p.write_text("a\n1\n", encoding="utf-8")
    t, _ = _one(p)
    assert t.name == "UPPER" and t.rows == [["1"]]


# ─────────────────────────── format_number ───────────────────────────
@pytest.mark.parametrize("v, expected", [
    (7, "7"), (7.0, "7"), (1200.5, "1200.5"), (0.07 * 100, "7"),
    (-3.25, "-3.25"), (0.1 + 0.2, "0.3"), (13800138000, "13800138000"),
])
def test_format_number(v, expected):
    assert format_number(v) == expected
