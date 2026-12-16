"""批量运行 Agent，逐题写入 results/<tag>.jsonl，可中断续跑。只负责“跑”，不判分（判分见 score.py）。

用法：
  uv run python evals/bird/run.py --agent r0 --model main --split smoke --tag r0_main_smoke
  uv run python evals/bird/run.py --agent a0 --model fast --split dev --tag a0_fast_dev
  uv run python evals/bird/run.py --agent a0 --flags col_desc=0 ... # 换一组功能开关（消融）
  uv run python evals/bird/run.py ... --workers 2      # 并发（中转接口并发容易超时，默认串行）
  重新运行同一个 --tag 会跳过已完成的题，只跑剩下的。
  加 --retry-errors：出错（如中转 503）的题也重跑。
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from tablechat import db
from tablechat.agents import AGENTS
from tablechat.bird import load_questions
from tablechat.config import ROOT, Flags

SPLITS = Path(__file__).parent / "splits"
RESULTS = ROOT / "results"


def load_split(name: str) -> list[int]:
    if name == "all":
        return [q.question_id for q in load_questions()]
    p = SPLITS / f"{name}_ids.json"
    if not p.exists():
        sys.exit(f"{p} 不存在，先运行 evals/bird/split.py")
    return json.loads(p.read_text(encoding="utf-8"))


def done_ids(path: Path, retry_errors: bool = False) -> set[int]:
    if not path.exists():
        return set()
    out = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(line)
            if retry_errors and r.get("error"):
                continue  # 上次 Agent 出错（503、超时等）的题，这次重跑；score.py 以最后一条记录为准
            out.add(r["question_id"])
        except (json.JSONDecodeError, KeyError):
            pass  # 上次中断时写了半行，忽略，这题会重跑
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--agent", default="r0", choices=sorted(AGENTS))
    ap.add_argument("--model", default="main", choices=["main", "fast"])
    ap.add_argument("--split", default="dev", choices=["smoke", "dev", "test", "all"])
    ap.add_argument("--limit", type=int, help="只跑前 N 题（按题号排序）")
    ap.add_argument("--ids", help="只跑指定题号，逗号分隔，如 0,5,9")
    ap.add_argument("--no-evidence", action="store_true", help="不给 evidence（E-none 设定）")
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--retry-errors", action="store_true", help="重跑上次 Agent 出错的题（如 503）")
    ap.add_argument("--flags", default="", help="功能开关，如 col_desc=0,samples=0（只对 a0 有效）")
    ap.add_argument("--tag", required=True, help="结果文件名，如 r0_main_dev10")
    a = ap.parse_args()
    flags = Flags.parse(a.flags)

    by_id = {q.question_id: q for q in load_questions()}
    ids = [int(x) for x in a.ids.split(",")] if a.ids else load_split(a.split)
    ids = ids[: a.limit] if a.limit else ids
    out = RESULTS / f"{a.tag}.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    todo = [i for i in ids if i not in done_ids(out, a.retry_errors)]
    print(f"[{a.tag}] agent={a.agent} model={a.model} flags={flags.short()}")
    print(f"[{a.tag}] 共 {len(ids)} 题，已完成 {len(ids) - len(todo)}，本次运行 {len(todo)}")

    agent = AGENTS[a.agent]
    lock = threading.Lock()
    t0, finished = time.time(), 0

    def one(qid: int) -> None:
        nonlocal finished
        q = by_id[qid]
        res = agent(q.question, "" if a.no_evidence else q.evidence,
                    db.bird_db_path(q.db_id), llm_kind=a.model, flags=flags)
        rec = {"question_id": qid, "db_id": q.db_id, "tag": a.tag, "agent": a.agent,
               "model": a.model, "evidence": not a.no_evidence, "flags": flags.to_dict(),
               "time": datetime.now().isoformat(timespec="seconds"), **res.to_dict()}
        with lock:  # 每题完成立即追加一行，中途中断也不丢已完成的结果
            with out.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            finished += 1
            eta = (time.time() - t0) / finished * (len(todo) - finished) / max(a.workers, 1)
            status = "ERR " + res.error[:40] if res.error else ("无SQL" if not res.pred_sql else "ok")
            print(f"  [{finished}/{len(todo)}] #{qid:<4}{q.db_id:<24}{res.seconds:6.1f}s "
                  f"{len(res.llm_calls)}次调用  {status}   剩余约 {eta / 60:.0f} 分钟", flush=True)

    if a.workers > 1:
        with ThreadPoolExecutor(a.workers) as ex:
            list(ex.map(one, todo))
    else:
        for qid in todo:
            one(qid)
    print(f"完成，用时 {(time.time() - t0) / 60:.1f} 分钟。下一步：uv run python evals/bird/score.py {a.tag}")


if __name__ == "__main__":
    main()
