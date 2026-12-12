# 跨境电商产品测评 Agent —— 功能与实现总结

> 一个本地可跑的选品决策系统：**抓市场数据 → 查公司能力 → 砍掉不能做的 → 选出主推 → 出可核对的可视化报告**。
> 全部逻辑确定性可复算，不依赖 LLM 猜数；数据不足时直接中断并告诉你补什么。

---

## 一、这是什么

给定一批候选产品（或一个类目），系统回答三个问题：

1. **这个类目市场怎么样？**（容量、集中度、价格带、新品通道、季节性）
2. **我们公司能不能做？**（货盘、供应商、售后、合规 8 条硬规则）
3. **做的话，哪个产品主推、卖多少钱、怎么推、文案怎么写？**

最终产出是一个**单文件 HTML 报告**：从总分可以一路点到原始数据和判断依据，每个结论都能被人工复核。

### 四个模块

| 模块 | 位置 | 职责 | 规模 |
|---|---|---|---|
| 数据清洗管线 | `data_clean/` | 把脏业务数据洗成统一格式并做跨表校验 | 1,575 行 |
| 类目基准库 | `shopee_benchmark/` | 31 个指标的基准 + 类目/详情页打分 + 仪表盘 | 1,742 行 |
| 网站抓取技能 | `.agents/skills/shopdora-category/` | 自动填阈值、查询、抓取市场分析结果 | 928 行 |
| 产品适配评估技能 | `.agents/skills/product-fit-review/` | 数据校验 → 硬闸门 → 主推 → 定价/推广/文案 | 2,101 行 |

合计 **6,346 行 Python，76 个单元测试**。

---

## 二、系统全景

```
                     ┌─────────────────────────────┐
  虾多拉 / 平台后台 ──►│ data_clean 清洗管线          │──► 统一格式 CSV + 校验报告
  第三方导出         └─────────────────────────────┘
                              │
                     ┌────────▼────────┐
  ShopDora 网站 ─────►│ shopdora-category│──► 抓取结果 (result.csv / page.txt / api/*.json)
                     └────────┬────────┘
                              │
                     ┌────────▼─────────────┐
                     │ shopee_benchmark     │──► 指标基准 · 类目评分 · 详情页 0-100 分
                     └────────┬─────────────┘
                              │
  公司货盘/供应商/售后 ──► ┌───▼──────────────────┐
                          │ product-fit-review   │
                          │ 1 校验 → 2 硬闸门    │
                          │ → 3 打分 → 4 主推    │
                          │ → 5 定价/推广/文案   │
                          └────────┬─────────────┘
                                   ▼
                       单文件 HTML：主推视图（可点击取证）
```

---

## 三、模块详解

### 3.1 数据清洗管线 `data_clean/`

造 8 张电商表 → 规则清洗 → 统一输出 → 跨表校验。

- **生成器**：用户/商品/订单/行为/评价/支付/物流/商家，注入 20+ 种脏数据（未来时间、时间倒挂、乱码、HTML、emoji、退款超支付、重复行）。
- **清洗引擎**：主键去重、时间解析（含中文年月日/10 位时间戳）、未来时间截断、金额去 `R$`/千分位、枚举映射、文本清洗、类目从名称推断、状态按时间对齐。
- **校验器**：66 项检查（主键/外键/格式/值域/业务一致性），输出 `validation_report.txt`。
- 结果：**1,894 行 → 1,800 行，66 项校验 0 FAIL / 0 WARN**。

关键设计：**冲突只标记不覆盖**——`price_conflict`、`refund_anomaly`、`rating_text_conflict` 三个留痕列，避免把异常洗成"正常值"后无从追溯。

### 3.2 类目基准库 `shopee_benchmark/`

- **SQLite 基准库**：31 个指标分需求/竞争/波动三组，含建议区间、警戒线、一票否决规则。
- **实测校准层**：早期按经验写的区间与站点真实规模差 1–2 个数量级，用巴西站「袜子」类目实测值重标定（校准逻辑单独一层，原值保留可追溯）。
- **两套打分**：
  - 列表页：`analyze_output.py` 逐指标判定 + 加权得分 + 批量排名
  - 详情页：`analyze_history.py` 解析类目总览/头部/新品，给 **0–100 进入分**
- **仪表盘**：`render_dashboard.py` 把每个指标画成区间条 + 判定 + 标准。

### 3.3 网站抓取 `shopdora-category`

浏览器自动化（Playwright + 本机 Edge），五个模式：

