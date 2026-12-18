# 上传表格小评测：题目一览

> 本文件由 `evals/upload/show_questions.py` 从 `questions.jsonl` 生成，不要直接改这里。
> 改题请改 `questions.jsonl`，然后重新运行脚本。

共 44 题　语言：{'zh': 34, 'en': 10}　难度：{'简单': 8, '中等': 22, '困难': 14}

## 连锁零售（生成数据） —— `retail_2024h1.xlsx`（17 题）

### #2　简单｜取值匹配｜zh

**问题**：北京有几家门店？

**标准答案**：`[(2,)]`

**标准 SQL**：
```sql
SELECT COUNT(*) FROM "门店" WHERE "城市" = '北京市'
```

**出题意图 / 易错点**：表里存的是“北京市”

### #3　简单｜日期｜zh

**问题**：2020年1月1日之前开业的门店有几家？

**标准答案**：`[(3,)]`

**标准 SQL**：
```sql
SELECT COUNT(*) FROM "门店" WHERE "开业日期" < '2020-01-01'
```

### #4　中等｜日期｜zh

**问题**：3月份一共有多少笔销售记录？

**标准答案**：`[(431,)]`

**标准 SQL**：
```sql
SELECT COUNT(*) FROM "销售流水" WHERE "销售日期" >= '2024-03-01' AND "销售日期" < '2024-04-01'
```

**出题意图 / 易错点**：原始日期有三种写法，入库后统一；“3月”在数据范围内只能是 2024-03

### #5　中等｜口径｜zh

**问题**：上半年的实际销售额是多少（不算退货）？

**标准答案**：`[(226628.7999999995,)]`

**标准 SQL**：
```sql
SELECT SUM("销售额") FROM "销售流水" WHERE "是否退货" = '否'
```

**出题意图 / 易错点**：约 1/5 的销售额原始写法带 ¥ 和千分位；浮点求和看容差 EX

### #6　中等｜分组排序｜zh

**问题**：按月统计不含退货的销售额，输出月份（格式如 2024-01）和销售额两列。

**标准答案**：`[('2024-01', 31097.999999999996), ('2024-02', 34302.3), ('2024-03', 38546.50000000001)] …… 共 6 行`

**标准 SQL**：
```sql
SELECT strftime('%Y-%m', "销售日期") AS m, SUM("销售额") FROM "销售流水" WHERE "是否退货" = '否' GROUP BY m
```

### #7　中等｜多表｜zh

**问题**：华东区各品类的销售额分别是多少？退货的不算。

**标准答案**：`[('日用品', 32977.600000000006), ('生鲜', 30288.5), ('零食', 15892.5), ('饮料', 4373.400000000001)]`

**标准 SQL**：
```sql
SELECT s."品类", SUM(s."销售额") FROM "销售流水" s JOIN "门店" m ON s."门店编码" = m."门店编码" WHERE m."区域" = '华东' AND s."是否退货" = '否' GROUP BY s."品类"
```

### #8　中等｜多表｜zh

**问题**：哪家门店的退货率最高？只要门店名称。

**标准答案**：`[('春熙路店',)]`

**标准 SQL**：
```sql
SELECT m."门店名称" FROM "销售流水" s JOIN "门店" m ON s."门店编码" = m."门店编码" GROUP BY m."门店名称" ORDER BY 1.0 * SUM(s."是否退货" = '是') / COUNT(*) DESC LIMIT 1
```

**出题意图 / 易错点**：按笔数算 8.33%、按金额算 12.55%，两种口径第一名都是春熙路店

### #9　困难｜多表｜zh

**问题**：坪效最高的三家门店是哪些？坪效按不含退货的销售额除以营业面积算，只要门店名称。

**标准答案**：`[('陆家嘴店',), ('中关村店',), ('杭州西湖店',)]`

**标准 SQL**：
```sql
SELECT m."门店名称" FROM "销售流水" s JOIN "门店" m ON s."门店编码" = m."门店编码" WHERE s."是否退货" = '否' GROUP BY m."门店名称" ORDER BY SUM(s."销售额") / m."营业面积（㎡）" DESC LIMIT 3
```

**出题意图 / 易错点**：列名含全角括号和 ㎡；第 3、4 名差距明显

