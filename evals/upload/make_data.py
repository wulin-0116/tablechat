"""D10 第 9 步：生成上传评测用的中文数据（固定种子，可复现）。

和调试用的 scripts/make_demo_upload.py 刻意不同：不同的业务（连锁零售 + 人事），不同的列名、
不同的脏数据形态，第 8 步调试时问过的问题在这里没有直接对应。

生成两个文件到 evals/upload/data/（文件很小，提交进仓库，题目冻结时连同数据一起冻结）：

  retail_2024h1.xlsx   三个 sheet
    门店      8 家门店；门店编码带前导零；城市写全称（北京市）
    销售流水   2024-01 ~ 2024-06 的单据；日期大部分是日期单元格，部分写成 2024/3/5、2024年3月5日；
              约 1/5 的销售额写成带 ¥ 和千分位的文本；是否退货 是/否；会员卡号大部分为空
    月度目标   门店 × 月份；月份是文本 "2024-01"（不是日期，join 时要用 strftime 对齐）

  staff.csv            GBK 编码（Windows 中文 Excel 另存为 CSV 的默认编码）
    工号带前导零；入职日期写成 2019/3/1；离职日期大部分为空；月薪带千分位；
    绩效达成率是百分数；城市写简称（北京）；直属上级工号（可以自连接）

用法：
  uv run python evals/upload/make_data.py
"""

from __future__ import annotations

import datetime as dt
import random
from pathlib import Path

import openpyxl

OUT = Path(__file__).parent / "data"
SEED = 20261217

STORES = [
    # 编码, 名称, 城市, 区域, 开业日期, 面积
    ("0101", "朝阳大悦城店", "北京市", "华北", dt.date(2018, 5, 1), 420),
    ("0102", "中关村店", "北京市", "华北", dt.date(2020, 9, 18), 260),
    ("0201", "徐家汇店", "上海市", "华东", dt.date(2017, 11, 11), 510),
    ("0202", "陆家嘴店", "上海市", "华东", dt.date(2021, 3, 8), 300),
    ("0203", "杭州西湖店", "杭州市", "华东", dt.date(2022, 6, 1), 230),
    ("0301", "天河城店", "广州市", "华南", dt.date(2019, 1, 26), 380),
    ("0302", "深圳福田店", "深圳市", "华南", dt.date(2023, 4, 15), 340),
    ("0401", "春熙路店", "成都市", "西南", dt.date(2020, 12, 12), 450),
]
# 门店的销售规模系数：让各店销售额拉开差距，避免排名题出现并列
STORE_WEIGHT = {"0101": 1.3, "0102": 0.8, "0201": 1.5, "0202": 1.0, "0203": 0.6,
                "0301": 1.1, "0302": 0.9, "0401": 1.2}

PRODUCTS = {
    "饮料": [("矿泉水550ml", 2.0), ("无糖茶500ml", 4.5), ("鲜榨橙汁", 12.8), ("拿铁咖啡", 15.0)],
    "零食": [("薯片", 8.5), ("坚果礼盒", 69.0), ("巧克力", 22.0), ("牛肉干", 35.0)],
    "日用品": [("抽纸10包", 29.9), ("洗衣液2kg", 45.0), ("牙膏", 16.5), ("电动牙刷", 199.0)],
    "生鲜": [("进口车厘子", 89.0), ("有机蔬菜包", 25.0), ("鲜牛奶1L", 13.5), ("三文鱼刺身", 78.0)],
}

DEPTS = ["销售部", "技术部", "财务部", "人力资源部", "运营部"]
LEVEL_SALARY = {"P4": 9000, "P5": 13000, "P6": 18000, "P7": 26000, "P8": 36000}
SURNAMES = "王李张刘陈杨黄赵吴周徐孙马朱胡郭何高林罗"
GIVEN = "伟芳娜敏静丽强磊军洋勇艳杰娟涛明超秀霞平刚桂英华建国志红"


def _date_text(d: dt.date, style: int):
    """销售日期的三种写法：0 = 日期单元格，1 = 2024/3/5，2 = 2024年3月5日。"""
    if style == 0:
        return d
    if style == 1:
        return f"{d.year}/{d.month}/{d.day}"
    return f"{d.year}年{d.month}月{d.day}日"