| 模式 | 用途 |
|---|---|
| `login` | 打开窗口手动登录，登录态持久化 |
| `discover` | 导出页面所有控件，站点改版时用于适配 |
| `fill` | 只填阈值不查询，肉眼校对 |
| `run` | 填阈值 → 查询 → 翻页 → 抓取 |
| `capture` | 只抓当前页面（详情页用这个） |

能力：按标签文本定位 min/max 输入框、展开折叠的过滤分组、切换站点、点击翻页直到接口返回、抓取 XHR JSON 并转成 `result.csv`。

### 3.4 产品适配评估 `product-fit-review`

**这是整条链路的主入口**，五步走：

| 步骤 | 做什么 | 数据不足时 |
|---|---|---|
| 1 | 读取候选产品 | 无产品 → 阻断 |
| 2 | 读公司配置 + 校验基础字段 | 缺字段 → 退出码 3，列出 `products[i].xxx` |
| 3 | 格式标准化（数值/路径） | — |
| 4 | 前置判断：8 条硬闸门 | 全淘汰 → 退出码 2，仍出视图 |
| 5 | 对幸存者校验市场/评论 → 选主推 → 出视图 | 缺数据 → 退出码 3 |

---

## 四、核心实现逻辑

### 4.1 数据不猜：两段式校验

最初版本要求所有候选都有市场和评论数据，结果**已经淘汰的产品也被要求补数据**，是明显误伤。

现在拆成两段：

- **第一段（前置判断前）**：只校验公司配置 + 产品基础字段（类目/价格/成本/MOQ/交期）
- **第二段（选主推前）**：只校验通过硬闸门的幸存者，需要市场数据 + 评论样本

任何缺失都会输出**具体路径 + 补法**：

```
【阻断】products[0].reviews：评论数据不存在
    处理：导出竞品评论 CSV/JSON，或用 shopdora-category 的 capture 抓 api/*.json
```

退出码约定：`0` 成功 / `2` 全淘汰 / `3` 数据不足 / `5` 验证码 / `6` 窗口被关 / `7` 限流冷却。

### 4.2 硬闸门：8 条规则

| 规则 | 判定 | 公式/来源 |
|---|---|---|
| H1 类目 | 在公司在营类目内 | `allowed_categories` |
| H2 价格 | 落在公司价格带 | `price_band` |
| H3 MOQ | ≤ 起订上限 | `moq_max` |
| H4 交期 | ≤ 上限天数 | `lead_time_days_max` |
| H5 供应商 | 类目匹配且产能 ≥ 目标月销 | 供应商列表 |
| H6 毛利 | ≥ 门槛 | `(售价−成本−佣金−物流−其他)/售价` |
| H7 退货率 | ≤ 上限 | `after_sales.return_rate_max` |
| H8 合规 | 未命中禁售属性 | `banned_flags` |

任一 hard 规则不过 → 输出 `【终止】` 并退出，**不进入市场分析**。

### 4.3 三套打分

**① 类目进入分（0–100，详情页）**

```
总分 = 0.75 × 指标健康度 + 0.25 × 趋势健康度 − 结构扣分
```
- 指标健康度：26 个指标按区间判定，组内加权（需求 40 / 竞争 30 / 波动 30）
- 趋势健康度：销量/销售额增长率；缺数据时中性 60 并注明
- 结构扣分：头部占比 >60% −8，卖家集中度 >70% −5，新品数 <5 −5
- 硬门槛触发 → 封顶 45

**② 主推产品分（0–100）**

```
总分 = 0.40 × 公司适配 + 0.35 × 市场机会 + 0.25 × 痛点可解
```
- 公司适配：毛利（超门槛幅度）/交期/MOQ 归一化
- 市场机会：销售额对数归一 + 集中度（CR10 越低越好）
- 痛点可解：负评越少、严重度越低越高分
- 被淘汰的产品**不参与打分**（显示 `-`，避免占位分误导）

**③ 定价**

```
成本底线 = (采购 + 物流) / (1 − 佣金 − 其他 − 目标毛利)
建议价   = max(底线×1.08, min(市场中位, P80×1.1)) → 取 xx.90
区间     = [max(底线×1.05, P20×0.95), min(P80×1.05, 建议价×1.15)]
```

### 4.4 单位换算

ShopDora 接口字段是放大过的，直接比较会错一个数量级：

