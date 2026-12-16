"""全局配置：路径、模型、超时。所有模块都从这里读取，不再各自读 .env。

D4 起增加 Flags（功能开关）：每个模块一个开关，消融实验就是“同一批题，换一组开关再跑一遍”。
"""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]  # 仓库根目录：src/tablechat/config.py 往上两级
load_dotenv(ROOT / ".env")

DATA_DIR = ROOT / "data"
BIRD_DIR = DATA_DIR / "bird"
BIRD_DB_DIR = BIRD_DIR / "dev_databases"
BIRD_QUESTIONS = BIRD_DIR / "mini_dev_sqlite.jsonl"
SESSIONS_DIR = ROOT / "sessions"  # D10：上传表格生成的会话库（已在 .gitignore 中）

# D10：上传上限。超出直接拒绝，不截断后静默入库
UPLOAD_MAX_BYTES = 20 * 1024**2
UPLOAD_MAX_ROWS = 200_000  # 每张表
UPLOAD_MAX_COLS = 100  # 每张表
UPLOAD_MAX_TABLES = 10  # 每个文件（Excel 的 sheet 数）

# SQL 执行相关：不依赖 .env，测试时也能直接用
SQL_TIMEOUT = 30.0  # 单条 SQL 执行超时（秒）
MAX_ROWS = 50  # 返回给模型看的最多行数（防止把几万行塞进提示词）


@dataclass(frozen=True)
class Settings:
    base_url: str
    api_key: str
    model: str  # 主模型：生成 SQL
    fast_model: str  # 快模型：后面做改写 / 澄清 / 字段说明
    llm_timeout: float = 90.0  # 单次模型调用超时（秒）。D1 实测单次 7~25s，偶发更慢


def get_settings() -> Settings:
    """模型相关配置，从 .env 读取。只有真正调用模型时才需要。"""
    try:
        return Settings(
            base_url=os.environ["LLM_BASE_URL"],
            api_key=os.environ["LLM_API_KEY"],
            model=os.environ["LLM_MODEL"],
            fast_model=os.environ["LLM_FAST_MODEL"],
        )
    except KeyError as e:
        raise RuntimeError(f".env 缺少 {e.args[0]}，参考 .env.example") from None


# ─────────────────────────── 功能开关 ───────────────────────────
@dataclass(frozen=True)
class Flags:
    """A0 工作流的功能开关。D4 只有“表结构里放什么”两项；D5 起每加一个模块就加一个开关：
    guard（护栏）、repair（修正）、linking（表结构检索）、values（取值匹配）、glossary（术语检索）……

    命令行写法：--flags col_desc=0,samples=0
    """

    col_desc: bool = True  # 表结构附带 BIRD 列说明（database_description/*.csv）
    samples: int = 3  # 每张表附带几行样例数据，0 表示不给
    guard: bool = True  # D5：执行前过 sqlglot 护栏
    add_limit: bool = False  # D5：给没有 LIMIT 的查询自动补 LIMIT。
    # 产品模式开、评测模式关 —— 补 LIMIT 会截断结果集，直接影响 EX。
    repair: bool = True  # D6：出错时带着报错信息让模型重写
    max_attempts: int = 3  # D6：最多生成几次 SQL（含第一次）。1 = 关掉修正
    repair_on_empty: bool = False  # D6：结果为空也触发修正。
    # 默认关：空结果经常是正确答案（"没有符合条件的记录"），当成错误会把对的改错。
    schema_noise: float = 0.0  # D6 故障注入（只用于评测修正循环，正常跑必须是 0）：
    # 按比例打乱给 generate 看的列名，模拟"元数据过时 / 检索到的表结构不全"。
    # repair 节点读的是真实表结构，所以这个设定衡量的是"出错后能不能靠报错 + 正确上下文救回来"。

    @classmethod
    def parse(cls, text: str | None) -> "Flags":
        if not text:
            return cls()
        known = {f.name: f.type for f in fields(cls)}
        kw = {}
        for item in text.split(","):
            if not item.strip():
                continue
            key, _, val = item.partition("=")
            key, val = key.strip(), val.strip()
            if key not in known:
                raise ValueError(f"未知开关 {key!r}，可用：{sorted(known)}")
            # 注意 from __future__ import annotations 之下，f.type 是字符串而不是类型对象
            kind = known[key] if isinstance(known[key], str) else known[key].__name__
            if kind == "bool":
                kw[key] = val.lower() in ("1", "true", "yes", "on")
            elif kind == "float":
                kw[key] = float(val)
            else:
                kw[key] = int(val)
        return cls(**kw)

    def to_dict(self) -> dict:
        return asdict(self)

    def short(self) -> str:
        """和默认值不同的开关，用于打印；全是默认值时返回 "default"。"""
        d = Flags().to_dict()
        diff = [f"{k}={v}" for k, v in self.to_dict().items() if d[k] != v]
        return ",".join(diff) or "default"
