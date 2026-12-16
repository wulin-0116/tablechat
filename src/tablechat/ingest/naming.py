"""D10 第 3 步：表名、列名清洗。

原则：尽量保留用户的原名（包括中文），只改“会出问题”的地方。
改过的名字由调用方把原名写进说明 CSV（第 5 步），模型能同时看到新名和原名。

为什么不把列名统一换成 c1、c2 或拼音：模型看到“销售额”会自然写出 "销售额"，
换成无意义的名字反而多一层翻译，更容易写错。SQLite 和 sqlglot 都支持带双引号的中文标识符（第 7 步有测试）。

会出问题的地方，以及对应规则：
- 引号、分号、方括号、反引号：模型写 SQL 时容易引用错 → 删除
- 空白、换行、控制字符：模型几乎不可能原样写对 → 空白折叠成 "_"，控制字符删除
- 空名字：没法引用 → col_<位置> / table_<位置>
- 纯数字列名（如 "2024"）：模型如果忘了加引号，SELECT 2024 会被当成常数，查询不报错但结果错 → 加前缀 col_
- 重名：SQLite 的标识符对 ASCII 字母不区分大小写，Name 和 name 会冲突 → 按 casefold 去重，加 _2、_3
- 过长：64 个字符截断（足够容纳常见的中文长表头）

表名另外几条，因为表名会成为 database_description/<表名>.csv 的文件名，还要能被 db.list_tables 列出：
- Windows 文件名非法字符 \\ / : * ? " < > | → 删除；"." 换成 "_"（也避免和 库.表 的写法混淆）
- Windows 保留名 CON、PRN、AUX、NUL、COM1–9、LPT1–9（不区分大小写）→ 加后缀 _t
- 以 sqlite 开头：SQLite 禁止 sqlite_ 开头的表名；db.list_tables 用 NOT LIKE 'sqlite_%' 过滤，
  LIKE 里的 _ 是通配符，所以 "sqliteX" 这种名字建得出来却会被隐藏 → 加前缀 t_
- Windows 文件名不区分大小写，load_descriptions 也按小写匹配 → 表名同样按 casefold 去重
"""

from __future__ import annotations

import re
import unicodedata

MAX_NAME_LEN = 64

_STRIP_CHARS = re.compile(r'["`\[\];]')
_WIN_ILLEGAL = re.compile(r'[\\/:*?"<>|]')
_WIN_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
_NUMBER_LIKE = re.compile(r"^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$")


def quote_ident(name: str) -> str:
    """把表名 / 列名变成 SQL 里安全的标识符。所有拼进 SQL 的名字都必须经过这里。"""
    return '"' + name.replace('"', '""') + '"'


# ─────────────────────────── 列名 ───────────────────────────
def clean_column_names(names: list[str | None]) -> list[str]:
    """按位置返回清洗后的列名，与输入一一对应。"""
    out = []
    for i, raw in enumerate(names):
        s = _basic_clean(raw)
        if not s:
            s = f"col_{i + 1}"
        elif _NUMBER_LIKE.match(s):
            s = f"col_{s}"
        out.append(s[:MAX_NAME_LEN])
    return _dedupe(out)


# ─────────────────────────── 表名 ───────────────────────────
def clean_table_names(names: list[str | None]) -> list[str]:
    """按位置返回清洗后的表名，与输入一一对应。"""
    out = []
    for i, raw in enumerate(names):
        s = _WIN_ILLEGAL.sub("", raw or "")
        s = _basic_clean(s).replace(".", "_").strip("_ ")
        if not s:
            s = f"table_{i + 1}"
        if s.casefold() in _WIN_RESERVED:
            s = f"{s}_t"
        if s.casefold().startswith("sqlite"):
            s = f"t_{s}"
        out.append(s[:MAX_NAME_LEN])
    return _dedupe(out)


# ─────────────────────────── 内部 ───────────────────────────
def _basic_clean(raw: str | None) -> str:
    if raw is None:
        return ""
    s = _STRIP_CHARS.sub("", str(raw))
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Cc" or ch.isspace())  # 删控制字符，保留空白
    s = s.strip()
    return re.sub(r"\s+", "_", s)


def _dedupe(names: list[str]) -> list[str]:
    """按 casefold 去重：第一次出现的保持不变，之后的加 _2、_3……（新名字也不能和已有的冲突）。"""
    taken: set[str] = set()
    out = []
    for name in names:
        candidate, k = name, 2
        while candidate.casefold() in taken:
            suffix = f"_{k}"
            candidate = name[:MAX_NAME_LEN - len(suffix)] + suffix
            k += 1
        taken.add(candidate.casefold())
        out.append(candidate)
    return out
