"""D10 第 4 步：types.py 的测试。

分三层：单值解析（parse_number / parse_date / normalize）→ 整列推断（infer_column）→
在 conftest 的样例文件上跑 reader + infer_column，确认整条链路的结果符合预期。
"""

import datetime as dt

import pytest

from tablechat.ingest.reader import read_file
from tablechat.ingest.types import (
    infer_column, looks_like_code, normalize, parse_date, parse_number,
)


# ─────────────────────────── normalize ───────────────────────────
@pytest.mark.parametrize("raw", [None, "", "  ", "-", "--", "—", "/", "N/A", "n/a", "NA", "#N/A",
                                 "NULL", "null", "None", "NaN", "无", "空", "暂无", " 缺失 "])
def test_null_tokens(raw):
    assert normalize(raw) is None


@pytest.mark.parametrize("raw, expected", [(" 北京 ", "北京"), ("0", "0"), ("-5", "-5"), ("无锡", "无锡"),
                                           ("NAN京", "NAN京"), ("n/a2", "n/a2")])
def test_not_null(raw, expected):
    assert normalize(raw) == expected


# ─────────────────────────── parse_number ───────────────────────────
@pytest.mark.parametrize("s, value, percent", [
    ("0", 0, False),
    ("42", 42, False),
    ("-42", -42, False),
    ("+7", 7, False),
    ("−3", -3, False),                 # Unicode 减号
    ("3.14", 3.14, False),
    (".5", 0.5, False),
    ("-0.5", -0.5, False),
    ("1,234", 1234, False),
    ("1,234,567.89", 1234567.89, False),
    ("¥99.5", 99.5, False),
    ("￥0.5", 0.5, False),
    ("$1,000.25", 1000.25, False),
    ("€ 12", 12, False),
    ("-¥5", -5, False),
    ("¥-5", -5, False),
    ("12.5%", 12.5, True),
    ("8%", 8.0, True),
    ("-3.25%", -3.25, True),
    ("1e+20", 1e20, False),             # reader.format_number 对超大数会输出科学计数法
    ("1.5E-3", 0.0015, False),
    (" 56 ", 56, False),
])
def test_parse_number_ok(s, value, percent):
    p = parse_number(s)
    assert p is not None and p.value == pytest.approx(value) and p.percent == percent


@pytest.mark.parametrize("s", [
    "", "abc", "12a", "1,23", "12,34,567", "1,2345", ",123", "1.2.3",
    "--5", "-¥-5", "¥5%", "%", "¥", "3.5万", "12kg", "1.2k", "1 234", "(100)",
    "１２３",                             # 全角数字
    "inf", "nan", "NaN", "Infinity", "1e999",
    "2024-01-05", "TRUE", "0x1F",
])
def test_parse_number_rejected(s):
    assert parse_number(s) is None


def test_parse_number_int_vs_float():
    assert isinstance(parse_number("1,234").value, int)
    assert isinstance(parse_number("1234.0").value, float)
    assert isinstance(parse_number("8%").value, float)
    assert isinstance(parse_number("99999999999999999999").value, float)  # 超出 64 位整数
    assert parse_number("1,234").thousands and parse_number("¥5").currency


# ─────────────────────────── parse_date ───────────────────────────
@pytest.mark.parametrize("s, expected, has_time", [
    ("2024-01-05", dt.datetime(2024, 1, 5), False),
    ("2024/1/5", dt.datetime(2024, 1, 5), False),
    ("2024.01.05", dt.datetime(2024, 1, 5), False),
    ("2024年1月5日", dt.datetime(2024, 1, 5), False),
    ("2024年01月05", dt.datetime(2024, 1, 5), False),
    ("2024-01-05 13:30", dt.datetime(2024, 1, 5, 13, 30), True),
    ("2024-01-05 13:30:15", dt.datetime(2024, 1, 5, 13, 30, 15), True),
    ("2024-01-05T08:00:00", dt.datetime(2024, 1, 5, 8), True),
    ("2024/1/5 8:05", dt.datetime(2024, 1, 5, 8, 5), True),
    ("2024年1月5日 09:00", dt.datetime(2024, 1, 5, 9), True),
    ("2024-02-29", dt.datetime(2024, 2, 29), False),     # 闰年
])
def test_parse_date_ok(s, expected, has_time):
    p = parse_date(s)
    assert p is not None and p.value == expected and p.has_time == has_time