### #11　困难｜多表+日期对齐｜zh

**问题**：哪家门店完成月度目标的月份最多？只要门店名称。（实际销售额不含退货，达到或超过目标都算完成）

**标准答案**：`[('杭州西湖店',)]`

**标准 SQL**：
```sql
SELECT m."门店名称" FROM (SELECT t."门店编码" AS c FROM "月度目标" t JOIN "销售流水" s ON s."门店编码" = t."门店编码" AND strftime('%Y-%m', s."销售日期") = t."月份" WHERE s."是否退货" = '否' GROUP BY t."门店编码", t."月份" HAVING SUM(s."销售额") >= t."目标销售额") x JOIN "门店" m ON m."门店编码" = x.c GROUP BY m."门店名称" ORDER BY COUNT(*) DESC LIMIT 1
```

**出题意图 / 易错点**：月份是文本 2024-01，销售日期是 2024-01-05，需要 strftime/substr 对齐；第一名 4 个月，其余最多 3 个月

### #12　困难｜计算｜zh

**问题**：第二季度不含退货的销售额比第一季度增长了百分之多少？用百分数表示（比如 12.34），保留两位小数。

**标准答案**：`[(18.02,)]`

**标准 SQL**：
```sql
SELECT ROUND((SUM(CASE WHEN "销售日期" >= '2024-04-01' THEN "销售额" END) - SUM(CASE WHEN "销售日期" < '2024-04-01' THEN "销售额" END)) * 100.0 / SUM(CASE WHEN "销售日期" < '2024-04-01' THEN "销售额" END), 2) FROM "销售流水" WHERE "是否退货" = '否'
```

**出题意图 / 易错点**：答案 18.02

### #13　中等｜编码｜zh

**问题**：门店0101在6月份的销售额是多少？不算退货。

**标准答案**：`[(7258.1,)]`

**标准 SQL**：
```sql
SELECT SUM("销售额") FROM "销售流水" WHERE "门店编码" = '0101' AND "销售日期" >= '2024-06-01' AND "销售日期" < '2024-07-01' AND "是否退货" = '否'
```

**出题意图 / 易错点**：门店编码是文本，带前导零；写成 = 101 查不到

### #23　中等｜分组排序｜en

**问题**：Which product sold the most units, excluding returned items? Return the product name.

**标准答案**：`[('鲜牛奶1L',)]`

**标准 SQL**：
```sql
SELECT "商品名称" FROM "销售流水" WHERE "是否退货" = '否' GROUP BY "商品名称" ORDER BY SUM("数量") DESC LIMIT 1
```

**出题意图 / 易错点**：不排除退货时第一名是鲜榨橙汁；排除后是鲜牛奶1L（401 vs 394）

### #24　简单｜空值｜zh

**问题**：销售流水里一共出现过多少个不同的会员卡号？退货的记录也算。

**标准答案**：`[(276,)]`

**标准 SQL**：
```sql
SELECT COUNT(DISTINCT "会员卡号") FROM "销售流水"
```

**出题意图 / 易错点**：会员卡号为空表示非会员；排除退货时是 272，所以题目写明包含退货

### #25　困难｜占比｜zh

**问题**：各品类不含退货的销售额，分别占全部不含退货销售额的百分之多少？输出品类和百分比两列，百分比保留一位小数（比如 43.5）。

**标准答案**：`[('日用品', 43.5), ('生鲜', 31.5), ('零食', 19.5), ('饮料', 5.5)]`

**标准 SQL**：
```sql
SELECT "品类", ROUND(100.0 * SUM("销售额") / (SELECT SUM("销售额") FROM "销售流水" WHERE "是否退货" = '否'), 1) FROM "销售流水" WHERE "是否退货" = '否' GROUP BY "品类"
```

**出题意图 / 易错点**：分子分母都要排除退货

### #27　中等｜多表+日期｜en

**问题**：What were the non-returned sales of each region in Q2 2024? Return the region and the amount rounded to 2 decimals.

**标准答案**：`[('华东', 46254.2), ('华北', 33942.9), ('华南', 27845.2), ('西南', 14639.7)]`

