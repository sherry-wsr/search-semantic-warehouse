"""Stage 2 Metrics Collector & Query Latency Benchmark (DWD vs DWS/ADS).

Reads verified numbers directly from DuckDB (`data/warehouse.duckdb`) so every
metric cited in README.md and resume bullets comes strictly from actual runs.
"""

from __future__ import annotations

import statistics
import time
from pathlib import Path

import duckdb

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DB_PATH = PROJECT_ROOT / "data" / "warehouse.duckdb"


def benchmark_query(con: duckdb.DuckDBPyConnection, sql: str, runs: int = 30) -> float:
    # Warm-up 2 runs then measure median ms over `runs` iterations
    for _ in range(2):
        con.execute(sql).fetchall()
    latencies_ms = []
    for _ in range(runs):
        t0 = time.perf_counter()
        con.execute(sql).fetchall()
        latencies_ms.append((time.perf_counter() - t0) * 1000.0)
    return statistics.median(latencies_ms)


def main() -> None:
    con = duckdb.connect(str(DB_PATH), read_only=True)
    try:
        print("================ STAGE 2 VERIFIED METRICS ================")

        print("\n[1] Row Counts Across All Mart Layers:")
        tables = [
            ("dim", "dim_date"),
            ("dim", "dim_customers"),
            ("dim", "dim_products"),
            ("dim", "dim_sellers"),
            ("dwd", "dwd_order_items"),
            ("dwd", "dwd_order_payments"),
            ("dwd", "dwd_order_reviews"),
            ("dws", "dws_trade_daily"),
            ("dws", "dws_fulfillment_daily"),
            ("dws", "dws_review_daily"),
            ("dws", "dws_order_payment_reconciliation"),
            ("ads", "ads_category_topn"),
            ("ads", "ads_customer_cohort_retention"),
            ("ads", "ads_seller_performance"),
            ("ads", "ads_regional_sales"),
        ]
        for schema, tbl in tables:
            cnt = con.execute(f"SELECT COUNT(*) FROM {schema}.{tbl};").fetchone()[0]
            print(f"  {schema}.{tbl:36s}: {cnt:>10,d}")

        print("\n[2] Trade, Fulfillment & Review Headline KPIs (from DWS):")
        trade = con.execute(
            """
            SELECT
                SUM(gmv) AS total_gmv,
                SUM(merchandise_gmv) AS total_merch_gmv,
                SUM(freight_amount) AS total_freight,
                SUM(delivered_gmv) AS total_delivered_gmv,
                SUM(valid_order_count) AS total_valid_orders,
                SUM(delivered_order_count) AS total_delivered_orders,
                ROUND(SUM(gmv) / SUM(valid_order_count), 2) AS overall_aov
            FROM dws.dws_trade_daily;
            """
        ).fetchone()
        print(
            f"  Valid GMV={trade[0]:,.2f} BRL (Merchandise={trade[1]:,.2f}, Freight={trade[2]:,.2f}) | "
            f"Delivered GMV={trade[3]:,.2f} BRL"
        )
        print(
            f"  Valid Orders={trade[4]:,d} | Delivered Orders={trade[5]:,d} | Overall AOV={trade[6]:,.2f} BRL"
        )

        sla = con.execute(
            """
            SELECT
                SUM(valid_sla_order_count) AS sla_orders,
                SUM(on_time_order_count) AS on_time_orders,
                ROUND(CAST(SUM(on_time_order_count) AS DOUBLE) / SUM(valid_sla_order_count), 4) AS on_time_rate,
                ROUND(SUM(avg_delivery_days * valid_sla_order_count) / SUM(valid_sla_order_count), 2) AS weighted_avg_days,
                SUM(logistics_anomaly_order_count) AS anom_orders
            FROM dws.dws_fulfillment_daily;
            """
        ).fetchone()
        print(
            f"  Fulfillment SLA: valid_sla_orders={sla[0]:,d}, on_time_rate={sla[2]*100:.2f}%, "
            f"weighted_avg_delivery_days={sla[3]:.2f}d, logistics_anomaly_orders={sla[4]:,d}"
        )

        rev = con.execute(
            """
            SELECT
                SUM(raw_review_row_count) AS raw_rows,
                SUM(reviewed_order_count) AS reviewed_orders,
                ROUND(SUM(avg_review_score * reviewed_order_count) / SUM(reviewed_order_count), 3) AS weighted_avg_score,
                ROUND(CAST(SUM(positive_review_count) AS DOUBLE) / SUM(reviewed_order_count), 4) AS pos_rate,
                ROUND(CAST(SUM(negative_review_count) AS DOUBLE) / SUM(reviewed_order_count), 4) AS neg_rate
            FROM dws.dws_review_daily;
            """
        ).fetchone()
        print(
            f"  Reviews: raw_rows={rev[0]:,d}, deduped_reviewed_orders={rev[1]:,d}, "
            f"avg_score={rev[2]:.3f}, positive(4-5*)={rev[3]*100:.2f}%, negative(1-2*)={rev[4]*100:.2f}%"
        )

        print("\n[3] Order vs Payment Financial Reconciliation (dws_order_payment_reconciliation):")
        recon_rows = con.execute(
            """
            SELECT
                reconciliation_bucket,
                COUNT(*) AS order_cnt,
                ROUND(SUM(items_gross_amount), 2) AS items_amt,
                ROUND(SUM(payment_total_amount), 2) AS pay_amt,
                ROUND(SUM(amount_diff), 2) AS diff_amt
            FROM dws.dws_order_payment_reconciliation
            GROUP BY 1
            ORDER BY 2 DESC;
            """
        ).fetchall()
        for r in recon_rows:
            print(
                f"  {r[0]:30s} | orders={r[1]:>6,d} | items={r[2]:>13,.2f} | pay={r[3]:>13,.2f} | diff={r[4]:>+11,.2f}"
            )

        print("\n[4] ADS Top 10 English Categories (ads_category_topn):")
        top_cats = con.execute(
            """
            SELECT gmv_rank, category_name_en, gmv, gmv_share_pct, valid_order_count, avg_review_score, on_time_delivery_rate
            FROM ads.ads_category_topn
            WHERE is_top10_gmv
            ORDER BY gmv_rank;
            """
        ).fetchall()
        for c in top_cats:
            print(
                f"  #{c[0]:2d} {c[1]:24s} | GMV={c[2]:>11,.2f} ({c[3]*100:>5.2f}%) | "
                f"orders={c[4]:>5,d} | score={c[5]:.2f} | on_time={c[6]*100:.1f}%"
            )

        print("\n[5] ADS Customer Cohort Retention Highlights (ads_customer_cohort_retention):")
        cohort_hl = con.execute(
            """
            SELECT
                months_since_first_order,
                COUNT(*) AS cohorts,
                ROUND(SUM(retained_customers) * 100.0 / SUM(cohort_size), 3) AS weighted_retention_pct
            FROM ads.ads_customer_cohort_retention
            WHERE months_since_first_order IN (0, 1, 2, 3, 6, 12)
            GROUP BY 1
            ORDER BY 1;
            """
        ).fetchall()
        for m in cohort_hl:
            print(f"  M+{m[0]:<2d} across {m[1]:>2d} cohorts -> weighted retention = {m[2]:.3f}%")

        repeat_rate = con.execute(
            """
            WITH cust_orders AS (
                SELECT customer_unique_id, COUNT(DISTINCT order_id) AS cnt
                FROM dwd.dwd_order_items
                WHERE order_status NOT IN ('canceled', 'unavailable')
                GROUP BY 1
            )
            SELECT
                COUNT(*) AS total_buyers,
                SUM(CASE WHEN cnt >= 2 THEN 1 ELSE 0 END) AS repeat_buyers,
                ROUND(SUM(CASE WHEN cnt >= 2 THEN 1 ELSE 0 END) * 100.0 / COUNT(*), 3) AS repeat_pct
            FROM cust_orders;
            """
        ).fetchone()
        print(f"  Overall Repeat Buyer Rate: {repeat_rate[1]:,d} / {repeat_rate[0]:,d} = {repeat_rate[2]:.3f}%")

        print("\n[6] ADS Seller Tiers (ads_seller_performance):")
        tiers = con.execute(
            """
            SELECT seller_tier, COUNT(*) AS sellers, ROUND(SUM(gmv), 2) AS tier_gmv,
                   ROUND(SUM(gmv) * 100.0 / (SELECT SUM(gmv) FROM ads.ads_seller_performance), 2) AS gmv_pct
            FROM ads.ads_seller_performance
            GROUP BY 1
            ORDER BY 3 DESC;
            """
        ).fetchall()
        for t in tiers:
            print(f"  {t[0]:18s} | sellers={t[1]:>4,d} | GMV={t[2]:>13,.2f} ({t[3]:>5.2f}%)")

        print("\n[7] ADS Regional Sales Summary by Macro-Region (ads_regional_sales):")
        regs = con.execute(
            """
            SELECT
                customer_region,
                COUNT(*) AS states,
                SUM(valid_order_count) AS orders,
                ROUND(SUM(gmv), 2) AS gmv,
                ROUND(SUM(gmv) * 100.0 / (SELECT SUM(gmv) FROM ads.ads_regional_sales), 2) AS share_pct,
                ROUND(SUM(freight_amount) * 100.0 / SUM(gmv), 2) AS freight_pct,
                ROUND(SUM(avg_delivery_days * valid_order_count) / SUM(valid_order_count), 2) AS w_delivery_days
            FROM ads.ads_regional_sales
            GROUP BY 1
            ORDER BY 4 DESC;
            """
        ).fetchall()
        for rg in regs:
            print(
                f"  {rg[0]:12s} ({rg[1]} states) | orders={rg[2]:>6,d} | GMV={rg[3]:>13,.2f} ({rg[4]:>5.2f}%) | "
                f"freight/GMV={rg[5]:>5.2f}% | avg_delivery={rg[6]:>5.2f}d"
            )

        print("\n[8] Query Latency Comparison (Median ms over 30 runs — Raw/DWD Joins vs Pre-Aggregated DWS/ADS):")
        benchmarks = [
            (
                "Monthly GMV & AOV trend",
                """
                SELECT strftime(i.order_purchase_date, '%Y-%m') AS ym,
                       SUM(i.gross_item_amount) AS gmv,
                       COUNT(DISTINCT i.order_id) AS orders,
                       SUM(i.gross_item_amount) / COUNT(DISTINCT i.order_id) AS aov
                FROM dwd.dwd_order_items i
                WHERE i.order_status NOT IN ('canceled', 'unavailable')
                GROUP BY 1 ORDER BY 1
                """,
                """
                SELECT d.year_month, SUM(t.gmv) AS gmv, SUM(t.valid_order_count) AS orders,
                       SUM(t.gmv) / SUM(t.valid_order_count) AS aov
                FROM dws.dws_trade_daily t
                JOIN dim.dim_date d ON t.order_date_key = d.date_key
                GROUP BY 1 ORDER BY 1
                """,
            ),
            (
                "Top 10 English Categories Scorecard",
                """
                SELECT p.category_name_en,
                       SUM(i.gross_item_amount) AS gmv,
                       COUNT(DISTINCT i.order_id) AS orders,
                       AVG(r.review_score) AS avg_score
                FROM dwd.dwd_order_items i
                JOIN dim.dim_products p ON i.product_id = p.product_id
                LEFT JOIN dwd.dwd_order_reviews r ON i.order_id = r.order_id AND r.is_latest_order_review
                WHERE i.order_status NOT IN ('canceled', 'unavailable')
                GROUP BY 1 ORDER BY 2 DESC LIMIT 10
                """,
                """
                SELECT category_name_en, gmv, valid_order_count, avg_review_score
                FROM ads.ads_category_topn
                WHERE is_top10_gmv
                ORDER BY gmv_rank
                """,
            ),
            (
                "Regional Sales + Delivery + Review Scorecard",
                """
                SELECT c.customer_region, c.customer_state,
                       SUM(i.gross_item_amount) AS gmv,
                       AVG(i.delivery_days_actual) AS avg_days,
                       AVG(r.review_score) AS avg_score
                FROM dwd.dwd_order_items i
                JOIN dim.dim_customers c ON i.customer_sk = c.customer_sk
                LEFT JOIN dwd.dwd_order_reviews r ON i.order_id = r.order_id AND r.is_latest_order_review
                WHERE i.order_status NOT IN ('canceled', 'unavailable')
                GROUP BY 1, 2 ORDER BY 3 DESC
                """,
                """
                SELECT customer_region, customer_state, gmv, avg_delivery_days, avg_review_score
                FROM ads.ads_regional_sales
                ORDER BY state_gmv_rank
                """,
            ),
        ]
        for label, dwd_sql, mart_sql in benchmarks:
            ms_dwd = benchmark_query(con, dwd_sql)
            ms_mart = benchmark_query(con, mart_sql)
            speedup = ms_dwd / ms_mart if ms_mart > 0 else 0.0
            print(f"  {label:44s} | DWD={ms_dwd:>6.2f} ms -> DWS/ADS={ms_mart:>5.2f} ms ({speedup:>5.1f}x faster)")
    finally:
        con.close()


if __name__ == "__main__":
    main()
