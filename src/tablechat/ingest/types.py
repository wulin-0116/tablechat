"""D10 第 4 步：类型推断与值清洗。

输入：一列文本（reader.py 保证 CSV 和 Excel 都已经是“用户看到的文本”）。
输出：SQLite 类型 + 转换后的值 + 一句说明（第 5 步写进说明 CSV，给模型看）。

整列判断的顺序（先命中先返回）：
  1. 空值归一化（"-"、"N/A"、"无" …… → None）；全空 → TEXT
  2. 编码保护：带前导零的纯数字（工号 00123）、11 位以上的纯数字（手机号、身份证号）→ TEXT
  3. 日期：≥ 95% 能解析 → 统一成 ISO 文本
  4. 数值：≥ 95% 能解析 → INTEGER / REAL（千分位、货币符号、百分号）
  5. 其他 → TEXT

“达到 95% 但个别值解析失败”的，失败的值置为 None，并计数、给出例子，由调用方写进 warnings。
不到 95% 就整列保持文本，一个值都不丢。
例外：解析失败的值里只要有一个**含数字**（C536379、85123A、2024-13-01），就整列保持文本。
这类值多半是有意义的编码或写错的数据，不是“待定”“未知”这种占位词，置空会丢信息
（比如发票号里 C 开头表示取消单，置空后就再也查不出取消单了）。

刻意不支持（写进已知限制，宁可保留文本也不猜）：
- 01/02/2024 这类月日顺序不明的日期
- 只有年月的 2024-01、只有时间的 08:30
- 纯数字的 Excel 序列号日期（45296）：会和金额、数量混淆。真正的日期单元格在 reader.py 已转好
- 带单位的数值：3.5万、12kg、1.2k
- 空格做千分位（1 234）、会计格式的负数（(100)）、全角数字（１２３）
"""

from __future__ import annotations

import datetime as dt
import math
import re
from dataclasses import dataclass, field

THRESHOLD = 0.95

# 比较时先 strip 再 casefold
NULL_TOKENS = frozenset({"", "-", "--", "—", "/", "n/a", "na", "#n/a", "null", "none", "nan", "nil",
                         "无", "空", "暂无", "缺失"})

# ─────────────────────────── 数值 ───────────────────────────
# 只认 ASCII 数字（Python 的 \d 会匹配全角数字等 Unicode 数字，int("１２３") 也能成功，这里刻意不接受）
_NUM = re.compile(
    r"""^
    (?P<sign>[+-]?)
    (?P<cur>[¥￥$€£]?)\s*
    (?P<sign2>[+-]?)
    (?P<int>[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)?      # 整数部分：要么严格的千分位分组，要么一串数字
    (?P<frac>\.[0-9]+)?
    (?P<exp>[eE][+-]?[0-9]+)?
    (?P<pct>%?)
    $""", re.X)

_INT64_MAX = 2**63 - 1


@dataclass(frozen=True)
class ParsedNumber:
    value: int | float
    percent: bool = False
    thousands: bool = False
    currency: bool = False


def parse_number(s: str) -> ParsedNumber | None:
    """解析一个数值。失败返回 None。

    百分数返回百分数本身：'12.5%' → 12.5（不是 0.125），列说明里会注明单位是 %。
    这样用户说“毛利率大于 10%”时，模型写 > 10 就是对的。
    """
    s = s.strip().replace("−", "-")  # 把 Unicode 减号 − 当成普通减号
    m = _NUM.match(s)
    if not m or (m["int"] is None and m["frac"] is None):
        return None
    if m["sign"] and m["sign2"]:  # "-¥-5" 这种两个符号的
        return None
    if m["cur"] and m["pct"]:  # "¥5%" 没有意义
        return None
    sign = "-" if "-" in (m["sign"] + m["sign2"]) else ""
    digits = (m["int"] or "0").replace(",", "")
    body = sign + digits + (m["frac"] or "") + (m["exp"] or "")
    if m["frac"] or m["exp"] or m["pct"]:
        value: int | float = float(body)
        if not math.isfinite(value):  # 1e999 → inf：不是用户想表达的数
            return None
    else:
        value = int(body)
        if abs(value) > _INT64_MAX:  # SQLite 的 INTEGER 是 64 位
            value = float(value)
    return ParsedNumber(value, percent=bool(m["pct"]), thousands="," in (m["int"] or ""),
                        currency=bool(m["cur"]))


# ─────────────────────────── 日期 ───────────────────────────
_TIME = r"(?:[ T](?P<H>[0-9]{1,2}):(?P<M>[0-9]{2})(?::(?P<S>[0-9]{2}))?)?"
_DATE_PATTERNS = [
    # 分隔符前后必须一致：2024-01-05、2024/1/5、2024.1.5；2024-1/5 不认
    re.compile(r"^(?P<y>[0-9]{4})(?P<sep>[-/.])(?P<m>[0-9]{1,2})(?P=sep)(?P<d>[0-9]{1,2})" + _TIME + "$"),
    re.compile(r"^(?P<y>[0-9]{4})年(?P<m>[0-9]{1,2})月(?P<d>[0-9]{1,2})日?" + _TIME + "$"),
]


@dataclass(frozen=True)
class ParsedDate:
    value: dt.datetime
    has_time: bool


def parse_date(s: str) -> ParsedDate | None:
    """解析一个日期 / 日期时间。年份必须是 4 位且在前面；不合法的日期（2月30日）返回 None。"""
    s = s.strip()
    for pat in _DATE_PATTERNS:
        m = pat.match(s)
        if not m:
            continue
        try:
            v = dt.datetime(int(m["y"]), int(m["m"]), int(m["d"]),
                            int(m["H"] or 0), int(m["M"] or 0), int(m["S"] or 0))
        except ValueError:
            return None
        return ParsedDate(v, has_time=m["H"] is not None)
    return None