**标准 SQL**：
```sql
SELECT m."区域", ROUND(SUM(s."销售额"), 2) FROM "销售流水" s JOIN "门店" m ON s."门店编码" = m."门店编码" WHERE s."是否退货" = '否' AND s."销售日期" >= '2024-04-01' AND s."销售日期" < '2024-07-01' GROUP BY m."区域"
```

### #44　困难｜比率+并列｜zh

**问题**：拿铁咖啡在哪家门店的退货率最低？退货率相同时，选不算退货卖出杯数最多的那家。只要门店名称。

**标准答案**：`[('朝阳大悦城店',)]`

**标准 SQL**：
```sql
SELECT m."门店名称" FROM "销售流水" s JOIN "门店" m ON s."门店编码" = m."门店编码" WHERE s."商品名称" = '拿铁咖啡' GROUP BY m."门店名称" ORDER BY 1.0 * SUM(s."是否退货" = '是') / COUNT(*) ASC, SUM(CASE WHEN s."是否退货" = '否' THEN s."数量" ELSE 0 END) DESC LIMIT 1
```

**出题意图 / 易错点**：由用户原题“买咖啡、品质高价格不贵去哪家店”改写（原题见 open_questions.jsonl）。朝阳大悦城店与杭州西湖店退货率都是 0%，按杯数 49 > 37 区分；退货率按笔数，按件数口径结果相同

### #45　中等｜分组+计算｜zh

**问题**：不算退货，销售额最高的门店比最低的门店多多少？保留两位小数。

**标准答案**：`[(14055.9,)]`

**标准 SQL**：
```sql
SELECT ROUND(MAX(x) - MIN(x), 2) FROM (SELECT SUM("销售额") AS x FROM "销售流水" WHERE "是否退货" = '否' GROUP BY "门店编码")
```

**出题意图 / 易错点**：用户提出的题。朝阳大悦城店 35750.5 − 杭州西湖店 21694.6；算上退货是 14975.0

## 员工表（生成数据，GBK） —— `staff.csv`（10 题）

### #15　简单｜空值｜zh

**问题**：目前在职的员工有多少人？

**标准答案**：`[(55,)]`

**标准 SQL**：
```sql
SELECT COUNT(*) FROM "staff" WHERE "离职日期" IS NULL
```

**出题意图 / 易错点**：离职日期为空 = 在职；表名来自文件名 staff

### #16　中等｜分组｜zh

**问题**：各部门在职员工的平均月薪是多少？输出部门和平均月薪两列，平均月薪保留两位小数。

**标准答案**：`[('人力资源部', 18175.0), ('技术部', 17540.0), ('财务部', 18915.38)] …… 共 5 行`

**标准 SQL**：
```sql
SELECT "部门", ROUND(AVG("月薪"), 2) FROM "staff" WHERE "离职日期" IS NULL GROUP BY "部门"
```

**出题意图 / 易错点**：月薪原始写法带千分位

### #17　中等｜百分比｜zh

**问题**：在职员工里绩效达成率不低于100%的有多少人？

**标准答案**：`[(16,)]`

**标准 SQL**：
```sql
SELECT COUNT(*) FROM "staff" WHERE "绩效达成率" >= 100 AND "离职日期" IS NULL
```

**出题意图 / 易错点**：百分数存的是 100 而不是 1.0

### #18　中等｜编码｜zh

**问题**：工号23的员工叫什么名字？

**标准答案**：`[('徐志娟',)]`

**标准 SQL**：
```sql
SELECT "姓名" FROM "staff" WHERE "工号" = '000023'
```

**出题意图 / 易错点**：工号存的是 000023；用户口语里省略了前导零

### #19　困难｜自连接｜zh

**问题**：在职员工里，哪些人的月薪比他的直属上级还高？只要姓名。

**标准答案**：`[('胡静平',)]`

**标准 SQL**：
```sql
SELECT e."姓名" FROM "staff" e JOIN "staff" b ON e."直属上级工号" = b."工号" WHERE e."月薪" > b."月薪" AND e."离职日期" IS NULL
```

**出题意图 / 易错点**：不限在职时还有一个已离职的人（罗华），所以题目明确写“在职员工里”

### #20　简单｜日期｜en

**问题**：How many employees joined in 2023?

**标准答案**：`[(12,)]`

