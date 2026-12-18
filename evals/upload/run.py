"""D10 第 9 步：上传表格小评测。跑 + 判分 + 报告在一个脚本里（题目只有二十几道，不需要拆开）。

和 evals/bird 的区别只在“库从哪来”：每个文件先用 ingest_file 入库，然后走和 BIRD 完全相同的
run_a0 + 严格 EX / 容差 EX 判分。题目里没有 evidence（真实用户上传表格时也不会有）。

**冻结规则：** questions.jsonl 和 data/ 必须先提交，再跑模型。脚本会把题目文件和数据文件的 sha256
写进结果的每一行，报告里也会打印，事后可以核对“跑的就是提交时的那一版”。

用法：
  uv run python evals/upload/make_data.py                         # 生成数据（已提交的话不用再跑）
  uv run python evals/upload/run.py --model fast --tag upload_a0_fast
  uv run python evals/upload/run.py --tag upload_a0_fast --score-only   # 只重新判分 / 出报告
  重新运行同一个 --tag 会跳过已完成的题；加 --retry-errors 重跑 Agent 出错（如中转 503）的题。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import tempfile
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from tablechat import db
from tablechat.agents import run_a0
from tablechat.config import ROOT, Flags
from tablechat.ingest import ingest_file
from tablechat.scoring import strict_match, tolerant_match

HERE = Path(__file__).parent
QUESTIONS = HERE / "questions.jsonl"
DATA = HERE / "data"
RESULTS = ROOT / "results"
ALL_ROWS = 10**7
TIMEOUT = 30.0


def load_questions(path: Path = QUESTIONS) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def fingerprint(questions_path: Path, files: list[str], data_dir: Path) -> dict:
    def sha(p: Path) -> str:
        return hashlib.sha256(p.read_bytes()).hexdigest()[:12]
    return {"questions": sha(questions_path), **{f: sha(data_dir / f) for f in sorted(files)}}


def done_ids(path: Path, retry_errors: bool) -> set[int]:
    if not path.exists():
        return set()
    out = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(line)
        except json.JSONDecodeError:
            continue  # 上次中断写了半行
        if retry_errors and (r.get("error") or not r.get("pred_sql")):
            continue  # Agent 出错，或者没给出 SQL（中转返回空内容等），都重跑
        out.add(r["question_id"])
    return out


def ingest_all(files: list[str], data_dir: Path, sessions_root: Path) -> dict[str, Path]:
    return {f: ingest_file(data_dir / f, sessions_root).db_path for f in sorted(files)}


# ─────────────────────────── 判分 ───────────────────────────
def score_one(db_path: Path, pred_sql: str | None, gold_sql: str) -> dict:
    gold = db.run_sql(db_path, gold_sql, timeout=TIMEOUT, max_rows=ALL_ROWS)
    if not gold.ok:
        raise RuntimeError(f"标准 SQL 执行失败（题目有问题，先修题）：{gold.error}\n{gold_sql}")
    if not pred_sql:
        return {"strict": False, "tolerant": False, "pred_error": "没有预测 SQL"}
    pred = db.run_sql(db_path, pred_sql, timeout=TIMEOUT, max_rows=ALL_ROWS)
    if not pred.ok:
        return {"strict": False, "tolerant": False, "pred_error": pred.error}
    return {"strict": strict_match(pred.rows, gold.rows), "tolerant": tolerant_match(pred.rows, gold.rows),
            "pred_error": None, "pred_preview": [list(r) for r in pred.rows[:5]],
            "gold_preview": [list(r) for r in gold.rows[:5]]}


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return 0.0, 0.0
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return c - h, c + h


def report(tag: str, recs: list[dict], fp: dict) -> str:
    n = len(recs)
    if n == 0:
        return f"# 上传表格小评测：{tag}\n\n还没有任何结果。\n"
    k = sum(r["strict"] for r in recs)
    kt = sum(r["tolerant"] for r in recs)
    lo, hi = wilson(k, n)
    calls = [len(r.get("llm_calls") or []) for r in recs]
    repaired = sum((r.get("extra") or {}).get("attempts", 1) > 1 for r in recs)
    lines = [
        f"# 上传表格小评测：{tag}", "",
        f"- 题目 / 数据指纹：{fp}",
        f"- 题数 n = {n}（自建小样本，置信区间很宽，不与 BIRD 数字直接比较）",
        f"- **严格 EX {k}/{n} = {k / n:.1%}**（Wilson 95% 区间 {lo:.1%} ~ {hi:.1%}）",
        f"- 容差 EX {kt}/{n} = {kt / n:.1%}（浮点求和的题，加法顺序不同会让末位不同，以容差为准）",
        f"- 平均模型调用 {sum(calls) / n:.2f} 次；修正循环被触发 {repaired} 题",
        f"- Agent 出错（超时 / 503 等）{sum(bool(r.get('error')) for r in recs)} 题", "",
    ]

    def bucket(title: str, key: str) -> None:
        g: dict[str, list[bool]] = defaultdict(list)
        for r in recs:
            g[r[key]].append(r["strict"])
        lines.append(f"## 按{title}\n\n| {title} | 严格 EX |\n|---|---|")
        for name in sorted(g):
            v = g[name]
            lines.append(f"| {name} | {sum(v)}/{len(v)} |")
        lines.append("")

    bucket("语言", "lang")
    bucket("难度", "difficulty")
    bucket("类别", "category")

    lines.append("## 错题（错误分类请人工填写到实验记录）\n")
    for r in recs:
        if r["strict"]:
            continue
        lines += [f"### #{r['question_id']} [{r['difficulty']}/{r['category']}] {r['question']}",
                  f"- 预测 SQL：`{(r.get('pred_sql') or '').strip()}`",
                  f"- 标准 SQL：`{r['gold_sql']}`"]
        if r.get("pred_error"):
            lines.append(f"- 预测执行出错：{r['pred_error']}")
        else:
            lines.append(f"- 预测前 5 行：{r.get('pred_preview')}  标准前 5 行：{r.get('gold_preview')}")
        if r.get("note"):
            lines.append(f"- 出题备注：{r['note']}")
        lines.append("")
    return "\n".join(lines)


# ─────────────────────────── 主流程 ───────────────────────────
def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="fast", choices=["main", "fast"])
    ap.add_argument("--flags", default="", help="功能开关，默认与 BIRD 评测相同（add_limit=0）")
    ap.add_argument("--tag", required=True)
    ap.add_argument("--ids", help="只跑指定题号，逗号分隔（调试用；正式结果必须跑全部）")
    ap.add_argument("--retry-errors", action="store_true")
    ap.add_argument("--score-only", action="store_true")
    a = ap.parse_args()
    flags = Flags.parse(a.flags)

    qs = load_questions()
    files = sorted({q["file"] for q in qs})
    fp = fingerprint(QUESTIONS, files, DATA)  # 指纹始终覆盖全部题目和全部数据文件
    tag = a.tag
    if a.ids:
        wanted = {int(x) for x in a.ids.split(",")}
        qs = [q for q in qs if q["question_id"] in wanted]
        tag = f"{a.tag}_debug"  # 调试结果单独存放，不会混进正式结果
        print(f"⚠ 指定了 --ids，结果写到 {tag}，不算正式结果")
    out = RESULTS / f"{tag}.jsonl"
    if a.score_only and not out.exists():
        raise SystemExit(f"找不到结果文件 {out}，先不加 --score-only 跑一遍")
    out.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="upload_eval_") as tmp:
        dbs = ingest_all(files, DATA, Path(tmp))

        if not a.score_only:
            todo = [q for q in qs if q["question_id"] not in done_ids(out, a.retry_errors)]
            print(f"[{tag}] model={a.model} flags={flags.short()} 指纹={fp}")
            print(f"[{tag}] 共 {len(qs)} 题，本次运行 {len(todo)}")
            t0 = time.time()
            for i, q in enumerate(todo, 1):
                res = run_a0(q["question"], "", dbs[q["file"]], llm_kind=a.model, flags=flags)
                rec = {**q, "gold_sql": q["sql"], "tag": tag, "model": a.model, "flags": flags.to_dict(),
                       "fingerprint": fp, "time": datetime.now().isoformat(timespec="seconds"), **res.to_dict()}
                rec.pop("sql")
                with out.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                status = "ERR " + res.error[:40] if res.error else ("无SQL" if not res.pred_sql else "ok")
                print(f"  [{i}/{len(todo)}] #{q['question_id']:<3}{res.seconds:6.1f}s "
                      f"{len(res.llm_calls)}次调用  {status}", flush=True)
            print(f"运行完成，用时 {(time.time() - t0) / 60:.1f} 分钟")

        # 判分：同一题以最后一条记录为准（--retry-errors 会追加新记录）
        last: dict[int, dict] = {}
        for line in out.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            last[r["question_id"]] = r
        ids = {q["question_id"] for q in qs}
        recs = [last[i] for i in sorted(last) if i in ids]
        if len(recs) < len(qs):
            print(f"⚠ 还有 {len(qs) - len(recs)} 题没有结果，报告只包含已完成的题")
        stale = {json.dumps(r.get("fingerprint"), sort_keys=True) for r in recs} - {json.dumps(fp, sort_keys=True)}
        if stale:
            print(f"⚠ 有结果是在不同版本的题目/数据上跑的：{stale}（题目冻结后不应出现）")
        for r in recs:
            r.update(score_one(dbs[r["file"]], r.get("pred_sql"), r["gold_sql"]))

    scored = RESULTS / f"{tag}.scored.jsonl"
    scored.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in recs) + "\n", encoding="utf-8")
    text = report(tag, recs, fp)
    (RESULTS / f"{tag}.report.md").write_text(text, encoding="utf-8")
    print("\n" + text.split("## 按语言")[0])
    print(f"完整报告：{RESULTS / f'{tag}.report.md'}")
    print("分布：", dict(Counter((r["lang"], r["strict"]) for r in recs)))


if __name__ == "__main__":
    main()
