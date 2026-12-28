# Olist E-Commerce Offline Data Warehouse + Search Funnel + Semantic Layer NL2SQL

> 本地可运行的电商离线数仓（`ODS → DWD/DIM → DWS → ADS`）+ 合成搜索漏斗主题域 + 语义层与 NL2SQL 项目。
> 技术栈：**dbt Core 1.9 + DuckDB 2.0 + Python 3.12 (`uv`) + GitHub Actions CI**。

## 架构与星型分层设计（国内数仓规范 ↔ dbt 国际规范）

```text
[Olist 9 Raw CSVs (1,550,922 rows)]
       │  scripts/ingest_ods.py (all_varchar=true, append _batch_id/_loaded_at/_source_file)
       ▼
┌──────────────────────────────────────────────────────────────────────────────────┐
│  ODS Layer (schema: `ods`) — 9 raw tables, zero cleaning, full replayability     │
└──────────────────────────────────────────────────────────────────────────────────┘
       │  dbt models/staging/ (schema: `stg`, view) + models/intermediate/ (ephemeral)
       ▼
┌──────────────────────────────┬───────────────────────────────────────────────────┐
│  DIM 星型维度层 (schema: dim) │  DWD 增量明细事实层 (schema: dwd, delete+insert)  │
│  - dim_date       (1,461)    │  - dwd_order_items    (112,650) [order_date_key]  │
│  - dim_customers  (SCD2)     │  - dwd_order_payments (103,886) [order_date_key]  │
│  - dim_products   (32,951)   │  - dwd_order_reviews   (99,224) [order/review_dk] │
│  - dim_sellers    (3,095)    │    * 全部异常只打标不删行，通过 customer_sk PIT 关联│
└──────────────────────────────┴───────────────────────────────────────────────────┘
       │  dbt models/marts/dws/ (schema: `dws`, 按日 delete+insert + 财务对账底表)
       ▼
┌──────────────────────────────────────────────────────────────────────────────────┐
│  DWS 主题预汇总层 (schema: `dws`)                                                │
│  - dws_trade_daily (616)  - dws_fulfillment_daily (616)  - dws_review_daily (636)│
│  - dws_order_payment_reconciliation (99,441 全量订单金额 vs 支付流水逐笔勾稽)     │
└──────────────────────────────────────────────────────────────────────────────────┘
       │  dbt models/marts/ads/ (schema: `ads`, 业务指标宽表 — 全部英文品类标准化)
       ▼
┌──────────────────────────────────────────────────────────────────────────────────┐
│  ADS 应用指标层 (schema: `ads`)                                                  │
│  - ads_category_topn (74)            - ads_customer_cohort_retention (220)       │
│  - ads_seller_performance (3,095)    - ads_regional_sales (27, SCD2 历史州归属)  │
└──────────────────────────────────────────────────────────────────────────────────┘
       │  [Stage 3: Synthetic Search Funnel ODS -> DWD -> DWS -> ADS]
       │  [Stage 4: Semantic Layer Metric Dictionary + Safe NL2SQL + Eval Set]
```

| 国内数仓分层 | dbt 代码目录 | DuckDB Schema | 物化策略 | 职责说明 |
| :--- | :--- | :--- | :--- | :--- |
| **ODS** | `scripts/ingest_ods.py` | `ods` | `table`（全 VARCHAR） | 原样落地、不清洗、追加批次审计列，保留完整可回溯性 |
| **ODS→DWD 过渡** | `warehouse/models/staging/` | `stg` | `view` | 类型强转、修错改名、邮编左补零、空串转 NULL |
| **公共复用组件** | `warehouse/models/intermediate/` | `int` | `ephemeral` | 地理坐标去重质心（100 万 → 1.9 万）、客户地址连续段切片 |
| **SCD2 快照底表** | `warehouse/snapshots/` | `snapshots` | `snapshot` | `dbt snapshot`（`check + updated_at`）捕捉真实改址历史 |
| **DIM 维度层** | `warehouse/models/marts/dim/` | `dim` | `table` | 日期、客户（SCD2）、商品（100% 英文类目）、卖家一致性维度 |
| **DWD 明细层** | `warehouse/models/marts/dwd/` | `dwd` | `incremental` (`delete+insert`) | 按日分区覆盖明细事实，关联 `date_key` 与 `customer_sk` |
| **DWS 汇总层** | `warehouse/models/marts/dws/` | `dws` | `incremental` / `table` | 交易/履约/评价日度轻度汇总 + 订单支付财务对账表 |
| **ADS 应用层** | `warehouse/models/marts/ads/` | `ads` | `table` | 品类 TopN、同期群留存与 LTV、卖家分级评分卡、地区销售 |