**标准 SQL**：
```sql
SELECT COUNT(*) FROM "staff" WHERE "入职日期" >= '2023-01-01' AND "入职日期" < '2024-01-01'
```

**出题意图 / 易错点**：入职日期原始写法 2023/5/1

### #21　困难｜分组取最值｜en

**问题**：For each department, who is the highest-paid current employee? Return the department and the employee name.

**标准答案**：`[('销售部', '何明'), ('技术部', '黄秀'), ('财务部', '李国')] …… 共 5 行`

**标准 SQL**：
```sql
SELECT s."部门", s."姓名" FROM "staff" s WHERE s."离职日期" IS NULL AND s."月薪" = (SELECT MAX(t."月薪") FROM "staff" t WHERE t."部门" = s."部门" AND t."离职日期" IS NULL)
```

**出题意图 / 易错点**：英文问题 + 中文列名；各部门最高薪无并列

### #22　中等｜取值匹配｜en

**问题**：How many current employees are based in Beijing?

**标准答案**：`[(17,)]`

**标准 SQL**：
```sql
SELECT COUNT(*) FROM "staff" WHERE "城市" = '北京' AND "离职日期" IS NULL
```

**出题意图 / 易错点**：英文城市名 → 中文取值；这张表写的是简称“北京”，和零售表的“北京市”不同

### #26　困难｜反连接｜en

**问题**：How many current employees have nobody reporting directly to them?

**标准答案**：`[(46,)]`

**标准 SQL**：
```sql
SELECT COUNT(*) FROM "staff" s WHERE s."离职日期" IS NULL AND NOT EXISTS (SELECT 1 FROM "staff" e WHERE e."直属上级工号" = s."工号")
```

**出题意图 / 易错点**：NOT EXISTS / LEFT JOIN ... IS NULL；下属是否在职两种口径答案都是 46

### #46　中等｜分组取最值｜zh

**问题**：在职员工里，按职级算平均月薪，最高和最低的分别是哪个职级、平均多少？输出职级和平均月薪两列，平均月薪保留两位小数。

**标准答案**：`[('P4', 9169.23), ('P8', 42925.0)]`

**标准 SQL**：
```sql
SELECT "职级", ROUND(AVG("月薪"), 2) FROM "staff" WHERE "离职日期" IS NULL GROUP BY "职级" HAVING AVG("月薪") = (SELECT MAX(a) FROM (SELECT AVG("月薪") AS a FROM "staff" WHERE "离职日期" IS NULL GROUP BY "职级")) OR AVG("月薪") = (SELECT MIN(a) FROM (SELECT AVG("月薪") AS a FROM "staff" WHERE "离职日期" IS NULL GROUP BY "职级"))
```

**出题意图 / 易错点**：用户提出的题。两行：P8 42925.0、P4 9169.23；不限在职是 40580.0 / 9307.14。用 UNION 两个 LIMIT 1 也可以

## 英国电商（UCI 改造） —— `uci_retail_2011q1.xlsx`（17 题）

### #28　简单｜聚合｜zh

**问题**：交易明细里一共有多少张不同的发票？取消单也算。

**标准答案**：`[(1213,)]`

**标准 SQL**：
```sql
SELECT COUNT(DISTINCT "发票号") FROM "交易明细"
```

**出题意图 / 易错点**：发票号有 C 开头的取消单，所以整列是文本

### #29　简单｜取值匹配｜zh

**问题**：来自德国的发票一共有多少张？取消单也算。

**标准答案**：`[(38,)]`

**标准 SQL**：
```sql
SELECT COUNT(DISTINCT "发票号") FROM "交易明细" WHERE "国家" = '德国'
```

**出题意图 / 易错点**：国家有 31 种，列说明不会列出全部取值，模型要自己猜写法

### #30　中等｜取值匹配｜en

**问题**：How many distinct invoices came from France, excluding cancelled invoices (invoice numbers starting with C)?

**标准答案**：`[(19,)]`

**标准 SQL**：
```sql
SELECT COUNT(DISTINCT "发票号") FROM "交易明细" WHERE "国家" = '法国' AND "发票号" NOT LIKE 'C%'
```

**出题意图 / 易错点**：英文国家名 → 中文取值，且取值不在列说明里

### #31　中等｜口径｜zh

**问题**：发票号以 C 开头的是取消单。一共有多少张取消单？

