# Olist E-Commerce Offline Data Warehouse + Search Funnel + Semantic Layer NL2SQL

> 本地可运行的电商离线数仓（`ODS → DWD/DIM → DWS → ADS`）+ 合成搜索漏斗主题域 + 语义层与 NL2SQL 项目。
> 技术栈：**dbt Core 1.9 + DuckDB 2.0 + Python 3.12 (`uv`) + GitHub Actions CI**。

## 架构与分层映射（国内数仓规范 ↔ dbt 国际规范）

```text
[Olist 9 Raw CSVs (1.55M rows)]
       │  scripts/ingest_ods.py (all_varchar=true, append _batch_id/_loaded_at/_source_file)
       ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│  ODS Layer (DuckDB schema: `ods`) — 9 raw tables, zero cleaning, replayable  │
└──────────────────────────────────────────────────────────────────────────────┘
       │  dbt models/staging/ (schema: `stg`, materialized: view)
       ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│  Staging (9 views) + Intermediate (2 ephemeral: geo dedup, customer spells)  │
└──────────────────────────────────────────────────────────────────────────────┘
       │  dbt snapshots/ (`snapshots.snap_dim_customers`, SCD2 check + updated_at)
       ▼
┌──────────────────────────────┬───────────────────────────────────────────────┐
│  DIM (schema: `dim`)         │  DWD (schema: `dwd`)                          │
│  - dim_customers (SCD2)      │  - dwd_order_items  (order_id, order_item_id) │
│  - dim_products  (SCD1)      │  - dwd_order_payments (order_id, seq)         │
│  - dim_sellers   (SCD1)      │  - dwd_order_reviews  (review_id, order_id)   │
└──────────────────────────────┴───────────────────────────────────────────────┘
       │  [Stage 2: DWS + ADS + Incremental + Reconciliation Tests]
       │  [Stage 3: Synthetic Search Funnel ODS -> DWD -> DWS -> ADS]
       │  [Stage 4: Semantic Layer Metric Dictionary + Safe NL2SQL + Eval Set]
```

| 国内数仓分层 | dbt 代码目录 | DuckDB Schema | 物化策略 | 职责说明 |
| :--- | :--- | :--- | :--- | :--- |
| **ODS** | `scripts/ingest_ods.py` | `ods` | `table` (全 VARCHAR) | 原样落地、不清洗、追加批次审计列，保留完整可回溯性 |
| **ODS→DWD 过渡** | `warehouse/models/staging/` | `stg` | `view` | 类型强转、字段改名修错、邮编左补零、空串转 NULL |
| **公共复用组件** | `warehouse/models/intermediate/` | `int` | `ephemeral` | 地理坐标去重质心、客户地址连续段切片 |
| **SCD2 快照底表** | `warehouse/snapshots/` | `snapshots` | `snapshot` | `dbt snapshot` 原生拉链开链/闭链 |
| **DIM 维度层** | `warehouse/models/marts/dim/` | `dim` | `table` | 客户(SCD2)、商品(SCD1)、卖家(SCD1)一致性维度 |
| **DWD 明细事实层** | `warehouse/models/marts/dwd/` | `dwd` | `table`（阶段 2 升增量） | 交易项、支付、评价明细事实；异常只标记不删除 |

## 阶段 1 表清单（粒度 / 主键 / 分区与增量键 / 实测行数）

| 层级 | 表名 | 粒度 (Grain) | 主键 (Primary Key) | 分区 / 增量字段 | 实测行数 |
| :--- | :--- | :--- | :--- | :--- | ---: |
| `ods` | `ods_olist_*` (9 张) | 与源 CSV 一一对应 | 保持原始态 | `_loaded_at` / `_batch_id` | 1,550,922 |
| `snapshots` | `snap_dim_customers` | 1 行 = 1 自然人 × 1 地址版本 | `dbt_scd_id` | `dbt_valid_from` | 96,239 |
| `dim` | `dim_customers` | 1 行 = `(customer_unique_id, valid_from)` | `customer_sk` | `valid_from` | 96,239 |
| `dim` | `dim_products` | 1 行 = 1 商品 SKU | `product_id` | `_loaded_at`（全量快照） | 32,951 |
| `dim` | `dim_sellers` | 1 行 = 1 卖家 | `seller_id` | `_loaded_at`（全量快照） | 3,095 |
| `dwd` | `dwd_order_items` | 1 行 = `(order_id, order_item_id)` | `order_item_sk` | `order_purchase_date` | 112,650 |
| `dwd` | `dwd_order_payments` | 1 行 = `(order_id, payment_sequential)` | `order_payment_sk` | `order_purchase_date` | 103,886 |
| `dwd` | `dwd_order_reviews` | 1 行 = `(review_id, order_id)` | `order_review_sk` | `review_creation_date` | 99,224 |

## 如何运行（阶段 1）

```bash
# 1. 安装依赖（Python 3.12 + uv）
uv sync --python 3.12 --extra dev

# 2. 下载真实 Olist 9 张原始 CSV 到 data/raw/olist/
uv run python scripts/download_olist.py

# 3. 一键运行阶段 1 全链路（ODS 入库 -> Staging -> 5 批次 SCD2 快照 -> DIM/DWD -> dbt test）
uv run python scripts/run_stage1.py
```

## 阶段 1 实测运行记录

- **ODS 入库**：9 张表共 **1,550,922** 行，耗时 **0.79s**
- **dbt 资源**：**17** 个模型（9 staging + 2 intermediate + 3 dim + 3 dwd）+ **1** 个 SCD2 snapshot + **84** 项数据质量测试
- **执行耗时**：Staging (9 views) **0.17s**；DIM + DWD (6 tables) **0.62s**；**84/84 tests PASS**（0 WARN / 0 ERROR，耗时 **0.52s**）；含 6 次 snapshot 进程启动的总端到端时长 **35.00s**
- **SCD2 拉链实测**：`96,096` 位自然人共生成 `96,239` 条版本记录，捕捉到 `142` 位真实复购客户跨半年批次改址（`143` 条历史闭链版本，单人最多 `3` 个版本，合法区间 100% 无重叠）