| 字段 | 放大倍数 |
|---|---|
| 金额（销售额/价格） | ×100,000 |
| 百分比 | ×100 |
| 星级 | ×10 |

分析器先换算回显示值再判定。**填表时填 R$ 原值即可**，站点自己转换（已验证：填 50000，请求体是 5,000,000,000）。

### 4.5 证据链视图

`hero.html` 是单文件、零外链、可离线打开：

- 数据以 `<script id="payload" type="application/json">` 内嵌
- **点候选排名行** → 弹窗：总分拆解、8 条闸门逐条判定、单件经济模型、市场原始数据
- **点痛点卡片** → 弹窗：占比/严重度、归类依据、**原始评论（带星级）**、建议动作
- 广告词带一键复制按钮

所有数字都能追到原始字段，不做二次推断。

### 4.6 风控与冷却

站点会弹点选验证码 + 限流（"操作太频繁"）：

- 识别 `behavior_verify` 与"频繁"类返回，不再当成 0 结果
- 有头模式下等待人工完成验证码，通过后自动重查
- 触发限流后写本地冷却文件（默认 15 分钟），期间直接拒绝运行
- 每页等接口真正返回再翻页（避免按钮禁用导致漏抓）

---

## 五、亮点

1. **决策可复算**：每个分数都有公式和输入，换个人能算出同样结果。
2. **不造数据**：缺什么就停，给出路径和补法；被淘汰的产品不要求补数据。
3. **先砍后选**：硬闸门在选品前执行，避免"高分但公司做不了"的陷阱。
4. **证据链闭环**：从总分 → 分项 → 规则 → 原始字段 → 原始评论，全部可点击。
5. **单位与口径对齐**：实测出接口放大系数，避免数量级错误。
6. **类目数据校准**：用真实类目实测值重标定 31 个指标区间，保留原始值可追溯。
7. **两套打分分离**：类目分（值不值得进）与主推分（选哪个）职责不同，不混用。
8. **定价有底线**：成本倒推 + 市场带 + 心理价位，三者取交集。
9. **推广可执行**：渠道预算按毛利分档，三阶段带目标/预算/动作。
10. **抗站点变化**：标签文本定位 + `discover` 探测 + 风控冷却，改版不至于全废。
11. **全离线报告**：单文件 HTML，25 KB，发给同事不失效。

---

## 六、使用方法

### 6.1 快速开始

```powershell
# 进入主技能
cd D:\diaoyan_agents\.agents\skills\product-fit-review

# 一条命令跑完：校验 → 前置判断 → 选主推 → 出视图
python scripts\run_pipeline.py --portfolio examples\portfolio.json --out-dir out

# 打开报告（双击也行）
Start-Process "out\hero.html"
```

### 6.2 场景 A：分析一个类目（抓取 + 打分）

```powershell
# 1. 首次登录（弹窗口手动登录，状态持久化）
cd ..\shopdora-category
python scripts\shopdora_category.py login

# 2. 抓详情页（不查询，请求量小）
python scripts\shopdora_category.py capture `
  --url "https://shopdora.com/my/category/history?cateId=100417&site=br&yearMonth=30&shopSource=0" `
  --out "C:\Temp\sd_history"

# 3. 打 0-100 分 + 仪表盘
cd ..\..\..\shopee_benchmark
python analyze_history.py --text "C:\Temp\sd_history\page.txt" --title "袜子 100417"
python render_dashboard.py --text "C:\Temp\sd_history\page.txt" --out dashboard.html
```

### 6.3 场景 B：多产品选主推（核心流程）

准备 `portfolio.json`：

```json
{
  "company": "company_profile.json",
  "products": [
    {
      "id": "socks-5toe", "name": "五指袜 3双装", "category": "袜子",
      "price": 39.9, "cost": 7.5, "weight_g": 90, "moq": 300,
      "lead_time_days": 25, "return_rate": 0.06,
      "market": {"total_revenue": 720000, "cr10": 94.56, "price_p20": 30, "price_p80": 52},
      "reviews": "reviews.csv"
    }
  ]
}
```

跑流水线：

```powershell
python scripts\run_pipeline.py --portfolio portfolio.json --out-dir out
```

输出：`out/hero.html`（主推视图）、`out/hero.json`（全部原始数据）。

### 6.4 场景 C：只做评论痛点

```powershell
python scripts\reviews_painpoints.py --input 评论.csv --out-dir out
python scripts\render_painpoints.py --input out\painpoints.json --out out\painpoints.html
```

### 6.5 命令速查