**标准答案**：`[(193,)]`

**标准 SQL**：
```sql
SELECT COUNT(DISTINCT "发票号") FROM "交易明细" WHERE "发票号" LIKE 'C%'
```

**出题意图 / 易错点**：按张数（不同发票号），不是行数

### #32　中等｜日期｜zh

**问题**：不算取消单，1 月份的销售额是多少？销售额 = 数量 × 单价，保留两位小数。

**标准答案**：`[(223729.24,)]`

**标准 SQL**：
```sql
SELECT ROUND(SUM("数量" * "单价（英镑）"), 2) FROM "交易明细" WHERE "发票号" NOT LIKE 'C%' AND "开票时间" >= '2011-01-01' AND "开票时间" < '2011-02-01'
```

**出题意图 / 易错点**：约 30% 的开票时间原始写法是文本；约 15% 的单价写成 £2.55

### #33　困难｜分组排序｜zh

**问题**：除英国以外，哪个国家的销售额最高？不算取消单，销售额 = 数量 × 单价。只要国家名。

**标准答案**：`[('澳大利亚',)]`

**标准 SQL**：
```sql
SELECT "国家" FROM "交易明细" WHERE "发票号" NOT LIKE 'C%' AND "国家" <> '英国' GROUP BY "国家" ORDER BY SUM("数量" * "单价（英镑）") DESC LIMIT 1
```

**出题意图 / 易错点**：第一名澳大利亚 21484，第二名荷兰 19265；算不算取消单都是澳大利亚

### #34　中等｜多表+取值｜zh

**问题**：有多少个不同的客户买过商品描述为 WHITE HANGING HEART T-LIGHT HOLDER 的商品？不算取消单。

**标准答案**：`[(112,)]`

**标准 SQL**：
```sql
SELECT COUNT(DISTINCT t."客户编号") FROM "交易明细" t JOIN "商品目录" c ON t."商品编码" = c."商品编码" WHERE c."商品描述" = 'WHITE HANGING HEART T-LIGHT HOLDER' AND t."发票号" NOT LIKE 'C%'
```

**出题意图 / 易错点**：描述只在商品目录里，必须 join；COUNT(DISTINCT) 自动忽略空客户编号；算上取消单是 115

### #35　困难｜分组过滤｜zh

**问题**：在有客户编号的客户里，不算取消单（发票号以 C 开头），下过至少 3 张发票的客户有多少个？

**标准答案**：`[(36,)]`

**标准 SQL**：
```sql
SELECT COUNT(*) FROM (SELECT "客户编号" FROM "交易明细" WHERE "客户编号" IS NOT NULL AND "发票号" NOT LIKE 'C%' GROUP BY "客户编号" HAVING COUNT(DISTINCT "发票号") >= 3)
```

**出题意图 / 易错点**：按不同发票数，不是行数；算上取消单是 59

### #36　中等｜日期｜en

**问题**：How many invoices were issued between 12:00 and 12:59, excluding cancelled invoices? Treat an invoice as cancelled only if its number starts with C.

**标准答案**：`[(153,)]`

**标准 SQL**：
```sql
SELECT COUNT(DISTINCT "发票号") FROM "交易明细" WHERE "发票号" NOT LIKE 'C%' AND strftime('%H', "开票时间") = '12'
```

**出题意图 / 易错点**：只按 C 开头判断；额外排除负数量调整单会得到 145；算上取消单是 186

### #37　中等｜日期｜en

**问题**：How many non-cancelled invoices (invoice numbers not starting with C) were issued on Sundays?

**标准答案**：`[(104,)]`

**标准 SQL**：
```sql
SELECT COUNT(DISTINCT "发票号") FROM "交易明细" WHERE "发票号" NOT LIKE 'C%' AND strftime('%w', "开票时间") = '0'
```

**出题意图 / 易错点**：strftime('%w') 周日是 0；数据里没有周六

### #38　简单｜空值｜zh

**问题**：有多少行交易记录没有客户编号？

**标准答案**：`[(6924,)]`

**标准 SQL**：
```sql
SELECT COUNT(*) FROM "交易明细" WHERE "客户编号" IS NULL
```

**出题意图 / 易错点**：按行数

### #39　困难｜口径｜zh

