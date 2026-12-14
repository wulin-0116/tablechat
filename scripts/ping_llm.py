"""连通性测试：主模型和快模型，分别测“纯对话”和“带工具”两种调用。

为什么要测“带工具”：项目一发现 langchain_openai 遇到 gpt-6 开头的模型名且带工具时，
会自动改走 Responses API（/v1/responses），返回的 content 变成列表。
这里把“默认”和“强制 Chat Completions（use_responses_api=False）”都试一遍，
看你的中转接口支持哪种，D2 写 llm.py 时就用能用的那种。

用法：uv run python scripts/ping_llm.py
"""

from __future__ import annotations

import os
import time

from dotenv import load_dotenv
from langchain_core.tools import tool
from langchain_openai import ChatOpenAI

load_dotenv()


@tool
def add(a: int, b: int) -> int:
    """计算两个整数的和。"""
    return a + b


def make(model: str, responses_api: bool | None) -> ChatOpenAI:
    kw = dict(
        model=model,
        base_url=os.environ["LLM_BASE_URL"],
        api_key=os.environ["LLM_API_KEY"],
        timeout=60,
        max_retries=1,
    )
    if responses_api is not None:
        kw["use_responses_api"] = responses_api
    return ChatOpenAI(**kw)


def try_call(label: str, fn) -> None:
    start = time.time()
    try:
        msg = fn()
        content = msg.content
        kind = type(content).__name__
        calls = getattr(msg, "tool_calls", None) or []
        brief = str(content)[:60].replace("\n", " ")
        print(f"  ✅ {label:<34} {time.time() - start:5.1f}s  content={kind:<4} "
              f"tool_calls={[c['name'] for c in calls]}  {brief!r}")
    except Exception as e:  # noqa: BLE001
        print(f"  ❌ {label:<34} {time.time() - start:5.1f}s  {type(e).__name__}: {str(e)[:120]}")


def main() -> None:
    for model in (os.environ["LLM_MODEL"], os.environ["LLM_FAST_MODEL"]):
        print(f"\n== {model} ==")
        for api in (None, False):
            tag = "默认" if api is None else "use_responses_api=False"
            llm = make(model, api)
            try_call(f"纯对话 / {tag}", lambda: llm.invoke("只回答数字：1+1=?"))
            try_call(
                f"带工具 / {tag}",
                lambda: llm.bind_tools([add], tool_choice="any").invoke("用工具算 2+3"),
            )


if __name__ == "__main__":
    main()