@pytest.mark.parametrize("s", [
    "01/02/2024",          # 月日顺序不明
    "5/1/24",
    "2024-01",             # 只有年月
    "08:30",               # 只有时间
    "2024-1/5",            # 分隔符不一致
    "2023-02-29",          # 不存在的日期
    "2024-13-01",
    "2024-01-05 25:00",
    "45296",               # Excel 序列号
    "20240105",            # 紧凑写法：和 8 位数字分不开
    "2024",
    "明天",
])
def test_parse_date_rejected(s):
    assert parse_date(s) is None


# ─────────────────────────── looks_like_code ───────────────────────────
@pytest.mark.parametrize("values, expected", [
    (["00123", "00456"], True),
    (["123", "0456"], True),                     # 一个带前导零就够
    (["13800138000", "13900139000"], True),      # 手机号
    (["110101199001011234"], True),              # 18 位纯数字
    (["0", "10", "20"], False),                  # 单独的 0 不算前导零
    (["0.5", "1.5"], False),
    (["123", "4567"], False),
    (["13800138000", "abc"], False),             # 不全是数字：交给后面的步骤（最终会是 TEXT）
    (["1234567890"], False),                     # 10 位：可能是金额
])
def test_looks_like_code(values, expected):
    assert looks_like_code(values) is expected


# ─────────────────────────── infer_column ───────────────────────────
def test_infer_empty():
    r = infer_column([None, "", "-"])
    assert (r.sqlite_type, r.kind, r.values) == ("TEXT", "empty", [None, None, None])


def test_infer_integer_with_nulls():
    r = infer_column(["1,234", "-", "56", None])
    assert (r.sqlite_type, r.kind) == ("INTEGER", "integer")
    assert r.values == [1234, None, 56, None] and r.n_failed == 0
    assert "千分位" in r.note


def test_infer_real():
    r = infer_column(["¥99.5", "$1,000.25", "3"])
    assert (r.sqlite_type, r.kind) == ("REAL", "real")
    assert r.values == [99.5, 1000.25, 3.0] and all(isinstance(v, float) for v in r.values)
    assert "货币" in r.note and "千分位" in r.note


def test_infer_percent():
    r = infer_column(["12.5%", "8%", "-3.25%"])
    assert (r.sqlite_type, r.kind) == ("REAL", "percent")
    assert r.values == [12.5, 8.0, -3.25]
    assert "单位：%" in r.note


def test_infer_mixed_percent_stays_text():
    r = infer_column(["12.5%", "0.3", "8%"])
    assert r.kind == "text" and r.values == ["12.5%", "0.3", "8%"]


def test_infer_code_keeps_leading_zero():
    r = infer_column(["00123", "00456", None, "789"])
    assert (r.sqlite_type, r.kind) == ("TEXT", "code")
    assert r.values == ["00123", "00456", None, "789"]


def test_infer_date_unified():
    r = infer_column(["2024-01-05", "2024/2/1", "2024年3月9日", ""])
    assert (r.sqlite_type, r.kind) == ("TEXT", "date")
    assert r.values == ["2024-01-05", "2024-02-01", "2024-03-09", None]
    assert "已转换" in r.note


def test_infer_iso_date_has_no_conversion_note():
    r = infer_column(["2024-01-05", "2024-02-01"])
    assert r.kind == "date" and "已转换" not in r.note


def test_infer_datetime_pads_date_only_values():
    """同一列里有的带时间、有的不带：统一成完整格式，字符串比较才正确。"""
    r = infer_column(["2024-01-05 13:30", "2024-01-06"])
    assert r.kind == "datetime"
    assert r.values == ["2024-01-05 13:30:00", "2024-01-06 00:00:00"]


