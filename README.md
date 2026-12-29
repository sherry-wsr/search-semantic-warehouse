# Olist E-Commerce Offline Data Warehouse + Search Funnel + Semantic Layer NL2SQL

> 本地可一键运行的完整数据工程作品集：**电商离线数仓（`ODS → DWD/DIM → DWS → ADS`）+ 合成搜索漏斗主题域（Synthetic Data）+ 语义层与安全只读 NL2SQL + 评测基准与 GitHub Actions CI**。  
> 技术栈：**dbt Core 1.9 + DuckDB 2.0 + Python 3.12 (`uv`) + sqlglot AST + pytest + GitHub Actions**。

---

## 一、全链路系统架构（国内数仓分层 ↔ dbt 国际规范）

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
       │  dbt models/marts/dws/ (schema: `dws`, 按日 delete+insert + 财务对账 / 坑位衰减)
       ▼
┌─────────────────────────────────────────────────────────────────────────────────────────┐
│  DWS 主题预汇总层 (schema: `dws`)                                                       │
│  - dws_trade_daily (616) / dws_fulfillment_daily (616) / dws_review_daily (636)         │
│  - dws_order_payment_reconciliation (99,441 全量订单 vs 支付财务勾稽)                    │
│  - dws_syn_search_funnel_daily (684, 跨午夜双基准对齐) / dws_syn_search_rank_ctr (8 坑位) │
└─────────────────────────────────────────────────────────────────────────────────────────┘
       │  dbt models/marts/ads/ (schema: `ads`, 业务指标宽表 — 100% 英文品类标准化)
       ▼
┌─────────────────────────────────────────────────────────────────────────────────────────┐
│  ADS 应用指标层 (schema: `ads`)                                                         │
│  - ads_category_topn (74)               - ads_customer_cohort_retention (220)           │
│  - ads_seller_performance (3,095)       - ads_regional_sales (27, SCD2 历史州归属)       │
│  - ads_syn_search_funnel_monthly (25)   - ads_syn_search_category_gap (74, 供需差距)     │
└─────────────────────────────────────────────────────────────────────────────────────────┘
       │  semantic_layer/ (13 whitelisted tables + 12 metrics YAML)
       ▼
