"""记录每一次大模型调用：在哪个节点、耗时、输入长度、token 数。

用法：rec = LLMCallRecorder(); graph.invoke(..., {"callbacks": [rec], ...}); rec.calls
原理：LangChain 在每次调用聊天模型前后会触发回调（on_chat_model_start / on_llm_end），
LangGraph 会在 metadata 里带上当前节点名 langgraph_node。
"""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass
from typing import Any
from uuid import UUID

from langchain_core.callbacks import BaseCallbackHandler


@dataclass
class LLMCall:
    node: str
    seconds: float
    in_chars: int  # 输入消息总字符数（不依赖模型是否返回 token 统计）
    in_tokens: int | None = None
    out_tokens: int | None = None
    error: str | None = None


class LLMCallRecorder(BaseCallbackHandler):
    def __init__(self) -> None:
        self._pending: dict[UUID, tuple[float, str, int]] = {}
        self.calls: list[LLMCall] = []

    def on_chat_model_start(self, serialized, messages, *, run_id: UUID,
                            metadata: dict[str, Any] | None = None, **kw) -> None:
        chars = sum(len(str(m.content)) for batch in messages for m in batch)
        node = (metadata or {}).get("langgraph_node", "?")
        self._pending[run_id] = (time.time(), node, chars)

    def on_llm_end(self, response, *, run_id: UUID, **kw) -> None:
        start, node, chars = self._pending.pop(run_id, (time.time(), "?", 0))
        usage = None
        try:
            usage = response.generations[0][0].message.usage_metadata
        except (AttributeError, IndexError):
            pass
        self.calls.append(LLMCall(node, time.time() - start, chars,
                                  (usage or {}).get("input_tokens"), (usage or {}).get("output_tokens")))

    def on_llm_error(self, error: BaseException, *, run_id: UUID, **kw) -> None:
        start, node, chars = self._pending.pop(run_id, (time.time(), "?", 0))
        self.calls.append(LLMCall(node, time.time() - start, chars, error=type(error).__name__))

    def as_dicts(self) -> list[dict]:
        return [asdict(c) for c in self.calls]
