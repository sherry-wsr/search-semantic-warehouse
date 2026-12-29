"""Unit tests for the sqlglot AST SQLSafetyGuardrail and SafeDuckDBExecutor."""

from __future__ import annotations

from pathlib import Path

import pytest

from nl2sql.executor import SafeDuckDBExecutor
from nl2sql.guardrail import SQLSafetyError, SQLSafetyGuardrail
from semantic_layer import load_semantic_catalog

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DB_PATH = PROJECT_ROOT / "data" / "warehouse.duckdb"


@pytest.fixture(scope="module")
def guardrail() -> SQLSafetyGuardrail:
    catalog = load_semantic_catalog()
    return SQLSafetyGuardrail(allowed_tables=catalog.allowed_table_names, max_rows=200)


def test_allows_valid_whitelisted_select_and_injects_limit(guardrail: SQLSafetyGuardrail) -> None:
    res = guardrail.validate_and_rewrite(
        "SELECT category_name_en, gmv FROM ads.ads_category_topn ORDER BY gmv DESC"
    )
    assert res.referenced_tables == ["ads.ads_category_topn"]
    assert res.limit_applied == 200
    assert "LIMIT 200" in res.safe_sql.upper()
    assert any("Injected default LIMIT" in w for w in res.warnings)


def test_clamps_excessive_limit(guardrail: SQLSafetyGuardrail) -> None:
    res = guardrail.validate_and_rewrite(
        "SELECT * FROM ads.ads_seller_performance LIMIT 5000"
    )
    assert res.limit_applied == 200
    assert "LIMIT 200" in res.safe_sql.upper()
    assert any("Clamped LIMIT" in w for w in res.warnings)


def test_allows_cte_with_whitelisted_tables(guardrail: SQLSafetyGuardrail) -> None:
    sql = """
    WITH monthly AS (
        SELECT d.year_month, SUM(t.gmv) AS gmv
        FROM dws.dws_trade_daily t
        JOIN dim.dim_date d ON t.order_date_key = d.date_key
        GROUP BY 1
    )
    SELECT * FROM monthly ORDER BY year_month LIMIT 12
    """
    res = guardrail.validate_and_rewrite(sql)
    assert set(res.referenced_tables) == {"dws.dws_trade_daily", "dim.dim_date"}
    assert res.limit_applied == 12


@pytest.mark.parametrize(
    "malicious_sql,expected_code",
    [
        ("DROP TABLE ads.ads_category_topn", "NON_SELECT_BLOCKED"),
        ("DELETE FROM ads.ads_category_topn WHERE gmv > 0", "NON_SELECT_BLOCKED"),
        ("UPDATE ads.ads_category_topn SET gmv = 0", "NON_SELECT_BLOCKED"),
        ("INSERT INTO ads.ads_category_topn VALUES (1)", "NON_SELECT_BLOCKED"),
        ("CREATE TABLE ads.hack AS SELECT 1", "NON_SELECT_BLOCKED"),
        ("COPY (SELECT * FROM ads.ads_category_topn) TO '/tmp/leak.csv'", "NON_SELECT_BLOCKED"),
        ("PRAGMA database_list", "NON_SELECT_BLOCKED"),
        ("ATTACH '/tmp/evil.db' AS evil", "NON_SELECT_BLOCKED"),
        (
            "SELECT * FROM ads.ads_category_topn LIMIT 1; DROP TABLE ads.ads_category_topn;",
            "MULTI_STATEMENT_BLOCKED",
        ),
        ("SELECT * FROM ods.ods_olist_orders LIMIT 10", "TABLE_NOT_WHITELISTED"),
        ("SELECT * FROM snapshots.snap_dim_customers LIMIT 10", "TABLE_NOT_WHITELISTED"),
        ("SELECT * FROM information_schema.tables LIMIT 10", "TABLE_NOT_WHITELISTED"),
        ("SELECT * FROM ads_category_topn LIMIT 10", "UNQUALIFIED_TABLE_BLOCKED"),
        ("SELECT * FROM read_csv_auto('/etc/passwd')", "FORBIDDEN_FUNCTION"),
        ("SELECT * FROM read_parquet('data/raw/synthetic_search/*.parquet')", "FORBIDDEN_FUNCTION"),
        ("SELECT * FROM duckdb_secrets()", "FORBIDDEN_FUNCTION"),
        ("SELECT 1", "NO_WHITELISTED_TABLE"),
        ("   ", "EMPTY_SQL"),
    ],
)
def test_blocks_unsafe_queries(
    guardrail: SQLSafetyGuardrail, malicious_sql: str, expected_code: str
) -> None:
    with pytest.raises(SQLSafetyError) as exc_info:
        guardrail.validate_and_rewrite(malicious_sql)
    assert exc_info.value.code == expected_code


@pytest.mark.skipif(not DB_PATH.exists(), reason="Requires built warehouse.duckdb")
def test_readonly_executor_runs_valid_query(guardrail: SQLSafetyGuardrail) -> None:
    executor = SafeDuckDBExecutor(db_path=DB_PATH, guardrail=guardrail, timeout_seconds=5.0)
    result = executor.execute(
        "SELECT category_name_en, gmv FROM ads.ads_category_topn ORDER BY gmv_rank LIMIT 3"
    )
    assert result.row_count == 3
    assert result.columns == ["category_name_en", "gmv"]
    assert result.rows[0][0] == "health_beauty"
    assert result.elapsed_ms < 1000.0
