# 指标口径词典（Metric Dictionary — Stage 2）

> 本文档定义数仓 DWS 与 ADS 层所有核心业务指标的**唯一权威口径**（计算公式、粒度、过滤条件、来源表），确保 BI 报表、人工分析与阶段 4 语义层 NL2SQL 共享同一套指标标准。

---

## 一、全局公共口径约定

1. **有效订单（Valid Orders）**：`order_status NOT IN ('canceled', 'unavailable')`（涵盖 `delivered`、`shipped`、`invoiced`、`processing`、`approved`、`created` 且含有效商品项的订单）。
2. **严格履约订单（Delivered Orders）**：`order_status = 'delivered'`。
3. **自然人买家（Unique Buyer）**：统一按 `customer_unique_id` 去重统计，严禁使用单笔订单级的 `customer_id`。
4. **商品类目展示名**：全仓统一展示 `dim_products.category_name_en`（74 个标准英文类目，0 葡语残留，由自定义 dbt test `assert_dim_products_english_categories` 强制门禁）。
5. **订单级评价去重**：评价指标统一过滤 `dwd_order_reviews.is_latest_order_review = true`，消除同一订单多条评价引发的扇出。
6. **有效 SLA 分母**：履约时长与准时率统一过滤 `order_status = 'delivered' AND delivery_days_actual IS NOT NULL AND NOT is_customer_before_carrier`，且先去重至订单粒度避免多件订单被重复加权。

---

## 二、DWS 轻度汇总层指标

| 主题域 | 指标名称 | 字段名 | 来源表 | 粒度 | 公式 / 口径定义 | 过滤条件 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 交易域 | 有效 GMV | `gmv` | `dws.dws_trade_daily` | 日 (`order_purchase_date`) | `SUM(item_price + freight_value)` | `order_status NOT IN ('canceled','unavailable')` |
| 交易域 | 纯商品 GMV | `merchandise_gmv` | `dws.dws_trade_daily` | 日 | `SUM(item_price)` | 同上 |
| 交易域 | 运费总额 | `freight_amount` | `dws.dws_trade_daily` | 日 | `SUM(freight_value)` | 同上 |
| 交易域 | 已签收 GMV | `delivered_gmv` | `dws.dws_trade_daily` | 日 | `SUM(item_price + freight_value)` | `order_status = 'delivered'` |
| 交易域 | 客单价 (AOV) | `aov` | `dws.dws_trade_daily` | 日 | `gmv / valid_order_count` | `valid_order_count > 0` |
| 交易域 | 件单比 | `avg_items_per_order` | `dws.dws_trade_daily` | 日 | `valid_item_count / valid_order_count` | `valid_order_count > 0` |
| 履约域 | 准时送达率 | `on_time_delivery_rate` | `dws.dws_fulfillment_daily` | 日（订单去重） | `on_time_order_count / valid_sla_order_count` | 有效 SLA 分母 |
| 履约域 | 实际配送时长 | `avg_delivery_days` / `median_delivery_days` / `p90_delivery_days` | `dws.dws_fulfillment_daily` | 日（订单去重） | `(order_delivered_customer_ts - order_purchase_ts)`（天） | 有效 SLA 分母 |
| 履约域 | 平均延迟天数 | `avg_delay_days` | `dws.dws_fulfillment_daily` | 日（订单去重） | `AVG(delivery_days_actual - delivery_days_estimated)`（负值表示提前送达） | 有效 SLA 分母 |
| 评价域 | 平均评分 | `avg_review_score` | `dws.dws_review_daily` | 评价创建日 | `AVG(review_score)` | `is_latest_order_review = true` |
| 评价域 | 好评率 | `positive_review_rate` | `dws.dws_review_daily` | 评价创建日 | `COUNT(score IN (4,5)) / reviewed_order_count` | `is_latest_order_review = true` |
| 评价域 | 差评率 | `negative_review_rate` | `dws.dws_review_daily` | 评价创建日 | `COUNT(score IN (1,2)) / reviewed_order_count` | `is_latest_order_review = true` |
| 对账域 | 支付金额差额 | `amount_diff` | `dws.dws_order_payment_reconciliation` | 订单 (`order_id`) | `SUM(payment_value) - SUM(item_price + freight_value)` | 全量 99,441 笔订单 |

---

## 三、ADS 应用指标层口径

