# 电商样本数据清洗与校验流水线

> 项目整体功能、实现逻辑、亮点与用法，见 [PROJECT_SUMMARY.md](PROJECT_SUMMARY.md)。

一条可重跑的本地数据管线：**生成 8 张"脏"业务表 → 规则化清洗 → 统一输出格式 → 跨表一致性校验**。
纯 pandas 规则实现，不依赖外部服务，适合作为数据治理/特征工程的练习底座或评测样本。

## 目录结构

```
diaoyan_agents/
├── README.md
├── .gitignore
├── .claude/settings.local.json       # 本机命令白名单
└── data_clean/
    ├── generate_dirty_data.py        # 造脏数据(表间主外键真实一致)
    ├── clean_ecommerce.py            # 清洗引擎(核心, 约 790 行)
    ├── validate_ecommerce.py         # 跨表校验(主键/外键/格式/业务规则)
    ├── tests/test_pipeline.py        # 16 个单元测试
    └── data/
        ├── raw/                      # 生成器产出(可随时重建, 已 gitignore)
        └── cleaned/                  # 清洗结果 + 两份报告
```

## 快速开始

```bash
cd data_clean
python generate_dirty_data.py          # 1. 生成脏数据
python clean_ecommerce.py              # 2. 清洗 + 自动校验
python -m unittest discover -s tests -v  # 3. 跑测试
```

单独重跑校验：

```bash
python validate_ecommerce.py                    # 校验 data/cleaned
python validate_ecommerce.py --dir <清洗目录>
```

`clean_ecommerce.py` 支持 `--input-dir / --output-dir / --no-validate`，可直接指向真实业务导出目录
（只要列名与 `EXPECTED_COLUMNS` 一致，缺列自动补空，缺主键整表跳过）。

## 数据流

```
gen_users/gen_products ──► gen_orders ──► gen_reviews/gen_payments/gen_logistics
        │                      │                        │
        └──── 子表的 order_id / user_id / product_id 全部继承自订单真身 ────┘

data/raw/*.csv ──► 逐表清洗 ──► data/cleaned/*.csv ──► validate_ecommerce ──► validation_report.txt
                                    │
                                    └─► cleaning_report.txt / .csv
```

8 张表及主键：`users(user_id)`、`products(product_id)`、`orders(order_id)`、`behaviors(user_id+product_id)`、
`reviews(review_id)`、`payments(payment_id)`、`logistics(logistics_id)`、`merchants(merchant_id)`。

## 输出契约

| 项目 | 约定 |
|---|---|
| 编码 | `utf-8-sig`（Excel 直接打开不乱码） |
| 时间 | `YYYY-MM-DD HH:MM:SS` 字符串 |
| 金额 | 2 位小数字符串 |
| 比率 | 0~1 小数，4 位 |
| 缺失 | 空字符串 |
| 枚举 | 中文标准值（性别=男/女/未知，订单状态=待付款/已支付/已发货/已完成/已取消） |
| 列顺序 | 约定列 + 附加列（标记列） |

## 清洗规则

**通用**：主键去空去重（保留首条）；文本去 HTML/emoji/控制字符/多余空白并修复乱码；
枚举映射到中文标准值；数值去 `￥元,` 并做上下界；时间统一解析（`-`、`/`、`YYYYMMDD`、`YYYY年MM月DD日`、10 位时间戳）；
**晚于今天的值截断到今天**并计数。

| 表 | 关键规则 |
|---|---|
| users | 性别映射、年龄 0–120（中位数填充）、手机号 `^1[3-9]\d{9}$`（不合法标 `无效号码`）、会员等级 1–5 |
| products | 价格限制、库存非负、上下架状态、**类目缺失时用商品名关键词还原**，仍无法判定标 `未知` |
| orders | 四段时间解析 + 未来截断；时间倒挂置空；阶段级联（缺支付则发货/签收置空）；金额、数量限制 |
| behaviors | 无唯一主键，只删主键缺失与整行重复（同一用户多次行为保留）；行为类型映射 |
| reviews | 评分限制 1–5、`五星` 映射、文本清洗、**低分好评冲突检测**（含否定语境） |
| payments | 支付方式映射、金额限制、**退款超支付则钳制为支付额并标记** |
| logistics | 快递公司映射、运单号清洗、签收早于发货置空后用发货时间填充、地址清洗 |
| merchants | 10 分制评分 ÷2、`1.2万`→12000、退货率百分数 ÷100、类目同 products 推断 |

