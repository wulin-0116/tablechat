"""模型客户端。全项目只在这里创建 ChatOpenAI。

固定 use_responses_api=False：D0 的 ping 测试表明，这样 content 一定是字符串，
带工具时 tool_calls 也正常，比默认的 Responses API 更快。
"""

from __future__ import annotations

from functools import lru_cache

from langchain_openai import ChatOpenAI

from tablechat.config import get_settings


@lru_cache(maxsize=4)
def get_llm(kind: str = "main", temperature: float | None = None) -> ChatOpenAI:
    """kind="main" 用主模型，kind="fast" 用快模型。同参数只创建一次。"""
    s = get_settings()
    kw = dict(
        model=s.model if kind == "main" else s.fast_model,
        base_url=s.base_url,
        api_key=s.api_key,
        use_responses_api=False,
        timeout=s.llm_timeout,
        max_retries=1,
    )
    # 不默认传 temperature：部分推理模型不接受这个参数会直接报错。
    # D3 评测时用 scripts/ping 确认你的模型支持后，再考虑设 0 以提高可复现性。
    if temperature is not None:
        kw["temperature"] = temperature
    return ChatOpenAI(**kw)