def test_infer_datetime_all_midnight_becomes_date():
    r = infer_column(["2024-01-05 00:00:00", "2024-01-06 00:00"])
    assert r.kind == "date" and r.values == ["2024-01-05", "2024-01-06"]


def test_infer_threshold_boundary():
    # 19/20 = 95%：达到阈值
    r = infer_column([str(i) for i in range(1, 20)] + ["待定"])
    assert r.kind == "integer" and r.n_failed == 1 and r.failed_examples == ["待定"]
    assert r.values[-1] is None
    # 18/20 = 90%：不到阈值，整列保持文本，一个值都不丢
    r = infer_column([str(i) for i in range(1, 19)] + ["待定", "未知"])
    assert r.kind == "text" and r.values[-2:] == ["待定", "未知"]


def test_infer_failures_with_digits_keep_text():
    """解析失败的值含数字（像编码、写错的日期）就不置空，整列保持文本，一个值都不丢。
    真实案例：UCI Online Retail 的发票号 536365 / C536379（C 开头 = 取消单），商品码 85123 / 85123A。"""
    r = infer_column(["536365"] * 98 + ["C536379"] * 2)
    assert r.kind == "text" and r.values[-1] == "C536379"
    r = infer_column(["85123"] * 97 + ["85123A", "POST", "M"])
    assert r.kind == "text" and "85123A" in r.values
    r = infer_column(["2024-01-05"] * 20 + ["2024-13-01"])
    assert r.kind == "text" and r.values[-1] == "2024-13-01"


def test_infer_text_is_stripped_only():
    r = infer_column([" 北京市 ", "上海市", "TRUE"])
    assert r.kind == "text" and r.values == ["北京市", "上海市", "TRUE"]


def test_infer_number_like_years_are_integers_not_dates():
    r = infer_column(["2022", "2023", "2024"])
    assert r.kind == "integer" and r.values == [2022, 2023, 2024]


# ─────────────────────────── 在样例文件上走通 reader → infer ───────────────────────────
def _columns(path):
    tables, _ = read_file(path)
    t = tables[0]
    return {h: infer_column([row[j] for row in t.rows]) for j, h in enumerate(t.header)}


def test_numbers_csv_end_to_end(numbers_csv):
    c = _columns(numbers_csv)
    assert c["工号"].kind == "code" and c["工号"].values == ["00123", "00456", "00789"]
    assert c["手机号"].kind == "code"
    assert c["金额"].kind == "integer" and c["金额"].values == [1234, None, 56]
    assert c["单价"].kind == "real" and c["单价"].values == [99.5, 1000.25, 0.5]
    assert c["毛利率"].kind == "percent" and c["毛利率"].values == [12.5, 8.0, -3.25]
    assert c["数量"].kind == "integer" and c["数量"].values == [3, None, 10]


def test_percent_xlsx_matches_csv(percent_xlsx, tmp_path):
    """同一份数据，Excel 百分比单元格和 CSV 文本 "12.5%" 入库后是同一个数。"""
    csv = tmp_path / "same.csv"
    csv.write_text("名称,毛利率\n甲,12.5%\n乙,8%\n", encoding="utf-8")
    assert _columns(percent_xlsx)["毛利率"].values == _columns(csv)["毛利率"].values == [12.5, 8.0]


def test_dates_xlsx_end_to_end(dates_xlsx):
    c = _columns(dates_xlsx)
    assert c["日期单元格"].kind == "date"
    assert c["日期单元格"].values == ["2024-01-05", "2024-02-01", "2024-03-09"]
    assert c["日期时间单元格"].kind == "datetime"
    assert c["日期时间单元格"].values == ["2024-01-05 13:30:00", "2024-02-01 08:00:00", "2024-03-09 00:00:00"]
    assert c["文本日期"].values == ["2024-01-05", "2024-02-01", "2024-03-09"]


def test_mixed_csv_end_to_end(mixed_csv):
    c = _columns(mixed_csv)
    m = c["mostly_num"]
    assert m.kind == "integer" and m.n_failed == 3 and m.failed_examples == ["待定"] * 3
    assert m.values[:4] == [None, None, None, 3]
    assert c["half"].kind == "text"