### 状态与时间对齐（orders）

时间倒挂被置空后，原始 `status` 可能已不成立。清洗器按"支付/发货/签收时间是否存在"重算阶段：

- 无支付时间 → `待付款`；有支付无发货 → `已支付`；有发货无签收 → `已发货`；全有 → `已完成`
- `未知` 状态按时间推断；与时间冲突的已知状态按时间修正；`已取消` 保持原样

这样清洗后的订单表内部自洽，可以直接做漏斗/履约分析。

## 新增标记列（不静默覆盖）

| 列 | 表 | 含义 |
|---|---|---|
| `price_conflict` | orders | 实付高于原价（可能是运费/服务费），**保留原值**只打标记 |
| `refund_anomaly` | payments | 退款金额曾超过支付额，已钳制为支付额 |
| `rating_text_conflict` | reviews | 评分 ≤2 但文本含未被否定的好评词 |

原实现遇到这类冲突会直接覆盖或丢弃，导致下游无法追溯，也会让订单金额与支付金额对不上。

## 一致性校验

`validate_ecommerce.py` 输出 `validation_report.txt`，分三级：

- **FAIL**（结构性问题，退出码 1）：主键为空/重复、外键悬空、时间/金额格式被破坏、值域越界、退款超支付、状态与时间不一致
  - 外键：`orders→users/products`、`reviews/payments/logistics→orders`、`reviews→users/products`
  - 金额：支付表按订单汇总应等于订单实付（误差 ≤ 0.01）
  - 时间：签收 ≥ 发货、状态与阶段一致、全表无未来时间
- **WARN**（业务提示）：如上游缺失值填充导致支付金额与订单实付不一致
- **INFO**（留痕）：被规则修正过的异常条数（三个标记列）

当前样本的校验结果是 **66 项 / PASS 63 / FAIL 0 / WARN 0 / INFO 3**。

## 本次修复的缺陷

| # | 原问题 | 现在 |
|---|---|---|
| 1 | 未来时间只对 users/merchants 生效，orders/payments/logistics/reviews/behaviors 残留 2031 年数据 | 所有时间列统一截断到今天并计数 |
| 2 | 类目缺失统一退化成"其他"，products 有 33% 行丢失类目 | 先用名称关键词还原，判不出才标"未知"；products 已 0 条丢失 |
| 3 | 退款 > 支付被静默改成"全额退款"，异常不可追溯 | 钳制为支付额 + `refund_anomaly` 标记；同理 `price_conflict` 不再覆盖实付 |
| 4 | 低分好评冲突只抓 21/101，词表漏掉"性价比高/质量不错/物流很快/值得购买" | 扩展好评词并处理否定语境（"不太好""不推荐"不计入），当前 41/79 低分样本被标出，且 0 漏标 |
| 5 | 子表 order_id 与订单表 0% 匹配，无任何跨表校验 | 生成器改为子表关联真实订单；新增 66 项校验，外键/金额/状态全部通过 |
| 6 | 无 README、无测试、非 Git 仓库、`behaviors` 重复口径不清 | 补 README、16 个单测、`.gitignore`、git 仓库；`behaviors` 明确按整行去重 |

## 已知限制

- **中位数填充**是启发式：缺失年龄/价格/时间会被填成群体中位数，不代表真实值，报告里逐列留了计数。
- **状态重算**以时间戳为准；如果上游状态比时间更可信，应把这一步关掉或改成打标。
- **类目推断**依赖内置关键词表，只覆盖常见类目；新品类需要补 `CATEGORY_KEYWORDS`。
- 校验面向"本管线输出契约"，换一套列约定需要同步改 `validate_ecommerce.py` 的映射表。
- 生成器数据仅用于演示，数值分布不代表任何真实业务。

## 类目基准数据（Shopee 五指袜）

`shopee_benchmark/` 存放"类目是否值得进入"的指标基准，独立于上面的清洗管线（该部分不依赖 pandas，只用标准库 sqlite3）。

