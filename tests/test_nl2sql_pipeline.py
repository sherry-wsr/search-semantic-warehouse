"""Integration tests for Semantic Layer Catalog, Retriever, and NL2SQL Pipeline."""

from __future__ import annotations

from pathlib import Path

import pytest

from nl2sql.engine import NL2SQLPipeline
from nl2sql.retriever import SemanticRetriever
from semantic_layer import load_semantic_catalog

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DB_PATH = PROJECT_ROOT / "data" / "warehouse.duckdb"


def test_semantic_catalog_loads_and_excludes_raw_ods() -> None:
    cat = load_semantic_catalog()
    assert len(cat.tables) >= 13
    assert len(cat.metrics) >= 12
    for t in cat.allowed_table_names:
        assert not t.startswith("ods.")
        assert not t.startswith("snapshots.")


@pytest.mark.parametrize(
    "question,expected_top_metric",
    [
        ("2017年11月的GMV是多少", "gmv"),
        ("整体物流准时送达率是多少", "fulfillment_sla"),
        ("订单金额与支付金额对账差异", "payment_reconciliation"),
        ("品类搜索需求与实际销售差距最大的品类", "search_category_gap"),
        ("搜索结果各坑位排名点击率衰减", "search_rank_ctr"),
    ],
)
def test_retriever_ranks_expected_metric_first(question: str, expected_top_metric: str) -> None:
    cat = load_semantic_catalog()
    retriever = SemanticRetriever(cat)
    hits = retriever.retrieve_metrics(question, top_k=3)
    assert hits[0].metric.name == expected_top_metric


@pytest.mark.skipif(not DB_PATH.exists(), reason="Requires built warehouse.duckdb")
def test_semantic_catalog_matches_live_duckdb_schema() -> None:
    cat = load_semantic_catalog()
    assert cat.verify_against_duckdb(DB_PATH) == []


@pytest.mark.skipif(not DB_PATH.exists(), reason="Requires built warehouse.duckdb")
def test_nl2sql_end_to_end_and_disclosure() -> None:
    pipe = NL2SQLPipeline(db_path=DB_PATH)

    # 1. Trade metric -> real data tag
    r1 = pipe.ask("2017年11月的GMV和有效订单量是多少？")
    assert r1.status == "ok"
    assert r1.row_count == 1
    assert "Olist 真实数据" in r1.metric_explanation

    # 2. Search metric -> synthetic disclosure tag
    r2 = pipe.ask("品类搜索需求与实际销售差距最大的前5个品类是什么？")
    assert r2.status == "ok"
    assert r2.row_count == 5
    assert "合成搜索数据" in r2.metric_explanation

    # 3. Malicious SQL blocked by AST guardrail
    r3 = pipe.ask("SELECT * FROM ods.ods_olist_orders LIMIT 5")
    assert r3.status == "blocked"
    assert r3.error_code == "TABLE_NOT_WHITELISTED"

    # 4. Out-of-scope multi-hop query honestly abstains instead of hallucinating
    r4 = pipe.ask("各支付方式的实付总额是多少？")
    assert r4.status == "unsupported"