| 命令 | 作用 |
|---|---|
| `run_pipeline.py --portfolio p.json --out-dir out` | 全流程（推荐） |
| `validate_inputs.py --portfolio p.json --write` | 只做数据校验 |
| `company_fit.py --product 产品.json --company 公司.json` | 单产品硬闸门 |
| `select_hero.py --portfolio p.json --out-dir out` | 只选主推 |
| `render_hero.py --input out/hero.json --out out/hero.html` | 只渲染视图 |
| `shaduola_parser.py --input 导出.csv --out rows.json` | 类目数据标准化 |
| `market_metrics.py --input rows.json --out-dir out` | 容量/CR/HHI/价格带 |
| `reviews_painpoints.py --input 评论.csv --out-dir out` | 痛点表 |
| `analyze_history.py --text page.txt` | 详情页 0-100 分 |
| `analyze_output.py --csv result.csv --all --top 20` | 批量类目排名 |

### 6.6 打开视图的三种方式

1. 双击 `.html` 文件
2. `Start-Process "out\hero.html"`
3. 直接拖进 Edge/Chrome 窗口

不需要服务器，断网可用，发给同事只发单个文件。

---

## 七、数据契约

### 公司配置 `company_profile.json`

```json
{
  "allowed_categories": ["袜子", "家居收纳"],
  "price_band": {"min": 20, "max": 120},
  "moq_max": 500,
  "lead_time_days_max": 30,
  "min_gross_margin": 0.32,
  "target_monthly_sales": 300,
  "commission_rate": 0.14,
  "shipping_per_kg": 60,
  "other_rate": 0.03,
  "suppliers": [{"name": "义乌A厂", "categories": ["袜子"], "capacity_per_month": 60000}],
  "after_sales": {"return_rate_max": 0.08},
  "banned_flags": ["电池", "液体"]
}
```

### 产品

必填：`category / price / cost / moq / lead_time_days`
市场：`market {total_revenue, cr10, price_p20, price_p80}` 或 `market_file`
评论：`reviews` 指向 CSV/JSON（字段含 `rating` + `text`）

---

## 八、测试与质量

| 模块 | 用例数 | 覆盖重点 |
|---|---|---|
| `data_clean` | 16 | 未来时间截断、类目推断、退款标记、状态对齐、跨表校验 |
| `shopee_benchmark` | 27 | 基准库、分析器、详情页解析、仪表盘渲染 |
| `shopdora-category` | 7 | 离线夹具页全链路（展开→填充→查询→抓取） |
| `product-fit-review` | 26 | 闸门 PASS/STOP、两段校验、痛点归类、主推与视图 |
| **合计** | **76** | 全部通过 |

```powershell
# 各模块分别跑
cd D:\diaoyan_agents\data_clean && python -m unittest discover -s tests -v
cd ..\shopee_benchmark && python -m unittest discover -s tests -v
cd ..\.agents\skills\shopdora-category && python -m unittest discover -s tests -v
cd ..\product-fit-review && python -m unittest discover -s tests -v
```

---

## 九、已知限制

1. **类目数据依赖第三方**：ShopDora 的销量是估算值，长尾品误差可能较大。
2. **评论抓取受风控**：频繁查询会触发验证码/限流，需人工过一次并遵守冷却。
3. **文案模板有限**：广告词按品类内置（袜子/收纳），其他品类走通用模板，葡语需母语者校对。
4. **市场数据需自备**：`market` 字段目前要手工填或跑 `market_metrics.py`，尚未与抓取自动串联。
5. **打分权重是经验值**：0.40/0.35/0.25 等来自当前业务判断，样本多了应做回归校准。
6. **单机运行**：无并发、无任务队列，适合个人/小团队本地使用。

---

## 十、演进记录

| 阶段 | 主要动作 |
|---|---|
| 1 | 电商数据清洗管线：修复未来时间、类目丢失、退款掩盖、好评漏判、跨表断裂 |
| 2 | 类目基准库：31 指标 + 6 否决规则 + 两套打分 + 仪表盘 |
| 3 | 抓取技能：登录/探测/填充/查询/翻页/风控冷却 |
| 4 | 产品适配：硬闸门 + 主推选拔 + 定价 + 推广 + 广告词 + 交互视图 |
| 5 | 数据纪律：两段式校验、退出码、不猜数据、证据链弹窗 |

---

*本文档由项目实际代码与运行结果核对后生成；数字与命令均可在本地复现。*