# ─────────────────────────── 空值、编码 ───────────────────────────
def normalize(v: str | None) -> str | None:
    """去首尾空白；空值记号 → None。"""
    if v is None:
        return None
    s = v.strip()
    return None if s.casefold() in NULL_TOKENS else s


_DIGITS = re.compile(r"^[0-9]+$")
CODE_MIN_LEN = 11  # 手机号 11 位、身份证 18 位、银行卡 16–19 位


def looks_like_code(values: list[str]) -> bool:
    """编码类的列：按数字存会丢前导零，或者求和、比较大小没有意义。

    - 只要有一个值是带前导零的纯数字（00123）→ 是编码
    - 所有值都是纯数字，且最长的有 11 位以上 → 是编码（手机号、身份证号）
    """
    if any(_DIGITS.match(v) and len(v) > 1 and v[0] == "0" for v in values):
        return True
    return all(_DIGITS.match(v) for v in values) and max(len(v) for v in values) >= CODE_MIN_LEN


# ─────────────────────────── 整列推断 ───────────────────────────
@dataclass
class ColumnResult:
    sqlite_type: str  # INTEGER / REAL / TEXT
    kind: str  # empty / code / date / datetime / integer / real / percent / text
    values: list  # 转换后的值；空值是 None
    notes: list[str] = field(default_factory=list)  # 做过的转换，给模型看
    n_failed: int = 0  # 解析失败被置为 None 的个数
    failed_examples: list[str] = field(default_factory=list)  # 最多 3 个，用于 warning

    @property
    def note(self) -> str:
        return "；".join(self.notes)


def infer_column(raw: list[str | None], threshold: float = THRESHOLD) -> ColumnResult:
    values = [normalize(v) for v in raw]
    present = [v for v in values if v is not None]
    if not present:
        return ColumnResult("TEXT", "empty", values, ["整列为空"])

    if looks_like_code(present):
        return ColumnResult("TEXT", "code", values, ["编码类数字，按文本存储（保留前导零）"])

    r = _try_dates(values, present, threshold)
    if r is not None:
        return r
    r = _try_numbers(values, present, threshold)
    if r is not None:
        return r
    return ColumnResult("TEXT", "text", values)


def _failed(values: list, parsed: list) -> tuple[int, list[str]]:
    bad = [v for v, p in zip(values, parsed) if v is not None and p is None]
    return len(bad), bad[:3]


_HAS_DIGIT = re.compile(r"[0-9]")


def _failures_are_droppable(values: list, parsed: list) -> bool:
    """解析失败的值能不能安全地置空：只有全是不含数字的占位词（待定、未知、TBD）才可以。"""
    return not any(v is not None and p is None and _HAS_DIGIT.search(v) for v, p in zip(values, parsed))


def _try_dates(values, present, threshold) -> ColumnResult | None:
    parsed = [parse_date(v) if v is not None else None for v in values]
    ok = [p for p in parsed if p is not None]
    if len(ok) < threshold * len(present):
        return None
    if not _failures_are_droppable(values, parsed):
        return None
    with_time = any(p.has_time and p.value.time() != dt.time(0) for p in ok)
    if with_time:
        # 统一成完整的日期时间，字符串比较和 BETWEEN 才是对的（'2024-01-05' < '2024-01-05 08:00:00'）
        out = [p.value.isoformat(sep=" ", timespec="seconds") if p else None for p in parsed]
        kind, notes = "datetime", ["日期时间，格式 YYYY-MM-DD HH:MM:SS"]
    else:
        out = [p.value.date().isoformat() if p else None for p in parsed]
        kind, notes = "date", ["日期，格式 YYYY-MM-DD"]
    if any(not _ISO_TEXT.match(v) for v in present):
        notes.append("原始写法不统一，已转换")
    n, ex = _failed(values, parsed)
    return ColumnResult("TEXT", kind, out, notes, n, ex)


_ISO_TEXT = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}( [0-9]{2}:[0-9]{2}:[0-9]{2})?$")


def _try_numbers(values, present, threshold) -> ColumnResult | None:
    parsed = [parse_number(v) if v is not None else None for v in values]
    ok = [p for p in parsed if p is not None]
    if len(ok) < threshold * len(present):
        return None
    if not _failures_are_droppable(values, parsed):
        return None

    n_pct = sum(p.percent for p in ok)
    if 0 < n_pct < len(ok):
        # 一部分带 %、一部分不带：12.5% 和 0.3 到底是不是同一个口径，没法判断 → 保持文本
        return None

    notes = []
    if any(p.thousands for p in ok):
        notes.append("原始写法含千分位，已转为数值")
    if any(p.currency for p in ok):
        notes.append("已去掉货币符号")

    if n_pct:
        out = [float(p.value) if p else None for p in parsed]
        notes.insert(0, "单位：%（12.5 表示 12.5%）")
        sqlite_type, kind = "REAL", "percent"
    elif all(isinstance(p.value, int) for p in ok):
        out = [p.value if p else None for p in parsed]
        sqlite_type, kind = "INTEGER", "integer"
    else:
        out = [float(p.value) if p else None for p in parsed]
        sqlite_type, kind = "REAL", "real"
    n, ex = _failed(values, parsed)
    return ColumnResult(sqlite_type, kind, out, notes, n, ex)
