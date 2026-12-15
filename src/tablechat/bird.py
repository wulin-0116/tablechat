"""BIRD mini-dev 题目加载。"""

from __future__ import annotations

import json
from dataclasses import dataclass

from tablechat.config import BIRD_QUESTIONS


@dataclass(frozen=True)
class BirdQuestion:
    question_id: int
    db_id: str
    question: str
    evidence: str  # 外部知识提示；2026 版有 135 题为空
    sql: str  # 标准 SQL（只用于评测，绝不能给模型看）
    difficulty: str


def load_questions() -> list[BirdQuestion]:
    if not BIRD_QUESTIONS.exists():
        raise FileNotFoundError(f"{BIRD_QUESTIONS} 不存在，先运行 scripts/download_bird.py")
    out = []
    with BIRD_QUESTIONS.open(encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            out.append(BirdQuestion(r["question_id"], r["db_id"], r["question"],
                                    r.get("evidence", "") or "", r["SQL"], r["difficulty"]))
    return out


def get_question(qid: int) -> BirdQuestion:
    for q in load_questions():
        if q.question_id == qid:
            return q
    raise KeyError(f"没有 question_id={qid}")
