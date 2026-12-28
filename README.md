# Olist E-Commerce Offline Data Warehouse + Search Funnel + Semantic Layer NL2SQL

> 本地可运行的电商离线数仓（`ODS → DWD/DIM → DWS → ADS`）+ **合成搜索漏斗主题域（Synthetic Data）** + 语义层与 NL2SQL 项目。
> 技术栈：**dbt Core 1.9 + DuckDB 2.0 + Python 3.12 (`uv`) + GitHub Actions CI**。

## 架构与星型分层设计（国内数仓规范 ↔ dbt 国际规范）

```text
[Olist 9 Raw CSVs (1,550,922 rows)]       [Synthetic Search 3 Logs (2,559,641 rows, seed=42)]
       │ scripts/ingest_ods.py                   │ scripts/generate_synthetic_search.py + ingest_search_ods.py
       ▼                                         ▼
┌─────────────────────────────────────────────────────────────────────────────────────────┐
│  ODS Layer (schema: `ods`) — 12 raw VARCHAR tables (9 Olist + 3 syn_search_), replayable│
└─────────────────────────────────────────────────────────────────────────────────────────┘
       │  dbt models/staging/ (`stg`, 12 views) + models/intermediate/ (2 ephemeral)
       ▼
┌───────────────────────────────────┬─────────────────────────────────────────────────────┐
│  DIM 共享一致性维度 (`dim`)        │  DWD 增量明细事实层 (`dwd`, delete+insert)           │
│  - dim_date       (1,461)         │  [交易域] dwd_order_items (112,650) / payments / rev │
│  - dim_customers  (96,239, SCD2)  │  [搜索域] dwd_syn_search_requests (347,321)          │
│  - dim_products   (32,951, EN)    │  [跨域归因] dwd_syn_search_order_attribution(62,439) │
│  - dim_sellers    (3,095)         │    * 共享 date_key / customer_sk / product_id        │
└───────────────────────────────────┴─────────────────────────────────────────────────────┘
       │  dbt models/marts/dws/ (schema: `dws`, 按日 delete+insert + 对账/坑位汇总)
       ▼
┌─────────────────────────────────────────────────────────────────────────────────────────┐
│  DWS 主题预汇总层 (schema: `dws`)                                                       │
│  - dws_trade_daily (616) / dws_fulfillment_daily (616) / dws_review_daily (636)         │
│  - dws_order_payment_reconciliation (99,441 全量订单 vs 支付财务勾稽)                    │
│  - dws_syn_search_funnel_daily (684, 跨午夜口径对齐) / dws_syn_search_rank_ctr (8 坑位)   │
└─────────────────────────────────────────────────────────────────────────────────────────┘
       │  dbt models/marts/ads/ (schema: `ads`, 业务指标宽表 — 全英文标准化品类)
       ▼
┌─────────────────────────────────────────────────────────────────────────────────────────┐
│  ADS 应用指标层 (schema: `ads`)                                                         │
│  - ads_category_topn (74)               - ads_customer_cohort_retention (220)           │
│  - ads_seller_performance (3,095)       - ads_regional_sales (27, SCD2 历史州归属)       │
│  - ads_syn_search_funnel_monthly (25)   - ads_syn_search_category_gap (74, 供需差距)     │
└─────────────────────────────────────────────────────────────────────────────────────────┘
       │  [Stage 4: Semantic Layer Metric Dictionary + Safe NL2SQL + Eval Set + CI]
```

> **数据合规与合成声明**：搜索主题域全部表均以 `syn_search_` 命名并携带 `is_synthetic = true` 标记，由确定性脚本（`seed=42`）合成，仅使用通用搜索漏斗概念（`session → query → impression → click`），通过引用 Olist 真实的 `customer_id`、`product_id` 与英文品类并在下单前生成点击时间，实现搜索域与交易域的一致性维度关联与 24h 商品级 Last-Click 归因。

完整指标定义、公式与过滤条件见：[docs/metrics_dictionary.md](docs/metrics_dictionary.md)。

---

## 表清单（粒度 / 主键 / 分区与增量键 / 实测行数）

