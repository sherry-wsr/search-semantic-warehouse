"""ODS Ingestion Script for Synthetic Search Funnel Logs (3 tables -> DuckDB `ods` schema).

Mirrors the Olist ODS ingestion pattern:
1. Land raw telemetry columns as VARCHAR strings (formatted ISO timestamps, no business filtering).
2. Append technical audit columns `_batch_id`, `_loaded_at`, `_source_file`, and `_is_synthetic = 'true'`
   so every downstream layer explicitly distinguishes synthetic search data from real Olist data.
3. Log ingestion counts in `ods._ods_ingestion_log`.
"""

from __future__ import annotations

import argparse
import time
from datetime import datetime, timezone
from pathlib import Path

import duckdb


def ingest_search_ods(
    raw_dir: Path,
    db_path: Path,
    batch_id: str | None = None,
) -> dict[str, int]:
    loaded_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    batch_id = batch_id or f"syn_search_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}"

    req_file = (raw_dir / "syn_search_requests.parquet").resolve()
    imp_file = (raw_dir / "syn_search_impressions.parquet").resolve()
    clk_file = (raw_dir / "syn_search_clicks.parquet").resolve()

    for p in (req_file, imp_file, clk_file):
        if not p.exists():
            raise FileNotFoundError(
                f"Missing synthetic search file: {p}. "
                "Run `uv run python scripts/generate_synthetic_search.py` first."
            )

    t0 = time.perf_counter()
    con = duckdb.connect(str(db_path))
    row_counts: dict[str, int] = {}

    try:
        con.execute("CREATE SCHEMA IF NOT EXISTS ods;")

        # 1. ods_syn_search_requests (raw VARCHAR fields + ISO UTC timestamp string)
        con.execute(
            f"""
            CREATE OR REPLACE TABLE ods.ods_syn_search_requests AS
            SELECT
                CAST(search_id AS VARCHAR) AS search_id,
                CAST(session_id AS VARCHAR) AS session_id,
                CAST(customer_id AS VARCHAR) AS customer_id,
                strftime(to_timestamp(search_epoch_s) AT TIME ZONE 'UTC', '%Y-%m-%d %H:%M:%S') AS search_timestamp,
                CAST(query_text AS VARCHAR) AS query_text,
                CAST(query_category_en AS VARCHAR) AS query_category_en,
                CAST(result_count AS VARCHAR) AS result_count,
                CAST(device_type AS VARCHAR) AS device_type,
                'true'::VARCHAR AS _is_synthetic,
                '{batch_id}'::VARCHAR AS _batch_id,
                TIMESTAMP '{loaded_at}' AS _loaded_at,
                'syn_search_requests.parquet'::VARCHAR AS _source_file
            FROM read_parquet('{req_file.as_posix()}');
            """
        )

        # 2. ods_syn_search_impressions
        con.execute(
            f"""
            CREATE OR REPLACE TABLE ods.ods_syn_search_impressions AS
            SELECT
                CAST(search_id AS VARCHAR) AS search_id,
                CAST(product_id AS VARCHAR) AS product_id,
                CAST(rank_position AS VARCHAR) AS rank_position,
                'true'::VARCHAR AS _is_synthetic,
                '{batch_id}'::VARCHAR AS _batch_id,
                TIMESTAMP '{loaded_at}' AS _loaded_at,
                'syn_search_impressions.parquet'::VARCHAR AS _source_file
            FROM read_parquet('{imp_file.as_posix()}');
            """
        )

        # 3. ods_syn_search_clicks
        con.execute(
            f"""
            CREATE OR REPLACE TABLE ods.ods_syn_search_clicks AS
            SELECT
                CAST(click_id AS VARCHAR) AS click_id,
                CAST(search_id AS VARCHAR) AS search_id,
                CAST(product_id AS VARCHAR) AS product_id,
                CAST(rank_position AS VARCHAR) AS rank_position,
                strftime(to_timestamp(click_epoch_s) AT TIME ZONE 'UTC', '%Y-%m-%d %H:%M:%S') AS click_timestamp,
                'true'::VARCHAR AS _is_synthetic,
                '{batch_id}'::VARCHAR AS _batch_id,
                TIMESTAMP '{loaded_at}' AS _loaded_at,
                'syn_search_clicks.parquet'::VARCHAR AS _source_file
            FROM read_parquet('{clk_file.as_posix()}');
            """
        )

        con.execute(
            """
            CREATE TABLE IF NOT EXISTS ods._ods_ingestion_log (
                batch_id VARCHAR,
                loaded_at TIMESTAMP,
                table_name VARCHAR,
                source_file VARCHAR,
                row_count BIGINT
            );
            """
        )

        for tbl, fn in [
            ("ods_syn_search_requests", "syn_search_requests.parquet"),
            ("ods_syn_search_impressions", "syn_search_impressions.parquet"),
            ("ods_syn_search_clicks", "syn_search_clicks.parquet"),
        ]:
            cnt = con.execute(f"SELECT COUNT(*) FROM ods.{tbl};").fetchone()[0]
            row_counts[tbl] = cnt
            print(f"  [ODS-SYN] ods.{tbl:36s} -> {cnt:>10,d} rows")
            con.execute(
                """
                INSERT INTO ods._ods_ingestion_log
                VALUES (?, CAST(? AS TIMESTAMP), ?, ?, ?);
                """,
                [batch_id, loaded_at, tbl, fn, cnt],
            )
    finally:
        con.close()

    elapsed = time.perf_counter() - t0
    print(
        f"Synthetic Search ODS ingestion complete: {len(row_counts)} tables, "
        f"{sum(row_counts.values()):,} total rows in {elapsed:.2f}s (batch_id={batch_id})."
    )
    return row_counts


def main() -> None:
    project_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description="Ingest synthetic search parquet files into DuckDB ODS schema.")
    parser.add_argument("--raw-dir", type=Path, default=project_root / "data" / "raw" / "synthetic_search")
    parser.add_argument("--db-path", type=Path, default=project_root / "data" / "warehouse.duckdb")
    parser.add_argument("--batch-id", type=str, default=None)
    args = parser.parse_args()
    ingest_search_ods(raw_dir=args.raw_dir, db_path=args.db_path, batch_id=args.batch_id)


if __name__ == "__main__":
    main()
