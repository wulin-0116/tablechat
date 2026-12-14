"""下载 BIRD mini-dev（SQLite 版）：2026 修订版题目 + 数据库文件。

只用标准库，Windows / Linux 通用。
- 题目：Hugging Face birdsql/bird_mini_dev 的 data/mini_dev_sqlite.jsonl（2026-10 修订版），
  官网连不上时自动改用 hf-mirror.com 镜像。
- 数据库：官方阿里云 OSS 上的 minidev.zip（约 800MB，国内下载快）。
  压缩包里还有约 2GB 的 MySQL/PostgreSQL 导出文件，我们只解压 SQLite 库和列说明。

用法：uv run python scripts/download_bird.py
结果：data/bird/mini_dev_sqlite.jsonl
      data/bird/dev_databases/<db_id>/<db_id>.sqlite
      data/bird/dev_databases/<db_id>/database_description/*.csv
"""

from __future__ import annotations

import hashlib
import shutil
import sys
import time
import urllib.request
import zipfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "bird"

JSONL_URLS = [
    "https://huggingface.co/datasets/birdsql/bird_mini_dev/resolve/main/data/mini_dev_sqlite.jsonl",
    "https://hf-mirror.com/datasets/birdsql/bird_mini_dev/resolve/main/data/mini_dev_sqlite.jsonl",
]
ZIP_URL = "https://bird-bench.oss-cn-beijing.aliyuncs.com/minidev.zip"
ZIP_PREFIX = "minidev/MINIDEV/dev_databases/"


def download(url: str, dest: Path, timeout: int = 60) -> None:
    """下载到 dest；如果存在未完成的 .part 文件，就用 Range 断点续传。"""
    part = dest.with_suffix(dest.suffix + ".part")
    have = part.stat().st_size if part.exists() else 0
    req = urllib.request.Request(url, headers={"User-Agent": "tablechat/0.1"})
    if have:
        req.add_header("Range", f"bytes={have}-")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        if have and resp.status != 206:  # 服务器不支持续传，从头下
            have = 0
        total = int(resp.headers.get("Content-Length", 0)) + have
        mode = "ab" if have else "wb"
        done, last = have, 0.0
        with open(part, mode) as f:
            while chunk := resp.read(1 << 20):
                f.write(chunk)
                done += len(chunk)
                if total and time.time() - last > 2:
                    print(f"\r  {done / 2**20:7.1f} / {total / 2**20:.1f} MB", end="", flush=True)
                    last = time.time()
    print()
    part.replace(dest)


def get_questions() -> None:
    dest = OUT / "mini_dev_sqlite.jsonl"
    if dest.exists():
        print(f"[跳过] 已存在 {dest.relative_to(ROOT)}")
        return
    for url in JSONL_URLS:
        try:
            print(f"[下载题目] {url}")
            download(url, dest, timeout=30)
            break
        except Exception as e:  # noqa: BLE001
            print(f"  失败：{e!r}，尝试下一个地址")
    else:
        sys.exit("题目下载失败：两个地址都不可用。可以手动下载上面的链接，放到 data/bird/ 下。")

    sha = hashlib.sha256(dest.read_bytes()).hexdigest()
    n = sum(1 for _ in dest.open(encoding="utf-8"))
    (OUT / "SOURCE.txt").write_text(
        f"birdsql/bird_mini_dev data/mini_dev_sqlite.jsonl\n"
        f"downloaded: {date.today()}\nrows: {n}\nsha256: {sha}\n"
        f"license: CC BY-SA 4.0\n",
        encoding="utf-8",
    )
    print(f"  共 {n} 题，sha256 已记录到 data/bird/SOURCE.txt")


def get_databases() -> None:
    db_dir = OUT / "dev_databases"
    if db_dir.exists() and len(list(db_dir.glob("*/*.sqlite"))) == 11:
        print("[跳过] 11 个数据库已存在")
        return
    zpath = OUT / "minidev.zip"
    if not zpath.exists():
        print(f"[下载数据库] {ZIP_URL}（约 800MB）")
        download(ZIP_URL, zpath, timeout=120)

    print("[解压] 只解压 SQLite 库和列说明 ...")
    with zipfile.ZipFile(zpath) as z:
        members = [n for n in z.namelist() if n.startswith(ZIP_PREFIX) and not n.endswith("/")]
        for name in members:
            target = db_dir / name[len(ZIP_PREFIX):]
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(name) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst, 1 << 20)
    n = len(list(db_dir.glob("*/*.sqlite")))
    print(f"  解压完成：{n} 个数据库")
    if n == 11:
        zpath.unlink()  # 省 800MB 空间；想保留就注释掉这行
        print("  已删除 minidev.zip")


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    get_questions()
    get_databases()
    print("完成。下一步：uv run python scripts/check_gold.py")