```
shopee_benchmark/
├── build_benchmark.py       建库 + 导出 CSV + 实测校准层
├── query_benchmark.py       查询 / 录入实测值 / 跑一票否决
├── analyze_output.py        对 ShopDora 输出逐指标评估并给投入结论
├── tests/                   15 个单测（基准库 9 + 分析器 6）
├── examples/                示例报告与批量排名
└── data/
    ├── shopee_benchmark.db  SQLite: categories / metrics / category_values / gates + 视图
    ├── metrics.csv          31 个指标的建议区间与警戒线
    ├── category_values.csv  五指袜预判值 + 待填实际值
    └── gates.csv            6 条一票否决规则
```

```bash
cd shopee_benchmark
python build_benchmark.py                          # 重建库与 CSV
python query_benchmark.py                          # 查看全部指标
python query_benchmark.py --set monthly_sales=5000 --set avg_price=39.9
python query_benchmark.py --gates                  # 已录入则跑否决项
```

**数据性质**：`建议区间`是可执行阈值；`五指袜预判`是基于品类经济的量级假设，**不是** Shopee 实测值，必须用工具导出后通过 `--set` 录入；`actual_value` 为空的指标不参与否决判断，避免"数据不足被当成通过"。

### 输出分析：`analyze_output.py`

把 ShopDora 的 `result.csv`（或手工数值 JSON）逐指标对照基准库，输出可读报告：

```bash
# 单个类目：完整评估报告
python analyze_output.py --csv out/result.csv --cate 100417
python analyze_output.py --csv out/result.csv --name 袜子 --out report.md

# 批量：按"先过硬门槛、再比得分"排名
python analyze_output.py --csv out/result.csv --all --top 20 --batch-out ranking.csv

# 手工数值：{指标名: 数值}，已是显示口径(R$/%)
python analyze_output.py --json values.json --out report.md
```

- **单位换算**：接口金额 ×100,000、百分比 ×100、星级 ×10，分析器会先换算回显示值再比较。
- **逐指标判定**：健康 / 偏低 / 偏高 / 无数据，附偏离幅度（如"低于下限 69%"）。
- **加权得分**：需求 40% + 竞争 30% + 波动 30%，区间内满分，越界按偏离比例扣分。
- **一票否决**：G1–G6 任一触发即判"放弃"，G 规则与基准库一致。
- **结论**：得分 ≥75 值得投入；55–75 可测款；<55 不建议；触发硬门槛直接放弃。

示例产物见 `examples/report_example.md` 与 `examples/ranking_example.csv`。

### 详情页打分：`analyze_history.py`

类目详情页（`/my/category/history?cateId=...`）有"类目总览 / 头部产品 / 新品产品"三块和趋势图，
这个脚本把它折算成 31 个指标，并给 **0–100 的进入分**：

```bash
# 先用技能抓详情页文本
cd .agents/skills/shopdora-category
python scripts/shopdora_category.py capture --url "https://shopdora.com/my/category/history?cateId=100417&site=br&yearMonth=30&shopSource=0" --out out

# 再打分
cd ../../../shopee_benchmark
python analyze_history.py --text ../.agents/skills/shopdora-category/out/page.txt --title "袜子（100417）"
```

打分模型：

```
总分 = 0.75 × 指标健康度 + 0.25 × 趋势健康度 − 结构扣分
```

- **指标健康度**：复用逐指标区间判定（需求 40% / 竞争 30% / 波动 30%）
- **趋势健康度**：销量/销售额增长率（换算出 0–1）；文本里没有增长率时按中性 60 计，并在报告里注明
- **结构扣分**：头部占比 >60% 扣 8、卖家集中度 >70% 扣 5、新品数量 <5 扣 5
- **硬门槛**：G1–G6 任一触发，总分封顶 45，结论记"不建议进入"
- **结论带**：≥80 优先进入；65–79 可以进入；50–64 谨慎观察；<50 不建议进入

详情页文本里没有增长率，所以想要"趋势"参与打分，就同时传 `--json <api.json>`（脚本会递归找
`salesGrowthRate` / `salesAmountGrowthRate` 等字段）；只传文本时趋势按中性计。

示例：`examples/history_report_example.md`（袜子 100417，总分 88/100）。

### 可视化仪表盘：`render_dashboard.py`

