"""D10 第 9 步：把 UCI Online Retail 改造成中文 Excel，作为上传评测的第三个文件。

原始数据：Chen, D. (2015). Online Retail [Dataset]. UCI Machine Learning Repository.
https://doi.org/10.24432/C5BW33 ，许可证 CC BY 4.0（允许修改和再分发，需注明出处并说明改动）。
改动清单见 evals/upload/data/NOTICE.md。

为什么用真实数据：分布和脏数据（取消单、负数量、0 单价、缺客户号、非数字商品码）不是我们设计的，
出题时没法“迁就”Agent，题目更接近真实难度。

输入：data/raw/Online Retail.xlsx（自己从 UCI 下载，22.6 MB，不进仓库）
输出：evals/upload/data/uci_retail_2011q1.xlsx（进仓库）
  交易明细   2011 年第一季度、按发票随机抽 25%（整张发票保留，不拆行）
             列名中文化；国家名译成中文；约 30% 的开票时间写成文本（两种写法）；约 15% 的单价写成 "£2.55"
  商品目录   商品编码 → 商品描述（英文原文；同一编码有多种写法时取出现最多的那个）
             交易明细里不再有描述，问商品名称必须 join

用法：
  uv run python evals/upload/make_uci.py
"""

from __future__ import annotations

import random
import sys
from pathlib import Path

import openpyxl
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data" / "raw" / "Online Retail.xlsx"
OUT = Path(__file__).parent / "data" / "uci_retail_2011q1.xlsx"
SEED = 20261217
INVOICE_FRACTION = 0.25

COUNTRY_CN = {
    "United Kingdom": "英国", "Germany": "德国", "France": "法国", "EIRE": "爱尔兰", "Spain": "西班牙",
    "Netherlands": "荷兰", "Belgium": "比利时", "Australia": "澳大利亚", "Switzerland": "瑞士",
    "Portugal": "葡萄牙", "Finland": "芬兰", "Channel Islands": "海峡群岛", "Cyprus": "塞浦路斯",
    "Italy": "意大利", "Japan": "日本", "Sweden": "瑞典", "Poland": "波兰", "Norway": "挪威",
    "Hong Kong": "中国香港", "Singapore": "新加坡", "Greece": "希腊", "Lebanon": "黎巴嫩",
    "Austria": "奥地利", "Denmark": "丹麦", "Israel": "以色列", "United Arab Emirates": "阿联酋",
    "Iceland": "冰岛", "Czech Republic": "捷克", "Saudi Arabia": "沙特阿拉伯", "Canada": "加拿大",
    "Bahrain": "巴林", "USA": "美国", "Brazil": "巴西", "Lithuania": "立陶宛", "Malta": "马耳他",
    "RSA": "南非", "European Community": "欧洲共同体", "Unspecified": "未指明",
}


def load_raw() -> pd.DataFrame:
    if not RAW.exists():
        sys.exit(f"找不到 {RAW}。请从 https://archive.ics.uci.edu/dataset/352/online+retail 下载后放到 data/raw/")
    df = pd.read_excel(RAW, dtype={"InvoiceNo": str, "StockCode": str})
    df = df[(df.InvoiceDate >= "2011-01-01") & (df.InvoiceDate < "2011-04-01")].copy()
    rng = random.Random(SEED)
    invoices = sorted(df.InvoiceNo.unique())
    keep = set(rng.sample(invoices, round(len(invoices) * INVOICE_FRACTION)))
    df = df[df.InvoiceNo.isin(keep)].sort_values(["InvoiceDate", "InvoiceNo"], kind="stable")
    missing = sorted(set(df.Country) - set(COUNTRY_CN))
    if missing:
        sys.exit(f"国家对照表缺少：{missing}")
    return df


def _time_cell(t: pd.Timestamp, style: int):
    if style == 0:
        return t.to_pydatetime()  # 日期时间单元格
    if style == 1:
        return f"{t.year}/{t.month}/{t.day} {t.hour}:{t.minute:02d}"
    return f"{t.year}年{t.month}月{t.day}日 {t.hour:02d}:{t.minute:02d}"


def main() -> None:
    df = load_raw()
    rng = random.Random(SEED + 1)
    wb = openpyxl.Workbook()

    ws = wb.active
    ws.title = "交易明细"
    ws.append(["发票号", "商品编码", "数量", "开票时间", "单价（英镑）", "客户编号", "国家"])
    for r in df.itertuples(index=False):
        style = rng.choices([0, 1, 2], weights=[7, 2, 1])[0]
        price = float(r.UnitPrice)
        price_cell = f"£{price:,.2f}" if rng.random() < 0.15 else price
        cust = None if pd.isna(r.CustomerID) else int(r.CustomerID)
        ws.append([r.InvoiceNo, r.StockCode, int(r.Quantity), _time_cell(r.InvoiceDate, style),
                   price_cell, cust, COUNTRY_CN[r.Country]])

    ws = wb.create_sheet("商品目录")
    ws.append(["商品编码", "商品描述"])
    desc = (df.dropna(subset=["Description"]).groupby("StockCode").Description
            .agg(lambda s: s.str.strip().value_counts().index[0]))
    for code in sorted(df.StockCode.unique()):
        ws.append([code, desc.get(code)])

    OUT.parent.mkdir(parents=True, exist_ok=True)
    wb.save(OUT)
    print(f"已生成 {OUT}：交易明细 {len(df)} 行，{df.InvoiceNo.nunique()} 张发票；商品目录 {df.StockCode.nunique()} 个")


if __name__ == "__main__":
    main()
