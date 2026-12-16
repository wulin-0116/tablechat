"""D10 第 8 步：生成一份调试用的“真实风格”Excel，用来手动试 ask.py --file。

只用于调试，不计分。第 9 步的小评测要用另外的数据，不能和这份重复。

用法：
  uv run python scripts/make_demo_upload.py              # 生成 data/demo/shop_demo.xlsx
  uv run python scripts/ask.py --file data/demo/shop_demo.xlsx --agent a0 --model fast --show-schema
"""

from __future__ import annotations

import datetime as dt
import random

import openpyxl

from tablechat.config import DATA_DIR

OUT = DATA_DIR / "demo" / "shop_demo.xlsx"  # data/ 在 .gitignore 里，生成物不进仓库

CITIES = ["北京市", "上海市", "广州市", "深圳市", "杭州市"]
CATEGORIES = ["家电", "数码", "服饰", "食品"]
LEVELS = ["普通", "银卡", "金卡"]


def main() -> None:
    rng = random.Random(20261216)  # 固定种子，每次生成的数据一样
    wb = openpyxl.Workbook()

    ws = wb.active
    ws.title = "客户"
    ws.append(["客户编号", "姓名", "所在城市", "会员等级", "注册日期"])
    for i in range(1, 41):
        ws.append([f"{i:05d}", f"客户{i}", rng.choice(CITIES), rng.choice(LEVELS),
                   dt.date(2023, 1, 1) + dt.timedelta(days=rng.randrange(500))])

    ws = wb.create_sheet("订单明细")
    ws.append(["订单号", "客户编号", "下单时间", "商品类目", "数量", "金额（元）", "折扣率", "备注"])
    for i in range(1, 301):
        day = dt.datetime(2024, 1, 1, 9) + dt.timedelta(days=rng.randrange(182), minutes=rng.randrange(600))
        amount = round(rng.uniform(20, 5000), 2)
        row = [f"SO{i:04d}", f"{rng.randint(1, 40):05d}",
               day if i % 3 else day.strftime("%Y/%m/%d %H:%M"),  # 三分之一写成文本日期
               rng.choice(CATEGORIES), rng.randint(1, 5),
               amount if i % 4 else f"{amount:,.2f}",          # 四分之一写成带千分位的文本
               rng.choice([0, 0.05, 0.1, 0.2]),
               rng.choice(["", "", "", "加急", "赠品", "-"])]
        ws.append(row)
    for r in range(2, ws.max_row + 1):
        ws.cell(row=r, column=7).number_format = "0%"  # 折扣率显示为百分比

    OUT.parent.mkdir(parents=True, exist_ok=True)
    wb.save(OUT)
    print(f"已生成 {OUT}")


if __name__ == "__main__":
    main()