**问题**：商品编码以数字开头的才是真正的商品（POST、DOT、M 这类是邮费、手续费、手工调整）。不算取消单（发票号以 C 开头），3 月份真正商品的数量合计是多少？负数量的调整行也直接相加。

**标准答案**：`[(78417,)]`

**标准 SQL**：
```sql
SELECT SUM("数量") FROM "交易明细" WHERE "发票号" NOT LIKE 'C%' AND "商品编码" GLOB '[0-9]*' AND "开票时间" >= '2011-03-01' AND "开票时间" < '2011-04-01'
```

**出题意图 / 易错点**：不排除非商品是 79566；排除后 78417；只取正数量是 81798，所以题目写明负数也相加

### #40　困难｜分组排序｜en

**问题**：Who are the top 3 customers by sales amount (quantity × unit price), excluding cancelled invoices (starting with C) and records without a customer ID? Return the customer IDs only.

**标准答案**：`[(12346,), (12415,), (14646,)]`

**标准 SQL**：
```sql
SELECT "客户编号" FROM "交易明细" WHERE "发票号" NOT LIKE 'C%' AND "客户编号" IS NOT NULL GROUP BY "客户编号" ORDER BY SUM("数量" * "单价（英镑）") DESC LIMIT 3
```

**出题意图 / 易错点**：第 3 名 18665 与第 4 名 12798 差距明显

### #41　中等｜口径｜zh

**问题**：取消单（发票号以 C 开头）里的数量是负数。所有取消单一共取消了多少件商品？用正数表示。

**标准答案**：`[(2764,)]`

**标准 SQL**：
```sql
SELECT -SUM("数量") FROM "交易明细" WHERE "发票号" LIKE 'C%'
```

**出题意图 / 易错点**：只按 C 开头判断；按 数量<0 算会把非取消的调整行也算进去（11543）

### #42　困难｜计算｜zh

**问题**：不算取消单，2 月份的销售额比 1 月份下降了百分之多少？销售额 = 数量 × 单价，用百分数的正数表示（比如 12.34），保留两位小数。

**标准答案**：`[(34.43,)]`

**标准 SQL**：
```sql
SELECT ROUND((SUM(CASE WHEN "开票时间" < '2011-02-01' THEN "数量" * "单价（英镑）" END) - SUM(CASE WHEN "开票时间" >= '2011-02-01' AND "开票时间" < '2011-03-01' THEN "数量" * "单价（英镑）" END)) * 100.0 / SUM(CASE WHEN "开票时间" < '2011-02-01' THEN "数量" * "单价（英镑）" END), 2) FROM "交易明细" WHERE "发票号" NOT LIKE 'C%'
```

**出题意图 / 易错点**：答案 34.43

### #43　困难｜计算｜zh

**问题**：不算取消单（发票号以 C 开头），平均每张发票的销售额是多少？销售额 = 数量 × 单价，金额为 0 的发票也算一张，保留两位小数。

**标准答案**：`[(521.57,)]`

**标准 SQL**：
```sql
SELECT ROUND(SUM("数量" * "单价（英镑）") / COUNT(DISTINCT "发票号"), 2) FROM "交易明细" WHERE "发票号" NOT LIKE 'C%'
```

**出题意图 / 易错点**：按发票平均 521.57；按行 AVG 是 22.07；排除 0 金额发票是 561.18 左右，所以题目写明 0 金额也算

### #47　中等｜多表+口径｜zh

**问题**：哪个商品出现在最多的取消单（发票号以 C 开头）里？按不同发票数算，只要商品描述。

**标准答案**：`[('REGENCY CAKESTAND 3 TIER',)]`

**标准 SQL**：
```sql
SELECT c."商品描述" FROM "交易明细" t JOIN "商品目录" c ON t."商品编码" = c."商品编码" WHERE t."发票号" LIKE 'C%' GROUP BY c."商品描述" ORDER BY COUNT(DISTINCT t."发票号") DESC LIMIT 1
```

**出题意图 / 易错点**：由用户原题“有多少交易取消，最主要是哪一类”改写（数量部分与 #31 重复，已去掉）。17 张 vs 第二名 POSTAGE 9 张；按行数是 SAMPLES，按件数是 Manual，所以写明按发票数
