"""全局配置：路径、模型、超时。所有模块都从这里读取，不再各自读 .env。

D2 只放最基本的配置；D4 起会在这里增加“功能开关”（REPAIR / LINKING / ...）。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]  # 仓库根目录：src/tablechat/config.py 往上两级
load_dotenv(ROOT / ".env")

DATA_DIR = ROOT / "data"
BIRD_DIR = DATA_DIR / "bird"
BIRD_DB_DIR = BIRD_DIR / "dev_databases"
BIRD_QUESTIONS = BIRD_DIR / "mini_dev_sqlite.jsonl"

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