完整指标定义、公式与过滤条件见：[docs/metrics_dictionary.md](docs/metrics_dictionary.md)。

---

## 表清单（粒度 / 主键 / 分区与增量键 / 实测行数）

| 层级 | 表名 | 粒度 (Grain) | 主键 (PK) | 分区 / 增量字段 | 实测行数 |
| :--- | :--- | :--- | :--- | :--- | ---: |
| `ods` | `ods_olist_*` (9 张) | 与源 CSV 一一对应 | 保持原始态 | `_loaded_at` / `_batch_id` | 1,550,922 |
| `snapshots` | `snap_dim_customers` | 1 自然人 × 1 地址版本 | `dbt_scd_id` | `dbt_valid_from` | 96,239 |
| `dim` | `dim_date` | 1 日历日 (2016–2019) | `date_key` (`YYYYMMDD`) | 全量静态日历 | 1,461 |
| `dim` | `dim_customers` | `(customer_unique_id, valid_from)` | `customer_sk` | `valid_from`（SCD2） | 96,239 |
| `dim` | `dim_products` | 1 商品 SKU | `product_id` | `_loaded_at`（SCD1） | 32,951 |
| `dim` | `dim_sellers` | 1 卖家 | `seller_id` | `_loaded_at`（SCD1） | 3,095 |
| `dwd` | `dwd_order_items` | `(order_id, order_item_id)` | `order_item_sk` | `order_purchase_date` (增量) | 112,650 |
| `dwd` | `dwd_order_payments` | `(order_id, payment_sequential)` | `order_payment_sk` | `order_purchase_date` (增量) | 103,886 |
| `dwd` | `dwd_order_reviews` | `(review_id, order_id)` | `order_review_sk` | `review_creation_date` (增量) | 99,224 |
| `dws` | `dws_trade_daily` | 1 下单业务日 | `order_purchase_date` | `order_purchase_date` (增量) | 616 |
| `dws` | `dws_fulfillment_daily` | 1 下单业务日（订单去重） | `order_purchase_date` | `order_purchase_date` (增量) | 616 |
| `dws` | `dws_review_daily` | 1 评价创建日（最新评去重） | `review_creation_date` | `review_creation_date` (增量) | 636 |
| `dws` | `dws_order_payment_reconciliation` | 1 订单（全量 99,441 笔） | `order_id` | 全量对账重算 | 99,441 |
| `ads` | `ads_category_topn` | 1 英文标准化品类 | `category_name_en` | 全量重算 | 74 |
| `ads` | `ads_customer_cohort_retention` | `(cohort_month, age_month)` | `cohort_period_sk` | 全量重算 | 220 |
| `ads` | `ads_seller_performance` | 1 卖家 | `seller_id` | 全量重算 | 3,095 |
| `ads` | `ads_regional_sales` | 1 巴西联邦州（SCD2 归属） | `customer_state` | 全量重算 | 27 |

---

## 如何运行（阶段 1 + 阶段 2）

```bash
# 1. 安装依赖（Python 3.12 + uv）
uv sync --python 3.12 --extra dev

# 2. 下载真实 Olist 9 张原始 CSV 到 data/raw/olist/
uv run python scripts/download_olist.py

# 3. 阶段 1：ODS 入库 + 5 批次 SCD2 快照回放 + Staging/DIM/DWD
uv run python scripts/run_stage1.py

# 4. 阶段 2：全量构建与数据质量校验（含 4 项自定义业务规则测试）
cd warehouse && uv run dbt run --profiles-dir . && uv run dbt test --profiles-dir . && cd ..

# 5. 验证增量加载幂等性与任意历史日期回溯补数
uv run python scripts/verify_idempotency.py

# 6. 输出阶段 2 全量实测指标与 DWD vs DWS/ADS 查询耗时对比
uv run python scripts/run_stage2.py
```

---

## 实测运行记录（全部来自实际执行输出）