把一次评估渲染成**单文件 HTML**（无外网依赖、可直接双击打开/打印），每个指标一张卡片：

```
卡片 = 指标名 + 当前值 + 判定徽标
      + 区间条（绿色=建议区间，竖线=当前值，橙/红=偏低/偏高）
      + 判断标准（建议区间 / 警戒线 / 参考预判）
      + 判定结果 + 偏离幅度
```

```bash
# 从详情页文本生成
python render_dashboard.py --text page.txt --title "袜子（100417）" --out dashboard.html

# 从列表页的某一行生成
python render_dashboard.py --csv result.csv --cate 100417 --out dashboard.html

# 也可以用接口 JSON 补趋势字段
python render_dashboard.py --text page.txt --json api.json --out dashboard.html
```

页面顶部是总分仪表 + 一票否决清单，中间按"需求 / 竞争 / 波动"分组平铺 31 张卡片，
并带"只看未达标/缺数据"筛选，方便人工逐项核算。

示例：`examples/dashboard_100417.html`（截图 `examples/dashboard_100417.png`）。

## 本地 Skill：shopdora-category

`.agents/skills/shopdora-category/` 是一个可被 DSH 自动发现的本地技能，把上面的基准数据接进 ShopDora 类目分析页：

```powershell
cd .agents\skills\shopdora-category
python scripts\shopdora_category.py login     # 首次：手动登录一次，登录态持久化
python scripts\shopdora_category.py run       # 填阈值 -> 查询 -> 抓取到临时目录
python scripts\shopdora_category.py discover  # 站点改版时导出控件，用于适配选择器
```

- 阈值来自 SQLite 基准库（`rec` 建议区间 / `expected` 预判区间），按"标签文本 + 最近含 2 个输入框的祖先"定位表单，不依赖硬编码选择器。
- 抓取产物：`query.json`、`page.txt/html`、`tables.json`、`api/*.json`、`shot.png`、`summary.md`。
- 依赖：`playwright`（复用本机 Edge，无需下载浏览器）。
- 自测：`python -m unittest discover -s tests -v`（7 个用例，含离线夹具页全链路）。

## 本地 Skill：product-fit-review

`.agents/skills/product-fit-review/` 是"这个产品公司能不能做"的评估链路：**公司能力硬闸门 → 市场指标 → 竞品评论痛点**。

```powershell
cd .agents\skills\product-fit-review

# 一条命令跑完：校验 → 前置判断 → 选主推 → 出交互视图
python scripts\run_pipeline.py --portfolio examples\portfolio.json --out-dir out

# 也可以分步执行
python scripts\company_fit.py --product 产品.json --company 公司.json --out-dir out   # 不过 → 退出码 2，立即终止
python scripts\shaduola_parser.py --input 类目导出.csv --out out\rows.json
python scripts\market_metrics.py --input out\rows.json --out-dir out
python scripts\reviews_painpoints.py --input 竞品评论.csv --out-dir out
python scripts\render_painpoints.py --input out\painpoints.json --out out\painpoints.html
python scripts\select_hero.py --portfolio examples\portfolio.json --out-dir out
python scripts\render_hero.py --input out\hero.json --out out\hero.html
```

- 前置判断 8 条硬规则（类目/价格/MOQ/交期/供应商/毛利/退货率/合规），阈值全部来自 `company_profile.json`。
- **数据不足即中断**：`validate_inputs.py` 分两段校验，被淘汰的产品不要求补数据，幸存者缺市场/评论会退出码 3 并列出补法。
- 评论痛点按"负评数 × 严重度"排序，输出 `md/csv/json` 和单文件 HTML 视图。
- 主推打分 = 0.40 公司适配 + 0.35 市场机会 + 0.25 痛点可解，硬闸门不过直接淘汰。
- 主推视图含**定价建议**（成本底线 + 市场 P20–P80 + 心理价位）、**推广路径**（渠道预算 + 三阶段计划）与**广告词**（中葡标题 + 五点 + 短视频脚本）。
- 自测：`python -m unittest discover -s tests -v`（26 个用例）。

## 环境

Python 3.12、pandas 2.2、numpy 1.26。`shopee_benchmark/` 只用标准库；`shopdora-category` 额外需要 playwright。