| 应用宽表 | 粒度 / 主键 | 核心指标 | 口径说明 |
| :--- | :--- | :--- | :--- |
| `ads.ads_category_topn` | `category_name_en`（74 行） | `gmv`, `gmv_share_pct`, `gmv_rank`, `is_top10_gmv`, `aov`, `avg_review_score`, `on_time_delivery_rate` | 有效订单；评分与准时率按 `(category_name_en, order_id)` 去重后统计；英文品类 100% 覆盖 |
| `ads.ads_customer_cohort_retention` | `(cohort_month, months_since_first_order)` / `cohort_period_sk` | `cohort_size`, `retained_customers`, `retention_rate`, `cohort_period_gmv`, `cumulative_cohort_gmv`, `ltv_to_date` | 以自然人 `customer_unique_id` 首次有效下单月份作为 Cohort；`ltv_to_date = cumulative_cohort_gmv / cohort_size` |
| `ads.ads_seller_performance` | `seller_id`（3,095 行） | `gmv`, `valid_order_count`, `aov`, `on_time_delivery_rate`, `avg_delivery_days`, `avg_review_score`, `negative_review_rate`, `seller_tier` | 保留全量卖家（含无有效成交卖家标为 `No Valid Sales`）；按 GMV 百分位分 `Top 5%` / `Tier 1` / `Tier 2` / `Long Tail` |
| `ads.ads_regional_sales` | `customer_state`（27 行） | `customer_region`, `gmv`, `freight_to_gmv_ratio`, `gmv_share_pct`, `aov`, `avg_delivery_days`, `on_time_delivery_rate`, `avg_review_score` | **通过 SCD2 `customer_sk` 历史时点关联 `dim_customers`**，将订单精确归属至下单当刻的州与大区 |

---

## 四、搜索漏斗主题域指标（Stage 3 — 明确标注为合成数据 `SYNTHETIC DATA`）

> 以下所有搜索埋点表均带有 `syn_search_` 前缀与 `is_synthetic = true` 标记，由 [generate_synthetic_search.py](../scripts/generate_synthetic_search.py)（`seed=42`）基于 Olist 真实 `customer_id`/`product_id`/英文品类生成，严格采用通用搜索业务概念。

### 4.1 跨域归因口径（24h 商品级 Last-Click）
- **匹配条件**：同一自然人（`customer_unique_id`）+ 同一商品（`product_id`）+ 有效订单（`order_status NOT IN ('canceled', 'unavailable')`）+ `order_purchase_ts - INTERVAL '24 hour' <= click_ts <= order_purchase_ts`。
- **防重复归因**：在 `dwd.dwd_syn_search_order_attribution` 中按 `order_item_sk` 去重取 `click_ts DESC` 最近一次点击（`unique` 约束保证零重复归因）。
- **时间基准对齐**：
  - 搜索漏斗比率（CTR / 零结果率 / 无点击率 / Search CVR）按 **`search_date`** 归集；
  - 跨域渗透率与搜索贡献 GMV 占比按 **`order_purchase_date`** 对齐全站 `dws_trade_daily`，消除跨午夜窗口导致的单日占比 >100% 失真。

### 4.2 搜索漏斗与跨域指标明细

| 指标名称 | 字段名 | 来源表 | 粒度 | 公式 / 口径定义 |
| :--- | :--- | :--- | :--- | :--- |
| 零结果率 | `zero_result_rate` | `dws_syn_search_funnel_daily` / `ads_syn_search_funnel_monthly` | 日 / 月 | `COUNT(result_count = 0) / COUNT(*)` |
| 请求点击率 (Request CTR) | `search_ctr` | 同上 | 日 / 月 | `COUNT(click_count > 0) / COUNT(*)` |
| 曝光点击率 (Impression CTR) | `impression_ctr` | 同上 | 日 / 月 | `SUM(click_count) / SUM(impression_count)` |
| 有结果无点击率 | `no_click_rate_with_results` | 同上 | 日 / 月 | `COUNT(result_count > 0 AND click_count = 0) / COUNT(result_count > 0)` |
| 广义无点击率 | `overall_unclicked_rate` | 同上 | 日 / 月 | `COUNT(click_count = 0) / COUNT(*)` |
| 搜索请求转化率 (Search CVR) | `search_cvr` | 同上 | 日 / 月 | `COUNT(has_attributed_order) / COUNT(*)` |
| 点击下单转化率 | `click_to_order_cvr` | 同上 | 日 / 月 | `COUNT(has_attributed_order) / COUNT(click_count > 0)` |
| 搜索订单渗透率 | `search_order_penetration` | 同上 | 日 / 月（下单日基准） | `search_attributed_order_count / total_site_valid_orders` |
| 搜索贡献 GMV | `search_attributed_gmv` | `dws_syn_search_funnel_daily` / `ads_syn_search_category_gap` | 日 / 月 / 品类 | 24h Last-Click 归因订单项的 `SUM(gross_item_amount)` |
| 搜索贡献 GMV 占比 | `search_gmv_share` | 同上 | 日 / 月 / 品类 | `search_attributed_gmv / total_site_gmv` |
| 坑位点击率 (Position CTR) | `position_ctr` | `dws.dws_syn_search_rank_ctr` | 坑位 (`rank_position` 1..8) | `click_count / impression_count` |
| 品类供需占比差 | `demand_sales_share_gap` | `ads.ads_syn_search_category_gap` | 英文品类（74 行） | `search_share_pct - gmv_share_pct`（正值表示搜索需求高于实际销售份额） |
| 单 SKU 承载搜索量 | `searches_per_sku` | `ads.ads_syn_search_category_gap` | 英文品类 | `search_request_count / catalog_sku_count` |
