# TableChat：NL2SQL 查询 Agent 与评测体系

用固定工作流（LangGraph StateGraph）替代 ReAct 实现自然语言转 SQL，配套一套与 BIRD 官方对拍过的评测框架，并通过对照实验定位准确率差异的真实来源。

> 本项目的重点是**实验设计与工程判断**，不是功能数量。所有数字都在本机真实模型上跑出，未做美化；没有显著性支持的"提升"不写进结论，负面结果同样记录（见 `docs/实验记录.md`）。

---

## 主要结果

### 三种架构在 BIRD mini-dev 100 题上的对比（快模型，带 evidence）

| 配置 | 严格 EX | 平均模型调用 |
|---|---|---|
| R0（LangGraph 官方教程的 ReAct） | 52/100 | 4.8 |
| R0+（R0 流程不变，仅加输出约束） | 85/100 | 4.9 |
| **A0（固定工作流）** | **91/100** | **1.0** |

**McNemar 精确检验：** R0 vs R0+ 为 p = 1.0×10⁻⁸（极显著）；R0+ vs A0 为 p = 0.18（不显著）。

核心发现：ReAct 得分低**不是因为模型不会做**，而是因为它把 SQL 当中间步骤、最终答案写在自然语言里，而 EX 只评最后一条 SQL 的结果集。加上输出约束后同一流程从 52% 提升到 85%。固定工作流相对 ReAct 的**准确率优势在 100 题上不显著**——选择它的真实理由是**成本**：1 次调用 vs 4.9 次。

这是初版实验没有得出的结论：最初只有 R0 与 A0 两组，只能得出"我写的流程比教程好"。增设 R0+ 对照组后，差距被拆成"提示词效应"和"流程效应"两段，结论随之修正。

### 其他实验

| 实验 | 结果 |
|---|---|
| 方差基线（dev100 同配置重跑 3 次） | 91 / 91 / 89 → **±2 个百分点属正常波动**，用于约束后续所有结论 |
| 安全护栏（81 条用例，不调模型） | 拦截 40/40 = 100%，误拦 0/41 = 0%；对 BIRD EX 零影响 |
| 执行反馈修正（故障注入 30 题） | EX 4/30 → 25/30；**挽回率 80.8%、改错率 0%**（McNemar p = 9.5×10⁻⁷）；无故障时零触发、零额外调用 |
| 判分对拍 | 与 BIRD 官方 `evaluation_ex.py` 在同样 100 题上逐题一致，0 处差异 |
| 上传场景（自建 44 题） | 严格 EX 44/44；方差基线 ±1 题；列说明消融**未测出效果**（见 E008） |

---

## 架构

```
load_schema → generate → guard → execute
                 ↑                   │
                 └──── repair ←──────┘   （出错时带真实报错与历史尝试重写）
```

- **State 用显式字段**（question / evidence / schema_text / sql / result / error / attempts / history / stop_reason），不是消息列表。每个节点读什么、写什么一目了然，评测时直接从最终 State 取 `sql` / `attempts`。
- **运行时参数走 config**（`db_path` / 模型 / 功能开关），不放进 State：State 是"这道题的数据"，config 是"这次运行的设置"。
- **修正循环有四种停止条件**：成功、次数上限、重复 SQL 检测（忽略大小写空白）、重写时未给出 SQL。修正后的 SQL 需重新过护栏。

### 安全：双层纵深防御

| 层 | 实现 | 挡什么 |
|---|---|---|
| 第一层 `guard.py`（解析层） | sqlglot 解析 SQL：单语句、整棵语法树禁 DML/DDL/ATTACH/PRAGMA、禁危险函数（`load_extension`/`readfile`/`writefile`/`pragma_*`）、产品模式自动补 LIMIT | 语义层面的违规 |
| 第二层 `db.py`（执行层） | SQLite 只读连接（`mode=ro`）+ `set_authorizer` 白名单（仅放行 SELECT/READ/FUNCTION/RECURSIVE） | 解析器没见过的语法 |

两层互相独立：解析层可能被新语法绕过，授权器不理解 SQL 语义、只认操作码。

安全用例里特意包含易误伤的**正常**写法：`SELECT delete_flag FROM members`、`WHERE name LIKE '%DROP TABLE%'`、`WHERE note = 'a;b'`、`SELECT 1 /* ; DROP TABLE t */`——用正则实现的护栏会把这些全部误杀。

已知边界（如实记录）：`--execute` 显示 REINDEX、EXPLAIN 在只读连接上仍可执行（4/40 未被数据库层拒绝），所以**第二道防线有边界，第一道不能省**。

---

## 上传 CSV / Excel

上传的表格被规范化成**与 BIRD 相同的库格式**（SQLite + 列说明文件），因此 Agent、护栏、评测框架**无需为上传场景做任何改动**：

```
sessions/<uuid>/
  data.sqlite
  database_description/<表名>.csv     ← 与 BIRD 同格式，describe_schema 自动读取
```

```bash
# 生成一份带脏数据的示例表（data/ 不入库，需自行生成）
uv run python scripts/make_demo_upload.py
# 入库并提问（只支持 A0）
uv run python scripts/ask.py --file data/demo/shop_demo.xlsx --agent a0 --model fast "各城市的总销售额是多少？"
# 查看模型拿到的表结构
uv run python scripts/ask.py --file sales.xlsx --agent a0 --show-schema
# 复用上次入库结果，不重复入库
uv run python scripts/ask.py --session <uuid> --agent a0 --model fast "..."
```

入库时做的处理：