┌─────────────────────────────────────────────────────────────────────────────────────────┐
│  Semantic Layer + Safe NL2SQL (`nl2sql/` + `scripts/ask_dw.py` + `eval/eval_dataset.json`)│
│  自然语言 → 混合语义检索 → 双引擎 SQL 生成(离线语义路由 / LLM) → sqlglot AST 安全护栏      │
│  (只读 / 表白名单 / 禁文件函数 / LIMIT<=200) → DuckDB 只读超时执行 → 结果 + 指标口径说明  │
└─────────────────────────────────────────────────────────────────────────────────────────┘
```

### 分层映射关系

| 国内数仓分层 | dbt / 工程目录 | DuckDB Schema | 物化策略 | 职责边界 |
| :--- | :--- | :--- | :--- | :--- |
| **ODS** | `scripts/ingest_*ods.py` | `ods` | `table`（全 VARCHAR） | 原样落地、不清洗、保留 2.5 万+ 前导零邮编、追加 `_batch_id/_loaded_at/_is_synthetic` |
| **Staging** | `warehouse/models/staging/` | `stg` | `view` | 类型强转（金额 `DECIMAL(12,2)`）、修错改名、邮编左补零 |
| **Intermediate** | `warehouse/models/intermediate/` | `int` | `ephemeral` | 100 万行地理坐标中位数去重（剔除 31 条国境外漂移点）、客户连续地址段切片 |
| **Snapshots** | `warehouse/snapshots/` | `snapshots` | `snapshot` | `dbt snapshot`（`check + updated_at`）实现客户地址 SCD2 拉链 |
| **DIM** | `warehouse/models/marts/dim/` | `dim` | `table` | 日期、客户（SCD2）、商品（100% 英文类目）、卖家共享一致性维度 |
| **DWD** | `warehouse/models/marts/dwd/` | `dwd` | `incremental` (`delete+insert`) | 最细粒度事实表；异常只打标不删除；搜索 24h Last-Click 归因 |
| **DWS** | `warehouse/models/marts/dws/` | `dws` | `incremental` / `table` | 交易/履约/评价/搜索日度轻度汇总 + 全量订单财务对账表 + 坑位位置衰减 |
| **ADS** | `warehouse/models/marts/ads/` | `ads` | `table` | 面向 BI 与语义层 NL2SQL 的 6 张业务宽表 |
| **Semantic / AI** | `semantic_layer/`, `nl2sql/` | 只读访问白名单 | YAML + Python | 结构化指标字典、AST 安全校验与双引擎 NL2SQL |

> **合成数据声明**：搜索主题域全部表均以 `syn_search_` 命名并携带 `is_synthetic = true` 标记，由 [scripts/generate_synthetic_search.py](scripts/generate_synthetic_search.py)（`seed=42`）生成，仅使用通用搜索漏斗概念（`session → query → impression → click`），引用真实 Olist `customer_id`/`product_id`/英文品类并在下单前生成点击，严格用于跨域一致性维度建模与归因验证。

---

## 二、全仓表清单（粒度 / 主键 / 分区与增量键 / 实测行数）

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
| `dwd` | `dwd_syn_search_requests` (合成) | 1 次搜索请求 | `search_id` | `search_date` (增量, `-1d` 回看) | 347,321 |
| `dwd` | `dwd_syn_search_order_attribution` | 1 搜索归因订单商品项 | `order_item_sk` | `order_purchase_date` | 62,439 |
| `dws` | `dws_trade_daily` | 1 下单业务日 | `order_purchase_date` | `order_purchase_date` (增量) | 616 |
| `dws` | `dws_fulfillment_daily` | 1 下单业务日（订单去重） | `order_purchase_date` | `order_purchase_date` (增量) | 616 |
| `dws` | `dws_review_daily` | 1 评价创建日（最新评去重） | `review_creation_date` | `review_creation_date` (增量) | 636 |
| `dws` | `dws_order_payment_reconciliation` | 1 订单（全量 99,441 笔） | `order_id` | 全量对账重算 | 99,441 |
| `dws` | `dws_syn_search_funnel_daily` (合成) | 1 业务日（搜索/下单双基准） | `biz_date` | `biz_date` (增量, `-1d` 回看) | 684 |
| `dws` | `dws_syn_search_rank_ctr` (合成) | 1 搜索结果坑位 (`1..8`) | `rank_position` | 全量重算 | 8 |
| `ads` | `ads_category_topn` | 1 英文标准化品类 | `category_name_en` | 全量重算 | 74 |
| `ads` | `ads_customer_cohort_retention` | `(cohort_month, age_month)` | `cohort_period_sk` | 全量重算 | 220 |
| `ads` | `ads_seller_performance` | 1 卖家 | `seller_id` | 全量重算 | 3,095 |
| `ads` | `ads_regional_sales` | 1 巴西联邦州（SCD2 归属） | `customer_state` | 全量重算 | 27 |
| `ads` | `ads_syn_search_funnel_monthly` (合成) | 1 月 (`YYYY-MM`) | `year_month` | 全量重算 | 25 |
| `ads` | `ads_syn_search_category_gap` (合成) | 1 英文品类（供需差距） | `category_name_en` | 全量重算 | 74 |

相关文档：[指标口径词典](docs/metrics_dictionary.md) · [NL2SQL 评测与失败案例分析](docs/nl2sql_eval_report.md) · [简历 Bullet 草稿](docs/resume_bullets.md)。

---

## 三、核心建模取舍与工程亮点

1. **ODS 全 `VARCHAR` 保真 vs 类型自动推断**：实测 `customers`（23,995 行）和 `sellers`（1,027 行）存在大量以 `0` 开头的巴西邮编（如 `03984`），ODS 强制 `all_varchar=true` 并在 Staging 显式 `LPAD(..., 5, '0')`，避免静默丢失前导零导致维表关联失败。
2. **SCD2 拉链表 vs 全量快照**：`dim_customers`（96,096 自然人）采用 `dbt snapshot`（`strategy='check'` + `updated_at='profile_updated_at'`），仅在地址真实变更时开新链（膨胀率仅 **0.15%**，捕捉 **142 位真实客户改址**，支持历史时点归属）；中小维表 `dim_products`/`dim_sellers` 采用 SCD1 全量快照，兼顾存储与关联性能。
3. **DWD 异常“只标记不删除” + 分级质量门禁**：保留 `carrier < approved`（1,551 行）、`missing_delivery_ts`（8 行）、`payment_value <= 0`（9 行）等全部原始流水并显式打标；订单 vs 支付对账采用 **ERROR 阈值门禁（≥99.0% 一致率）+ WARN 差异明细告警（精准暴露 249 笔 >1 BRL 差异订单）**。
4. **跨域归因防重复与跨午夜对齐**：独立建 `dwd_syn_search_order_attribution`（主键 `order_item_sk` 唯一保证零重复归因），`dws_syn_search_funnel_daily` 将搜索 CVR 按搜索日归集、将渗透率/GMV 占比按下单日对齐，并在增量宏增加 `extra_start_lookback_days=1` 解决 24h 归因窗口跨日回刷漏数（经 8 表幂等验证捕获并修复 5,457.93 BRL 边界问题）。
5. **语义层 + AST 级 NL2SQL 安全边界**：用 `sqlglot` AST 静态拦截非 SELECT、多语句注入、非白名单表（禁止访问 `ods.*`/`snapshots.*`）及 `read_csv`/`read_parquet` 文件函数，强制 `LIMIT 200` + 只读 DuckDB 5s 超时中断；超出语义层边界的复杂多跳查询显式拒答（**0 幻觉错误答案**）。

---

## 四、如何运行（端到端复现）

```bash
# 1. 安装依赖（Python 3.12 + uv）
uv sync --python 3.12 --extra dev

