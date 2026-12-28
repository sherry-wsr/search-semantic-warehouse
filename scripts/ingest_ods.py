"""ODS Ingestion Script: load the 9 raw Olist CSV files as-is into DuckDB `ods` schema.

Design principles (ODS layer):
1. Zero business cleaning or filtering — preserve raw fidelity for full replayability.
2. Read all columns as VARCHAR (`all_varchar=true`) so numeric-looking codes such as
   Brazilian 5-digit zip prefixes (`01037`) never lose leading zeros during ingestion.
3. Append technical metadata columns to every ODS table:
   - `_batch_id`: ingestion batch identifier (e.g., `20261226_full`)
   - `_loaded_at`: UTC timestamp when the batch was ingested
   - `_source_file`: original CSV filename for lineage and auditability
"""

from __future__ import annotations

import argparse
import time
from datetime import datetime, timezone
from pathlib import Path

import duckdb

ODS_TABLE_MAP: list[tuple[str, str]] = [
    ("ods_olist_customers", "olist_customers_dataset.csv"),
    ("ods_olist_orders", "olist_orders_dataset.csv"),
    ("ods_olist_order_items", "olist_order_items_dataset.csv"),
    ("ods_olist_order_payments", "olist_order_payments_dataset.csv"),
    ("ods_olist_order_reviews", "olist_order_reviews_dataset.csv"),
    ("ods_olist_products", "olist_products_dataset.csv"),
    ("ods_olist_sellers", "olist_sellers_dataset.csv"),
    ("ods_olist_geolocation", "olist_geolocation_dataset.csv"),
    ("ods_olist_product_category_translation", "product_category_name_translation.csv"),
]


def ingest_ods(
    raw_dir: Path,
    db_path: Path,
    batch_id: str | None = None,
) -> dict[str, int]:
    """Ingest all 9 Olist CSV files into DuckDB `ods` schema as raw VARCHAR tables."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    loaded_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    batch_id = batch_id or datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")

    missing = [fn for _, fn in ODS_TABLE_MAP if not (raw_dir / fn).exists()]
    if missing:
        raise FileNotFoundError(
            f"Missing Olist CSVs in {raw_dir}: {missing}. "
            "Run `uv run python scripts/download_olist.py` first."
        )

    t0 = time.perf_counter()
    con = duckdb.connect(str(db_path))
    row_counts: dict[str, int] = {}

    try:
        con.execute("CREATE SCHEMA IF NOT EXISTS ods;")

        for table_name, filename in ODS_TABLE_MAP:
            csv_path = (raw_dir / filename).resolve()
            # Keep every column strictly as raw VARCHAR; only append ODS technical metadata.
            con.execute(
                f"""
                CREATE OR REPLACE TABLE ods.{table_name} AS
                SELECT
                    raw.*,
                    '{batch_id}'::VARCHAR AS _batch_id,
                    TIMESTAMP '{loaded_at}' AS _loaded_at,
                    '{filename}'::VARCHAR AS _source_file
                FROM read_csv(
                    '{csv_path.as_posix()}',
                    header = true,
                    all_varchar = true,
                    quote = '"',
                    escape = '"',
                    strict_mode = false
                ) AS raw;
                """
            )
            cnt = con.execute(f"SELECT COUNT(*) FROM ods.{table_name};").fetchone()[0]
            row_counts[table_name] = cnt
            print(f"  [ODS] ods.{table_name:40s} -> {cnt:>10,d} rows")

        # Record ingestion audit log in ods._ods_ingestion_log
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
        for table_name, filename in ODS_TABLE_MAP:
            con.execute(
                """
                INSERT INTO ods._ods_ingestion_log
                VALUES (?, CAST(? AS TIMESTAMP), ?, ?, ?);
                """,
                [batch_id, loaded_at, table_name, filename, row_counts[table_name]],
            )
    finally:
        con.close()

    elapsed = time.perf_counter() - t0
    print(
        f"ODS ingestion complete: {len(row_counts)} tables, "
        f"{sum(row_counts.values()):,} total rows in {elapsed:.2f}s (batch_id={batch_id})."
    )
    return row_counts


def main() -> None:
    project_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description="Ingest raw Olist CSVs into DuckDB ODS schema.")
    parser.add_argument(
        "--raw-dir",
        type=Path,
        default=project_root / "data" / "raw" / "olist",
        help="Directory containing the 9 Olist CSV files.",
    )
    parser.add_argument(
        "--db-path",
        type=Path,
        default=project_root / "data" / "warehouse.duckdb",
        help="Target DuckDB database path.",
    )
    parser.add_argument(
        "--batch-id",
        type=str,
        default=None,
        help="Optional explicit batch identifier.",
    )
    args = parser.parse_args()
    ingest_ods(raw_dir=args.raw_dir, db_path=args.db_path, batch_id=args.batch_id)


if __name__ == "__main__":
    main()