| 环节 | 处理 |
|---|---|
| 编码 | CSV 依次尝试 UTF-8（含 BOM）、GB18030；识别不出直接拒绝，不静默用 `errors="ignore"` |
| Excel | 用 openpyxl 逐格按**显示含义**转文本。百分比格式单元格读成 `12.5%` 而非 `0.125`，与同数据另存为 CSV 的结果一致 |
| 列名 | 保留中文，只清洗会出问题的：引号分号、空白换行、空列名、纯数字列名（`2024` → `col_2024`，否则模型漏引号会当成常数）、大小写不敏感去重 |
| 表名 | 额外处理 Windows 非法文件名字符与保留名（`CON`）、`sqlite` 前缀（`db.list_tables` 的 `NOT LIKE 'sqlite_%'` 会把 `sqliteX` 隐藏） |
| 类型推断 | 95% 阈值；千分位、货币符号、百分数（存 `12.5` 并注明单位）、多种日期写法统一为 ISO；带前导零或 ≥11 位的纯数字整列保持文本（工号、手机号） |
| 安全 | 写连接只在入库时存在，用完即关；查询仍走只读连接 + 授权器，有测试证明上传库同样无法写入 |

**类型推断的一条规则来自真实数据：** 解析失败的值只要含数字（UCI 数据里的取消单号 `C536379`、商品码 `85123A`），整列保持文本——这类值是有意义的编码，置空会丢信息。只有全是"待定""未知"这类不含数字的占位词才允许置空。

### 已知限制

- 只支持 `.csv` 和 `.xlsx`；`.xls`、多级表头、合并单元格、表头上方有标题行的表一律**拒绝并说明原因**，不去猜
- 不支持的日期写法：`01/02/2024`（月日顺序不明）、纯数字的 Excel 序列号（与金额数量混淆）；带单位的数值（`3.5万`、`12kg`）保持文本
- 上限：20 MB / 单表 20 万行 / 100 列 / 10 个 sheet，超出直接拒绝，不截断后静默入库
- 不推断跨 sheet 的外键关系（可多表，由模型自行判断能否 join）；不支持追加数据、不支持多轮对话
- **BIRD 上的 91% 只在英文题目 + BIRD 标准库上成立**，与上传场景的数字不可直接比较

---

## 评测

```bash
# BIRD：跑 → 判分
uv run python evals/bird/run.py --agent a0 --model fast --split dev --tag a0_fast_dev
uv run python evals/bird/score.py a0_fast_dev
# 消融：同一批题换一组开关
uv run python evals/bird/run.py --agent a0 --flags col_desc=0,samples=0 --tag a0_nodesc
# 安全（不调模型，秒级，退出码可接入 CI）
uv run python evals/safety/run.py --execute
# 故障注入：量化修正循环
uv run python evals/repair/run.py
# 上传场景
uv run python evals/upload/run.py --model fast --tag upload_a0_fast
uv run python evals/upload/show_questions.py --check     # 导出可读题目一览
```

评测框架的特点：

- **分层划分** dev100 / test400 / smoke11，按库和 evidence 分层抽样
- **双口径判分**：严格 EX（与官方一致）+ 容差 EX（浮点保留 10 位有效数字，处理末位差异）
- **逐题落盘、可断点续跑**；`--retry-errors` 只重跑接口出错或未给出 SQL 的题
- **Wilson 置信区间、McNemar 检验**，按库 / 难度 / evidence 分桶，错题自动归类
- **功能开关驱动消融**：`--flags guard=0,repair=0`
- **调用追踪**：LangChain 回调记录每次模型调用的节点、耗时、输入长度
- **题目冻结**：上传评测在跑模型前先提交题目与数据，结果每行记录 sha256 指纹，事后可核对"跑的就是提交时那一版"

### 不报告的指标（及原因）

- **不报 token 数**：中转接口返回的统计前后不一致（相同输入字符数下 token 数差一倍）
- **耗时不做跨时段比较**：中转速度随时段波动 5–10 倍；成本一律用**调用次数**衡量

---

## 快速开始

```bash
uv sync
cp .env.example .env        # 填入 OpenAI 兼容接口的 base_url / api_key / 模型名
uv run python scripts/ping_llm.py        # 自检接口连通
uv run python scripts/download_bird.py   # 下载 BIRD mini-dev（约 1 GB）
uv run pytest -q                         # 全部测试
```

环境：Python 3.12，uv 管理依赖。核心依赖 LangGraph、langchain-openai、sqlglot、pandas、openpyxl。

## 目录

```
src/tablechat/
  graph/workflow.py   A0 固定工作流（StateGraph）
  graph/react.py      R0 / R0+ 对照基线
  agents.py           统一调用接口与 AGENTS 注册表
  guard.py            sqlglot 护栏（第一道防线）
  db.py               只读连接 + 授权器 + 表结构描述（第二道防线）
  ingest/             上传表格 → BIRD 格式库（reader / naming / types / writer）
  scoring.py          严格 EX / 容差 EX
  config.py           路径、模型、功能开关 Flags
evals/bird|safety|repair|upload/
docs/实验记录.md      每条记录：现象、假设、改动、结果、结论（含负面结果）
```

## 数据来源

- BIRD mini-dev：下载脚本见 `scripts/download_bird.py`，数据不入库
- 上传评测数据：`evals/upload/data/NOTICE.md`。其中 `uci_retail_2011q1.xlsx` 改造自 [UCI Online Retail](https://doi.org/10.24432/C5BW33)（Chen, D. 2015，CC BY 4.0），改动清单见 NOTICE；其余为生成的虚构数据

## 尚未完成

D7 表结构检索、D8 取值匹配、D9 术语检索消融、D11 中文场景模板、D12 多轮改写与澄清、D13 回答层与 Web 界面、D14 test400 最终消融（**test400 从未跑过**，当前所有数字都在 dev100 上，dev 集被反复使用存在过拟合风险，这一点在实验记录中已注明）。