# 2. 下载真实 Olist 9 张 CSV 并构建阶段 1（ODS + 5 批次 SCD2 快照 + Staging/DIM/DWD）
uv run python scripts/download_olist.py
uv run python scripts/run_stage1.py

# 3. 生成确定性合成搜索日志（seed=42）并入库 ODS
uv run python scripts/generate_synthetic_search.py --seed 42
uv run python scripts/ingest_search_ods.py --batch-id stage3_syn_seed42

# 4. 全量运行 dbt build + 全仓 252 项数据质量校验
cd warehouse && uv run dbt run --profiles-dir . && uv run dbt test --profiles-dir . && cd ..

# 5. 运行 8 表增量幂等验证与阶段 2/3 量化指标报告
uv run python scripts/verify_idempotency.py
uv run python scripts/run_stage2.py
uv run python scripts/run_stage3.py

# 6. 体验安全 NL2SQL 命令行与 25 题标准评测集（零 API Key 本地直接运行）
uv run python scripts/ask_dw.py "2017年11月的GMV和有效订单量是多少？"
uv run python scripts/ask_dw.py "品类搜索需求与实际销售差距最大的前5个品类是什么？"
uv run python scripts/eval_nl2sql.py

# 7. 运行全部单元测试与 CI 轻量全链路自检
uv run pytest -v
uv run python scripts/generate_ci_fixture.py --run-pipeline
```

> 可选启用真实 LLM 后端（走同一套 `sqlglot` AST 安全护栏）：
> ```bash
> LLM_API_KEY=<your_key> LLM_BASE_URL=https://api.openai.com/v1 LLM_MODEL=gpt-4o-mini \
>   uv run python scripts/ask_dw.py --backend llm "Top 5 categories by GMV"
> ```

---

## 五、全项目实测量化结果汇总（全部来自真实运行输出）

- **数仓资产与测试**：**35** 个 dbt 模型 + **1** 个 SCD2 Snapshot + **252** 项 dbt 测试（**251 PASS / 1 WARN / 0 ERROR**，耗时 **1.51s**）+ **30** 项 Python 单元测试（**30/30 PASS**，0.29s）。
- **跨层金额守恒**：
  - 交易域 GMV：`dwd_order_items` = `dws_trade_daily` = `ads_category_topn` = `ads_regional_sales` = **15,735,527.03 BRL**（差额 **0.00 BRL**）。
  - 搜索归因 GMV：`dwd_syn_search_order_attribution` = `dws_syn_search_funnel_daily` = `ads_syn_search_category_gap` = **8,894,422.24 BRL**（差额 **0.00 BRL**，占全站 GMV **56.52%**）。
- **财务对账**（99,441 笔全量订单）：双端精确一致（≤0.01 BRL）**98,362** 笔（**99.69%**）；775 笔无商品项有支付订单（+162,591.95 BRL）解释总净差 98.35%；249 笔 >1 BRL 差异由 `warn_order_payment_anomalies` 暴露。
- **增量幂等验证**（8 张增量表）：全量基线 **5.55s**，连续重跑 **3.59s / 3.41s**，分段冷启动+追平 **4.59s**，任意历史窗口回溯 **4.80s**，全部 **0 重复主键、比特级校验和一致**。
- **查询耗时对比（DuckDB 30 次中位耗时：DWD 现场关联 vs DWS/ADS 预汇总）**：
  - 月度 GMV 与 AOV 趋势：**12.03 ms → 0.53 ms（22.6x 加速）**
  - Top 10 英文品类评分卡：**22.63 ms → 0.16 ms（141.9x 加速）**
  - 地区销售 + 履约 + 评分宽表：**16.95 ms → 0.16 ms（106.4x 加速）**
  - 品类搜索需求 vs 销售差距 Top 10：**6.37 ms → 0.32 ms（19.9x 加速）**
- **NL2SQL 评测基准（25 题，详见 [docs/nl2sql_eval_report.md](docs/nl2sql_eval_report.md)）**：
  - 全量端到端准确率：**22 / 25（88.0%）**；语义层覆盖内准确率：**22 / 22（100.0%）**
  - 安全护栏拦截率：**100.0%（3/3）**；错误幻觉答案：**0**；诚实拒答高难跨表越界题：**3**（`Q23`/`Q24`/`Q25`，含真值与根因分析）
  - 只读 DuckDB 执行中位耗时：**0.97 ms**