### 1. 规模、测试与跑批耗时
- **模型与测试规模**：**26** 个 dbt 模型（9 staging + 2 intermediate + 4 dim + 3 dwd + 4 dws + 4 ads）+ **1** 个 SCD2 snapshot + **168** 项数据质量测试（**167 PASS / 1 WARN / 0 ERROR**，耗时 **0.93s**）。
- **增量幂等与回溯验证**（`scripts/verify_idempotency.py`，覆盖全部 6 张增量表）：
  - 全量基线跑批：**4.23s**；连续 2 次增量空跑（默认 3 天回看窗口）：**3.68s / 3.55s**，0 重复主键、金额校验和 100% 一致；
  - 历史分段冷启动（`<= 2018-06-30`，4.50s）+ 增量追平（`>= 2018-07-01`，4.38s）与一次性全量构建结果比特级一致；
  - 任意历史窗口回溯补数（`2018-05-01..2018-05-31`，5.31s）仅覆盖目标日期分区，0 重复行、全表校验和不变。

### 2. 财务勾稽对账结果（`dws.dws_order_payment_reconciliation`）
| 对账分桶 | 订单数 | 商品+运费金额 (BRL) | 支付实付总额 (BRL) | 差额 (pay - items) | 业务归因 |
| :--- | ---: | ---: | ---: | ---: | :--- |
| `exact_match_within_1cent` | 98,362 | 15,793,088.78 | 15,793,088.11 | -0.67 | 精确一致（占有商品项订单 **99.69%**） |
| `no_items_has_payment` | 775 | 0.00 | 162,591.95 | +162,591.95 | `unavailable`/`canceled` 等无商品项订单（解释总净差 98.35%） |
| `pay_gt_items_over_1brl` | 232 | 25,487.94 | 28,552.70 | +3,064.76 | 分期利息或券差（由 `warn_order_payment_anomalies` 软告警暴露） |
| `minor_rounding_1cent_to_1brl` | 54 | 22,496.68 | 22,500.55 | +3.87 | 舍入微小尾差 |
| `pay_lt_items_over_1brl` | 17 | 2,336.38 | 2,138.81 | -197.57 | 局部少付/折让差异（由软告警暴露） |
| `has_items_no_payment` | 1 | 143.46 | 0.00 | -143.46 | 源库缺失支付流水（1 笔） |

- **跨层 GMV 守恒硬门禁**（`assert_dws_trade_gmv_matches_dwd`）：`dwd_order_items` = `dws_trade_daily` = `ads_category_topn` = `ads_regional_sales` = **15,735,527.03 BRL**（差额 **0.00 BRL**）。

### 3. 核心业务洞察（全部来自 ADS 实测）
- **交易大盘**：有效 GMV **15,735,527.03 BRL**（纯商品 13,494,400.74 + 运费 2,241,126.29），有效订单 **98,199** 笔，客单价 **160.24 BRL**；严格履约 GMV **15,419,773.75 BRL**（96,478 笔）。
- **履约与评价**：有效 SLA 准时送达率 **91.89%**，加权平均配送 **12.56 天**；订单去重后平均评分 **4.086**（4–5 星好评率 **77.07%**，1–2 星差评率 **14.69%**）。
- **品类 Top 3（英文）**：`health_beauty`（9.14%）、`watches_gifts`（8.25%）、`bed_bath_table`（7.88%）。
- **复购与留存**：整体自然人复购率仅 **3.039%**（2,887 / 94,983），月度 Cohort 加权留存 `M+1 = 0.453%`、`M+3 = 0.259%`、`M+6 = 0.230%`，符合低频耐用品商城特征。
- **卖家二八集中度**：Top 5% 卖家（155 家）贡献 **52.71%** GMV；Top 20%（含 Top 5%，共 619 家）贡献 **82.21%** GMV。
- **地区与物流结构**：东南区（4 州）贡献 **64.58%** GMV、平均配送 **10.76 天**、运费占 GMV **13.16%**；北区（7 州）平均配送 **22.61 天**、运费占 GMV 高达 **18.53%**。

### 4. 查询耗时对比（DuckDB 30 次中位耗时：DWD 现场关联 vs DWS/ADS 预汇总）
| 分析查询场景 | DWD 现场关联耗时 | DWS/ADS 预汇总耗时 | 加速比 |
| :--- | ---: | ---: | ---: |
| 月度 GMV 与 AOV 趋势 | 12.03 ms | 0.53 ms | **22.6x** |
| Top 10 英文品类综合评分卡 | 22.63 ms | 0.16 ms | **141.9x** |
| 地区销售 + 履约 + 评分宽表 | 16.95 ms | 0.16 ms | **106.4x** |
