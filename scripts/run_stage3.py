"""Stage 3 Metrics Collector & Search Funnel Verification Report.

Reads verified metrics directly from DuckDB (`data/warehouse.duckdb`) across
ODS -> DWD -> DWS -> ADS for the synthetic search funnel subject area and
cross-domain Olist order attribution.
"""

from __future__ import annotations

import statistics
import time
from pathlib import Path

import duckdb

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DB_PATH = PROJECT_ROOT / "data" / "warehouse.duckdb"


def benchmark_query(con: duckdb.DuckDBPyConnection, sql: str, runs: int = 30) -> float:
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
        print("================ STAGE 3 VERIFIED METRICS (SYNTHETIC SEARCH FUNNEL) ================")

        print("\n[1] Search Domain Row Counts by Layer:")
        tables = [
            ("ods", "ods_syn_search_requests"),
            ("ods", "ods_syn_search_impressions"),
            ("ods", "ods_syn_search_clicks"),
            ("dwd", "dwd_syn_search_requests"),
            ("dwd", "dwd_syn_search_order_attribution"),
            ("dws", "dws_syn_search_funnel_daily"),
            ("dws", "dws_syn_search_rank_ctr"),
            ("ads", "ads_syn_search_funnel_monthly"),
            ("ads", "ads_syn_search_category_gap"),
        ]
        for schema, tbl in tables:
            cnt = con.execute(f"SELECT COUNT(*) FROM {schema}.{tbl};").fetchone()[0]
            print(f"  {schema}.{tbl:36s}: {cnt:>10,d}")

        print("\n[2] Overall Search Funnel & Cross-Domain Attribution KPIs:")
        funnel = con.execute(
            """
            SELECT
                COUNT(*) AS requests,
                COUNT(DISTINCT session_id) AS sessions,
                COUNT(DISTINCT customer_unique_id) AS searching_users,
                SUM(CASE WHEN is_zero_result THEN 1 ELSE 0 END) AS zero_res,
                SUM(CASE WHEN NOT is_zero_result THEN 1 ELSE 0 END) AS has_res,
                SUM(CASE WHEN has_click THEN 1 ELSE 0 END) AS clicked_reqs,
                SUM(CASE WHEN is_no_click_with_results THEN 1 ELSE 0 END) AS no_click_with_res,
                SUM(CASE WHEN is_unclicked THEN 1 ELSE 0 END) AS unclicked_reqs,
                SUM(impression_count) AS total_impressions,
                SUM(click_count) AS total_clicks,
                SUM(CASE WHEN has_attributed_order THEN 1 ELSE 0 END) AS converting_searches
            FROM dwd.dwd_syn_search_requests;
            """
        ).fetchone()
        reqs, sess, users, zr, hr, clk_reqs, ncr, unclk, imps, clks, conv = funnel
        print(f"  Search Requests={reqs:,d} | Sessions={sess:,d} | Searching Unique Users={users:,d}")
        print(f"  Zero-Result Rate          = {zr:,d} / {reqs:,d} = {zr/reqs*100:.2f}%")
        print(f"  Request CTR (has click)   = {clk_reqs:,d} / {reqs:,d} = {clk_reqs/reqs*100:.2f}%")
        print(f"  No-Click Rate (has res)   = {ncr:,d} / {hr:,d} = {ncr/hr*100:.2f}% (Overall unclicked={unclk/reqs*100:.2f}%)")
        print(f"  Impression-Level CTR      = {clks:,d} / {imps:,d} = {clks/imps*100:.2f}%")
        print(f"  Search Request CVR        = {conv:,d} / {reqs:,d} = {conv/reqs*100:.2f}% (Click->Order CVR={conv/clk_reqs*100:.2f}%)")

        cross = con.execute(
            """
            WITH site AS (
                SELECT
                    SUM(valid_order_count) AS site_orders,
                    SUM(gmv) AS site_gmv,
                    (SELECT COUNT(DISTINCT customer_unique_id) FROM dwd.dwd_order_items WHERE order_status NOT IN ('canceled','unavailable')) AS site_buyers
                FROM dws.dws_trade_daily
            ),
            attr AS (
                SELECT
                    COUNT(DISTINCT order_id) AS attr_orders,
                    COUNT(*) AS attr_items,
                    COUNT(DISTINCT customer_unique_id) AS attr_buyers,
                    SUM(gross_item_amount) AS attr_gmv,
                    ROUND(AVG(click_to_order_minutes), 1) AS avg_c2o_mins
                FROM dwd.dwd_syn_search_order_attribution
            )
            SELECT site_orders, attr_orders, site_gmv, attr_gmv, site_buyers, attr_buyers, attr_items, avg_c2o_mins
            FROM site, attr;
            """
        ).fetchone()
        s_ord, a_ord, s_gmv, a_gmv, s_buy, a_buy, a_itm, avg_mins = cross
        print(f"  Search Order Penetration  = {a_ord:,d} / {s_ord:,d} = {a_ord/s_ord*100:.2f}%")
        print(f"  Search Buyer Penetration  = {a_buy:,d} / {s_buy:,d} = {a_buy/s_buy*100:.2f}%")
        print(f"  Search-Attributed GMV     = {a_gmv:,.2f} / {s_gmv:,.2f} BRL ({float(a_gmv)/float(s_gmv)*100:.2f}%)")
        print(f"  Attributed Items={a_itm:,d} | Avg Click-to-Order Lead Time={avg_mins:.1f} min")

        print("\n[3] Position Bias (Rank 1..8 Impression CTR & Conversion — dws_syn_search_rank_ctr):")
        ranks = con.execute(
            """
            SELECT rank_position, impression_count, click_count, position_ctr, click_share_pct, attributed_order_count, attributed_gmv
            FROM dws.dws_syn_search_rank_ctr
            ORDER BY rank_position;
            """
        ).fetchall()
        for r in ranks:
            print(
                f"  Rank {r[0]} | imp={r[1]:>7,d} | clk={r[2]:>6,d} | CTR={r[3]*100:>5.2f}% "
                f"(click_share={r[4]*100:>5.2f}%) | orders={r[5]:>5,d} | GMV={r[6]:>11,.2f}"
            )

        print("\n[4] Top 10 Supply-Constrained Opportunity Categories (ads_syn_search_category_gap):")
        top_gaps = con.execute(
            """
            SELECT
                opportunity_rank, category_name_en, catalog_sku_count, search_request_count,
                search_share_pct, gmv_share_pct, demand_sales_share_gap,
                zero_result_rate, search_cvr, searches_per_sku, gap_segment
            FROM ads.ads_syn_search_category_gap
            ORDER BY opportunity_rank
            LIMIT 10;
            """
        ).fetchall()
        for g in top_gaps:
            print(
                f"  #{g[0]:2d} {g[1]:24s} | SKUs={g[2]:>4,d} | srch={g[3]:>6,d} ({g[4]*100:>5.2f}% vs GMV {g[5]*100:>5.2f}%, "
                f"gap={g[6]*100:>+5.2f}pp) | ZR={g[7]*100:>5.2f}% | CVR={g[8]*100:>5.2f}% | {g[10]}"
            )

        print("\n[5] Top 5 Core Over-Performing Categories (Sales Share > Search Share):")
        core_cats = con.execute(
            """
            SELECT
                category_name_en, catalog_sku_count, search_request_count,
                search_share_pct, gmv_share_pct, demand_sales_share_gap,
                zero_result_rate, search_cvr, search_gmv_share
            FROM ads.ads_syn_search_category_gap
            ORDER BY demand_sales_share_gap ASC
            LIMIT 5;
            """
        ).fetchall()
        for c in core_cats:
            print(
                f"  {c[0]:24s} | SKUs={c[1]:>4,d} | srch={c[2]:>6,d} ({c[3]*100:>5.2f}% vs GMV {c[4]*100:>5.2f}%, "
                f"gap={c[5]*100:>+5.2f}pp) | ZR={c[6]*100:>5.2f}% | CVR={c[7]*100:>5.2f}% | srch_GMV_share={c[8]*100:>5.2f}%"
            )

        print("\n[6] Stage 3 Query Latency Comparison (Median ms over 30 runs):")
        dwd_gap_sql = """
            WITH sr AS (
                SELECT query_category_en AS cat, COUNT(*) AS reqs,
                       AVG(CASE WHEN is_zero_result THEN 1.0 ELSE 0.0 END) AS zr,
                       AVG(CASE WHEN has_attributed_order THEN 1.0 ELSE 0.0 END) AS cvr
                FROM dwd.dwd_syn_search_requests GROUP BY 1
            ),
            sa AS (
                SELECT p.category_name_en AS cat, SUM(i.gross_item_amount) AS gmv
                FROM dwd.dwd_order_items i JOIN dim.dim_products p ON i.product_id = p.product_id
                WHERE i.order_status NOT IN ('canceled', 'unavailable')
                GROUP BY 1
            )
            SELECT sr.cat, sr.reqs, sa.gmv, sr.zr, sr.cvr
            FROM sr LEFT JOIN sa ON sr.cat = sa.cat
            ORDER BY sr.reqs DESC LIMIT 10
        """
        ads_gap_sql = """
            SELECT category_name_en, search_request_count, gmv, zero_result_rate, search_cvr
            FROM ads.ads_syn_search_category_gap
            ORDER BY opportunity_rank LIMIT 10
        """
        ms_dwd = benchmark_query(con, dwd_gap_sql)
        ms_ads = benchmark_query(con, ads_gap_sql)
        print(f"  Category Demand vs Sales Gap Top 10 | DWD={ms_dwd:>6.2f} ms -> ADS={ms_ads:>5.2f} ms ({ms_dwd/ms_ads:>5.1f}x faster)")
    finally:
        con.close()


if __name__ == "__main__":
    main()