| 层级 | 表名 | 粒度 (Grain) | 主键 (PK) | 分区 / 增量字段 | 实测行数 |
| :--- | :--- | :--- | :--- | :--- | ---: |
| `ods` | `ods_olist_*` (9 张) | 与源 CSV 一一对应 | 保持原始态 | `_loaded_at` / `_batch_id` | 1,550,922 |
| `ods` | `ods_syn_search_*` (3 张, 合成) | requests / impressions / clicks | 保持原始态 | `_loaded_at` / `_is_synthetic` | 2,559,641 |
| `snapshots` | `snap_dim_customers` | 1 自然人 × 1 地址版本 | `dbt_scd_id` | `dbt_valid_from` | 96,239 |
| `dim` | `dim_date` | 1 日历日 (2016–2019) | `date_key` (`YYYYMMDD`) | 全量静态日历 | 1,461 |
| `dim` | `dim_customers` | `(customer_unique_id, valid_from)` | `customer_sk` | `valid_from`（SCD2） | 96,239 |
| `dim` | `dim_products` | 1 商品 SKU（100% 英文类目） | `product_id` | `_loaded_at`（SCD1） | 32,951 |
| `dim` | `dim_sellers` | 1 卖家 | `seller_id` | `_loaded_at`（SCD1） | 3,095 |
| `dwd` | `dwd_order_items` | `(order_id, order_item_id)` | `order_item_sk` | `order_purchase_date` (增量) | 112,650 |
| `dwd` | `dwd_order_payments` | `(order_id, payment_sequential)` | `order_payment_sk` | `order_purchase_date` (增量) | 103,886 |
| `dwd` | `dwd_order_reviews` | `(review_id, order_id)` | `order_review_sk` | `review_creation_date` (增量) | 99,224 |
| `dwd` | `dwd_syn_search_requests` (合成) | 1 次搜索请求 | `search_id` | `search_date` (增量) | 347,321 |
| `dwd` | `dwd_syn_search_order_attribution` | 1 搜索归因订单商品项 | `order_item_sk` | `order_purchase_date` | 62,439 |
| `dws` | `dws_trade_daily` | 1 下单业务日 | `order_purchase_date` | `order_purchase_date` (增量) | 616 |
| `dws` | `dws_fulfillment_daily` | 1 下单业务日（订单去重） | `order_purchase_date` | `order_purchase_date` (增量) | 616 |
| `dws` | `dws_review_daily` | 1 评价创建日（最新评去重） | `review_creation_date` | `review_creation_date` (增量) | 636 |
| `dws` | `dws_order_payment_reconciliation` | 1 订单（全量 99,441 笔） | `order_id` | 全量对账重算 | 99,441 |
| `dws` | `dws_syn_search_funnel_daily` (合成) | 1 业务日（搜索/下单双基准） | `biz_date` | `biz_date` (增量) | 684 |
| `dws` | `dws_syn_search_rank_ctr` (合成) | 1 搜索结果坑位 (`1..8`) | `rank_position` | 全量重算 | 8 |
| `ads` | `ads_category_topn` | 1 英文标准化品类 | `category_name_en` | 全量重算 | 74 |
| `ads` | `ads_customer_cohort_retention` | `(cohort_month, age_month)` | `cohort_period_sk` | 全量重算 | 220 |
| `ads` | `ads_seller_performance` | 1 卖家 | `seller_id` | 全量重算 | 3,095 |
| `ads` | `ads_regional_sales` | 1 巴西联邦州（SCD2 归属） | `customer_state` | 全量重算 | 27 |
| `ads` | `ads_syn_search_funnel_monthly` (合成) | 1 月 (`YYYY-MM`) | `year_month` | 全量重算 | 25 |
| `ads` | `ads_syn_search_category_gap` (合成) | 1 英文品类（供需差距） | `category_name_en` | 全量重算 | 74 |

---

## 如何运行（阶段 1 – 阶段 3）

```bash
# 1. 安装依赖（Python 3.12 + uv）
uv sync --python 3.12 --extra dev

# 2. 下载真实 Olist 9 张 CSV 并跑阶段 1（ODS + SCD2 快照 + DIM/DWD）
uv run python scripts/download_olist.py
uv run python scripts/run_stage1.py

# 3. 阶段 3：生成确定性合成搜索日志（seed=42）并落库 ODS
uv run python scripts/generate_synthetic_search.py --seed 42
uv run python scripts/ingest_search_ods.py --batch-id stage3_syn_seed42

# 4. 全量构建与全仓数据质量门禁（35 模型 + 252 测试）
cd warehouse && uv run dbt run --profiles-dir . && uv run dbt test --profiles-dir . && cd ..

# 5. 验证 8 张增量表幂等重跑与历史回溯补数 + 输出阶段 2/3 实测指标
uv run python scripts/verify_idempotency.py
uv run python scripts/run_stage2.py
uv run python scripts/run_stage3.py
```

---