def make_retail(rng: random.Random) -> Path:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "门店"
    ws.append(["门店编码", "门店名称", "城市", "区域", "开业日期", "营业面积（㎡）"])
    for s in STORES:
        ws.append(list(s))

    ws = wb.create_sheet("销售流水")
    ws.append(["单据号", "门店编码", "销售日期", "品类", "商品名称", "数量", "单价", "销售额", "是否退货", "会员卡号"])
    start = dt.date(2024, 1, 1)
    n = 0
    actual: dict[tuple[str, int], float] = {}  # (门店, 月) → 未退货销售额，用来定目标
    for day in range(182):  # 2024-01-01 ~ 2024-06-30
        d = start + dt.timedelta(days=day)
        season = 1.0 + 0.08 * (d.month - 1)  # 逐月上涨，但每月波动不同（见下面的随机项）
        for code, *_ in STORES:
            k = rng.choices([0, 1, 2], weights=[3, 4, 3])[0]
            if rng.random() < STORE_WEIGHT[code] * season - 0.5:
                k += 1
            for _ in range(k):
                n += 1
                cat = rng.choice(list(PRODUCTS))
                name, price = rng.choice(PRODUCTS[cat])
                qty = rng.choices([1, 2, 3, 4, 6], weights=[40, 25, 15, 10, 10])[0]
                amount = round(qty * price, 2)
                ret = "是" if rng.random() < 0.06 else "否"
                if ret == "否":
                    actual[(code, d.month)] = actual.get((code, d.month), 0) + amount
                member = f"M{rng.randint(1, 300):05d}" if rng.random() < 0.3 else None
                style = rng.choices([0, 1, 2], weights=[7, 2, 1])[0]
                amt_cell = f"¥{amount:,.2f}" if rng.random() < 0.2 else amount
                ws.append([f"XS2024{n:06d}", code, _date_text(d, style), cat, name, qty, price,
                           amt_cell, ret, member])

    ws = wb.create_sheet("月度目标")
    ws.append(["门店编码", "月份", "目标销售额"])
    for code, *_ in STORES:
        for m in range(1, 7):
            # 目标在实际水平上下浮动（×0.8 ~ ×1.2，取整到百），让“是否达标”有达标也有未达标
            ws.append([code, f"2024-{m:02d}", int(round(actual[(code, m)] * rng.uniform(0.8, 1.2), -2))])

    OUT.mkdir(parents=True, exist_ok=True)
    p = OUT / "retail_2024h1.xlsx"
    wb.save(p)
    return p


def make_staff(rng: random.Random) -> Path:
    rows = []
    used_names = set()
    for i in range(1, 61):
        while True:
            name = rng.choice(SURNAMES) + rng.choice(GIVEN) + (rng.choice(GIVEN) if rng.random() < 0.6 else "")
            if name not in used_names:
                used_names.add(name)
                break
        dept = DEPTS[(i - 1) % len(DEPTS)] if i <= 10 else rng.choice(DEPTS)
        level = "P8" if i <= 5 else ("P7" if i <= 10 else rng.choices(["P4", "P5", "P6", "P7"], [3, 4, 3, 1])[0])
        hire = dt.date(2016, 1, 1) + dt.timedelta(days=rng.randrange(365 * 8 + 300))
        salary = int(round(LEVEL_SALARY[level] * rng.uniform(0.85, 1.3), -2))
        perf = rng.choice([72, 80, 85, 88, 90, 92, 95, 98, 100, 105, 110, 120])
        leave = None
        if rng.random() < 0.2:
            leave = hire + dt.timedelta(days=rng.randrange(200, 1500))
            if leave > dt.date(2024, 11, 30):
                leave = None
        city = rng.choice(["北京", "上海", "深圳"])
        rows.append([i, name, dept, level, hire, leave, salary, perf, city])

    # 直属上级：1-5 号（P8）各管一个部门，无上级；6-10 号（P7）上级是本部门的 P8；其余挂在本部门 6-10 号下
    head_of = {r[2]: r[0] for r in rows[:5]}
    lead_of = {r[2]: r[0] for r in rows[5:10]}
    lines = [["工号", "姓名", "部门", "职级", "入职日期", "离职日期", "月薪", "绩效达成率", "城市", "直属上级工号"]]
    for i, name, dept, level, hire, leave, salary, perf, city in rows:
        boss = None if i <= 5 else (head_of[dept] if i <= 10 else lead_of[dept])
        lines.append([
            f"{i:06d}", name, dept, level,
            f"{hire.year}/{hire.month}/{hire.day}",
            f"{leave.year}/{leave.month}/{leave.day}" if leave else "",
            f"{salary:,}", f"{perf}%", city,
            f"{boss:06d}" if boss else "",
        ])
    p = OUT / "staff.csv"
    p.write_bytes(("\r\n".join(",".join(f'"{v}"' if "," in v else v for v in r) for r in lines) + "\r\n")
                  .encode("gbk"))
    return p


def main() -> None:
    rng = random.Random(SEED)
    for p in (make_retail(rng), make_staff(rng)):
        print(f"已生成 {p}")


if __name__ == "__main__":
    main()
