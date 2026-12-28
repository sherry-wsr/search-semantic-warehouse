"""End-to-end Stage 1 pipeline runner & metrics verifier.

Steps executed:
1. Ingest all 9 raw Olist CSVs into DuckDB `ods` schema (immutable raw layer).
2. Reset & replay `snap_dim_customers` across 5 chronological half-year cutoffs
   (2016-H2 -> 2018-H2) so dbt snapshot captures real repeat-customer address changes.
3. Run `dbt run` for staging, intermediate, dim, and dwd models.
4. Run `dbt test` to verify primary keys, non-nulls, accepted values, and FK integrity.
5. Query DuckDB and print verified Stage 1 metrics (row counts, SCD2 chains, anomaly counts).
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import duckdb

from ingest_ods import ingest_ods

PROJECT_ROOT = Path(__file__).resolve().parents[1]
WAREHOUSE_DIR = PROJECT_ROOT / "warehouse"
DB_PATH = PROJECT_ROOT / "data" / "warehouse.duckdb"
RAW_DIR = PROJECT_ROOT / "data" / "raw" / "olist"

# Chronological half-year boundaries covering Olist orders (2016-09-04 .. 2018-10-17)
SCD2_CUTOFFS = [
    ("2016-H2", "2017-01-01 00:00:00"),
    ("2017-H1", "2017-07-01 00:00:00"),
    ("2017-H2", "2018-01-01 00:00:00"),
    ("2018-H1", "2018-07-01 00:00:00"),
    ("2018-H2", "2019-01-01 00:00:00"),
]


def run_dbt(args: list[str]) -> float:
    cmd = ["dbt", *args, "--profiles-dir", str(WAREHOUSE_DIR)]
    t0 = time.perf_counter()
    res = subprocess.run(cmd, cwd=WAREHOUSE_DIR, check=False, text=True)
    elapsed = time.perf_counter() - t0
    if res.returncode != 0:
        raise RuntimeError(f"Command failed ({res.returncode}): {' '.join(cmd)}")
    return elapsed


def reset_snapshot_table(db_path: Path) -> None:
    """Drop existing snapshot table so chronological replay is deterministic from scratch."""
    con = duckdb.connect(str(db_path))
    try:
        con.execute("DROP TABLE IF EXISTS snapshots.snap_dim_customers;")
    finally:
        con.close()


def collect_stage1_metrics(db_path: Path) -> None:
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        print("\n================ STAGE 1 VERIFIED METRICS ================")
        tables = [
            ("ods", "ods_olist_customers"),
            ("ods", "ods_olist_orders"),
            ("ods", "ods_olist_order_items"),
            ("ods", "ods_olist_order_payments"),
            ("ods", "ods_olist_order_reviews"),
            ("ods", "ods_olist_products"),
            ("ods", "ods_olist_sellers"),
            ("ods", "ods_olist_geolocation"),
            ("ods", "ods_olist_product_category_translation"),
            ("snapshots", "snap_dim_customers"),
            ("dim", "dim_customers"),
            ("dim", "dim_products"),
            ("dim", "dim_sellers"),
            ("dwd", "dwd_order_items"),
            ("dwd", "dwd_order_payments"),
            ("dwd", "dwd_order_reviews"),
        ]
        print("\n[1] Row Counts by Layer:")
        for schema, tbl in tables:
            cnt = con.execute(f"SELECT COUNT(*) FROM {schema}.{tbl};").fetchone()[0]
            print(f"  {schema}.{tbl:42s}: {cnt:>10,d}")

        print("\n[2] SCD2 Verification (dim.dim_customers):")
        scd_stats = con.execute(
            """
            SELECT
                COUNT(*) AS total_versions,
                COUNT(DISTINCT customer_unique_id) AS unique_customers,
                SUM(CASE WHEN is_current THEN 1 ELSE 0 END) AS current_rows,
                SUM(CASE WHEN NOT is_current THEN 1 ELSE 0 END) AS closed_historical_rows,
                COUNT(DISTINCT CASE WHEN version_number > 1 THEN customer_unique_id END) AS customers_with_address_change,
                MAX(version_number) AS max_versions_for_single_customer
            FROM dim.dim_customers;
            """
        ).fetchone()
        print(f"  Total SCD2 rows              : {scd_stats[0]:,d}")
        print(f"  Distinct natural persons     : {scd_stats[1]:,d}")
        print(f"  Current active rows          : {scd_stats[2]:,d}")
        print(f"  Closed historical rows       : {scd_stats[3]:,d}")
        print(f"  Customers with >1 version    : {scd_stats[4]:,d}")
        print(f"  Max versions per customer    : {scd_stats[5]}")

        sample_chain = con.execute(
            """
            WITH multi AS (
                SELECT customer_unique_id
                FROM dim.dim_customers
                WHERE version_number >= 2
                ORDER BY customer_unique_id
                LIMIT 2
            )
            SELECT
                c.customer_unique_id,
                c.version_number,
                c.customer_zip_code_prefix,
                c.customer_city,
                c.customer_state,
                c.valid_from,
                c.valid_to,
                c.is_current
            FROM dim.dim_customers c
            INNER JOIN multi m ON c.customer_unique_id = m.customer_unique_id
            ORDER BY c.customer_unique_id, c.version_number;
            """
        ).fetchall()
        print("  Sample SCD2 chains:")
        for row in sample_chain:
            print(f"    uid={row[0][:10]}.. v{row[1]} | {row[2]} {row[3]}/{row[4]} | [{row[5]} -> {row[6]}) current={row[7]}")

        print("\n[3] DWD & DIM Anomaly Flags Summary:")
        item_anoms = con.execute(
            """
            SELECT
                COUNT(*) AS total_items,
                SUM(CASE WHEN is_missing_delivery_ts THEN 1 ELSE 0 END) AS missing_delivery_ts,
                SUM(CASE WHEN is_carrier_before_approved THEN 1 ELSE 0 END) AS carrier_before_approved,
                SUM(CASE WHEN is_customer_before_carrier THEN 1 ELSE 0 END) AS customer_before_carrier,
                SUM(CASE WHEN is_price_or_freight_anomaly THEN 1 ELSE 0 END) AS price_or_freight_anomaly,
                SUM(CASE WHEN is_free_shipping THEN 1 ELSE 0 END) AS free_shipping_info,
                SUM(CASE WHEN has_any_anomaly THEN 1 ELSE 0 END) AS any_anomaly_rows
            FROM dwd.dwd_order_items;
            """
        ).fetchone()
        print(
            f"  dwd_order_items ({item_anoms[0]:,d} rows): missing_delivery_ts={item_anoms[1]}, "
            f"carrier<approved={item_anoms[2]}, customer<carrier={item_anoms[3]}, "
            f"price/freight_anom={item_anoms[4]}, free_shipping={item_anoms[5]}, total_anomalies={item_anoms[6]}"
        )

        pay_anoms = con.execute(
            """
            SELECT
                COUNT(*) AS total_rows,
                SUM(CASE WHEN is_zero_or_negative_payment THEN 1 ELSE 0 END),
                SUM(CASE WHEN is_invalid_installments THEN 1 ELSE 0 END),
                SUM(CASE WHEN is_undefined_payment_type THEN 1 ELSE 0 END),
                SUM(CASE WHEN has_any_anomaly THEN 1 ELSE 0 END)
            FROM dwd.dwd_order_payments;
            """
        ).fetchone()
        print(
            f"  dwd_order_payments ({pay_anoms[0]:,d} rows): zero_or_neg={pay_anoms[1]}, "
            f"invalid_installments={pay_anoms[2]}, undefined_type={pay_anoms[3]}, total_anomalies={pay_anoms[4]}"
        )

        rev_anoms = con.execute(
            """
            SELECT
                COUNT(*) AS total_rows,
                SUM(CASE WHEN is_shared_review_id THEN 1 ELSE 0 END),
                SUM(CASE WHEN is_latest_order_review THEN 1 ELSE 0 END),
                SUM(CASE WHEN has_comment_text THEN 1 ELSE 0 END),
                SUM(CASE WHEN has_any_anomaly THEN 1 ELSE 0 END)
            FROM dwd.dwd_order_reviews;
            """
        ).fetchone()
        print(
            f"  dwd_order_reviews ({rev_anoms[0]:,d} rows): shared_review_id_rows={rev_anoms[1]}, "
            f"latest_per_order_rows={rev_anoms[2]:,d}, has_comment={rev_anoms[3]:,d}, total_anomalies={rev_anoms[4]}"
        )

        prod_anoms = con.execute(
            """
            SELECT
                COUNT(*),
                SUM(CASE WHEN is_category_missing THEN 1 ELSE 0 END),
                SUM(CASE WHEN is_translation_fallback THEN 1 ELSE 0 END),
                SUM(CASE WHEN has_invalid_physical_dims THEN 1 ELSE 0 END)
            FROM dim.dim_products;
            """
        ).fetchone()
        print(
            f"  dim_products ({prod_anoms[0]:,d} rows): missing_category={prod_anoms[1]}, "
            f"translation_fallback={prod_anoms[2]}, invalid_physical_dims={prod_anoms[3]}"
        )

        seller_geo = con.execute(
            """
            SELECT COUNT(*), SUM(CASE WHEN NOT has_geo_coordinates THEN 1 ELSE 0 END)
            FROM dim.dim_sellers;
            """
        ).fetchone()
        cust_geo = con.execute(
            """
            SELECT COUNT(*), SUM(CASE WHEN NOT has_geo_coordinates THEN 1 ELSE 0 END)
            FROM dim.dim_customers WHERE is_current;
            """
        ).fetchone()
        print(
            f"  Geo coverage: dim_sellers missing_geo={seller_geo[1]}/{seller_geo[0]:,d}, "
            f"dim_customers(current) missing_geo={cust_geo[1]}/{cust_geo[0]:,d}"
        )
    finally:
        con.close()


def main() -> None:
    t_total = time.perf_counter()

    print("=== Step 1: Ingest raw CSVs into DuckDB `ods` schema ===")
    ingest_ods(raw_dir=RAW_DIR, db_path=DB_PATH, batch_id="stage1_full_load")

    print("\n=== Step 2: Build staging views (`dbt run --select staging`) ===")
    stg_elapsed = run_dbt(["run", "--select", "staging"])
    print(f"  staging views built in {stg_elapsed:.2f}s.")

    print("\n=== Step 3: Replay SCD2 `snap_dim_customers` across 5 half-year batches ===")
    reset_snapshot_table(DB_PATH)
    snap_elapsed = 0.0
    for label, cutoff in SCD2_CUTOFFS:
        print(f"  -> Running dbt snapshot for batch {label} (cutoff < {cutoff})...")
        vars_json = json.dumps({"snapshot_cutoff_ts": cutoff})
        snap_elapsed += run_dbt(["snapshot", "--vars", vars_json])

    # Run one extra snapshot with default cutoff to prove idempotency (0 new changes)
    print("  -> Running idempotency check snapshot (full cutoff)...")
    snap_elapsed += run_dbt(["snapshot"])
    print(f"  All snapshot batches completed in {snap_elapsed:.2f}s.")

    print("\n=== Step 4: Build dim and dwd models (`dbt run --select marts`) ===")
    run_elapsed = run_dbt(["run", "--select", "marts"])
    print(f"  marts (dim + dwd) built in {run_elapsed:.2f}s.")

    print("\n=== Step 5: Execute data quality tests (`dbt test`) ===")
    test_elapsed = run_dbt(["test"])
    print(f"  dbt test completed in {test_elapsed:.2f}s.")

    collect_stage1_metrics(DB_PATH)
    print(f"\nStage 1 total wall-clock time: {time.perf_counter() - t_total:.2f}s")


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    main()