## 实测运行记录（全部来自实际执行输出）

### 1. 仓库规模与数据质量
- **dbt 资产**：**35** 个模型（12 staging + 2 intermediate + 4 dim + 5 dwd + 6 dws + 6 ads）+ **1** 个 SCD2 snapshot + **252** 项数据质量测试（**251 PASS / 1 WARN / 0 ERROR**，其中 1 条 WARN 精准暴露 249 笔 >1 BRL 支付差异订单）。
- **跨层金额守恒硬门禁**：
  - 交易域 GMV：`dwd_order_items` = `dws_trade_daily` = `ads_category_topn` = `ads_regional_sales` = **15,735,527.03 BRL**（差额 **0.00 BRL**）。
  - 搜索归因 GMV：`dwd_syn_search_order_attribution` = `dws_syn_search_funnel_daily` = `ads_syn_search_category_gap` = **8,894,422.24 BRL**（差额 **0.00 BRL**，因果时序违例 **0** 条，逐日边界违例 **0** 条）。

### 2. 订单 vs 支付对账（`dws.dws_order_payment_reconciliation`，99,441 笔全量订单）
- 精确一致（≤0.01 BRL）：**98,362** 笔（占双端均有记录订单 **99.69%**）；
- 无商品项有支付：**775** 笔（+162,591.95 BRL，解释总净差 165,318.88 BRL 的 **98.35%**）；
- 双端均有记录但差异 >1 BRL：**249** 笔（232 笔偏高 +3,064.76 BRL，17 笔偏低 -197.57 BRL）；
- 有商品项无支付：**1** 笔（-143.46 BRL）。

### 3. 搜索漏斗与跨域归因实测（合成搜索数据 × 真实 Olist 订单）
- **漏斗指标**（347,321 请求 / 274,696 会话 / 91,605 自然人）：
  - 零结果率 **5.60%**（19,435 / 347,321）
  - 请求点击率 **55.82%** / 曝光点击率 **11.51%**（228,435 / 1,983,885）
  - 有结果无点击率 **40.87%**（广义无点击率 **44.18%**）
  - 搜索请求转化率 **16.32%** / 点击→下单转化率 **29.24%**
- **跨域归因（24h 商品级 Last-Click）**：
  - 搜索订单渗透率 **55.75%**（54,746 / 98,199 有效订单）
  - 搜索买家渗透率 **56.53%**（53,690 / 94,983 自然人）
  - 搜索贡献 GMV **8,894,422.24 BRL**（占全站有效 GMV **56.52%**），平均点击→下单时延 **539.8 分钟**
- **坑位位置衰减（Position Bias）**：Rank 1 CTR **27.14%**（贡献 **38.95%** 点击与 **3,786,848.59 BRL** GMV）→ Rank 2 **15.38%** → Rank 3 **10.45%** → Rank 8 **2.19%**（Top 3 坑位聚合 **76.02%** 点击与 **80.08%** 搜索归因 GMV）。
- **品类搜索需求 vs 实际销售差距 Top 机会品类**：
  - `telephony`：搜索占比 **7.34%** vs GMV 占比 **2.50%**（**+4.84pp 缺口**，零结果率 8.74%，CVR 11.09%）
  - `electronics`：搜索占比 **5.44%** vs GMV 占比 **1.29%**（**+4.15pp 缺口**，仅 517 SKU，零结果率 10.31%，CVR 9.05%）
  - `consoles_games`：**+1.44pp 缺口**（317 SKU，零结果率 12.67%，CVR 8.01%）
  - `audio`：**+0.67pp 缺口**（仅 58 SKU，零结果率 13.63%，CVR 6.17%）
  - `tablets_printing_image`：仅 **9 SKU**，零结果率高达 **21.04%**，CVR 仅 **3.06%**

### 4. 查询耗时对比（DuckDB 30 次中位耗时：DWD 现场关联 vs DWS/ADS 预汇总）
| 分析查询场景 | DWD 现场关联耗时 | DWS/ADS 预汇总耗时 | 加速比 |
| :--- | ---: | ---: | ---: |
| 月度 GMV 与 AOV 趋势 | 12.03 ms | 0.53 ms | **22.6x** |
| Top 10 英文品类综合评分卡 | 22.63 ms | 0.16 ms | **141.9x** |
| 地区销售 + 履约 + 评分宽表 | 16.95 ms | 0.16 ms | **106.4x** |
| 品类搜索需求 vs 销售差距 Top 10 | 6.37 ms | 0.32 ms | **19.9x** |
