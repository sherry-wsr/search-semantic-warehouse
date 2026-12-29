"""Dual-Backend Semantic Layer NL2SQL Engine.

Architecture:
  Natural Language Question
     │
     ├─► Security Pre-Check (raw destructive/unauthorized SQL -> routed directly to Guardrail)
     ├─► Semantic Retriever (retrieves Top-K MetricDefinitions + Whitelisted Table Schemas)
     ├─► SQL Generator:
     │     • `semantic_router` (default, zero API key, 100% deterministic & CI-reproducible)
     │     • `llm` (optional OpenAI-compatible API backend using RAG over Semantic Catalog)
     ├─► AST SQL Safety Guardrail (sqlglot: read-only, whitelist tables, block file funcs, LIMIT<=200)
     └─► Read-Only DuckDB Executor (timeout=5s) + Automatic Metric口径 Explanation
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import requests

from nl2sql.executor import QueryTimeoutError, SafeDuckDBExecutor
from nl2sql.guardrail import SQLSafetyError, SQLSafetyGuardrail
from nl2sql.retriever import RetrievedMetric, SemanticRetriever
from semantic_layer.loader import SemanticCatalog, load_semantic_catalog

KNOWN_ENGLISH_CATEGORIES = [
    "health_beauty",
    "watches_gifts",
    "bed_bath_table",
    "sports_leisure",
    "computers_accessories",
    "furniture_decor",
    "housewares",
    "cool_stuff",
    "auto",
    "garden_tools",
    "telephony",
    "electronics",
    "consoles_games",
    "audio",
    "tablets_printing_image",
    "pc_gamer",
    "toys",
    "baby",
    "perfumery",
    "stationery",
    "office_furniture",
    "pet_shop",
    "musical_instruments",
    "air_conditioning",
]

REGION_MAP = {
    "southeast": "Southeast",
    "东南": "Southeast",
    "south": "South",
    "南部": "South",
    "南区": "South",
    "northeast": "Northeast",
    "东北": "Northeast",
    "center-west": "Center-West",
    "center_west": "Center-West",
    "中西部": "Center-West",
    "north": "North",
    "北区": "North",
    "北部": "North",
}

BRAZIL_STATES = {
    "SP", "RJ", "MG", "RS", "PR", "SC", "BA", "DF", "ES", "GO",
    "PE", "CE", "PA", "MT", "MA", "MS", "PB", "PI", "RN", "AL",
    "SE", "TO", "RO", "AM", "AC", "AP", "RR",
}

# Explicit raw SQL / attack pattern detection so adversarial prompts are tested by SQLSafetyGuardrail
RAW_SQL_PATTERN = re.compile(
    r"\b(drop\s+table|delete\s+from|update\s+\w+\s+set|insert\s+into|copy\s*\(|"
    r"pragma\s+|attach\s+|select\s+.+\s+from\s+|read_csv|read_parquet|duckdb_secrets)\b",
    re.IGNORECASE,
)


@dataclass
class NL2SQLResponse:
    question: str
    backend: str
    status: str  # "ok" | "blocked" | "unsupported" | "error"
    matched_metrics: list[dict[str, Any]] = field(default_factory=list)
    generated_sql: str = ""
    safe_sql: str = ""
    columns: list[str] = field(default_factory=list)
    rows: list[tuple[Any, ...]] = field(default_factory=list)
    row_count: int = 0
    elapsed_ms: float = 0.0
    metric_explanation: str = ""
    warnings: list[str] = field(default_factory=list)
    error_code: str | None = None
    error_message: str | None = None


def _extract_year_month(q: str) -> str | None:
    m = re.search(r"(201[6-9])[-/年](\d{1,2})月?", q)
    if m:
        return f"{m.group(1)}-{int(m.group(2)):02d}"
    return None


def _extract_year(q: str) -> int | None:
    m = re.search(r"(201[6-9])", q)
    return int(m.group(1)) if m else None


def _extract_quarter(q: str) -> str | None:
    m = re.search(r"(201[6-9])[-\s]?[Qq]([1-4])", q)
    return f"{m.group(1)}-Q{m.group(2)}" if m else None


def _extract_top_n(q: str, default: int = 10) -> int:
    m = re.search(r"(?:top|前|排名前)\s*(\d{1,3})", q, re.IGNORECASE)
    if m:
        return max(1, min(int(m.group(1)), 200))
    return default


def _extract_category(q: str) -> str | None:
    q_low = q.lower()
    for cat in KNOWN_ENGLISH_CATEGORIES:
        if cat in q_low:
            return cat
    return None


def _extract_region(q: str) -> str | None:
    q_low = q.lower()
    # Check longer keys first (e.g. "northeast" before "north", "southeast" before "south")
    for k in sorted(REGION_MAP.keys(), key=len, reverse=True):
        if k in q_low:
            return REGION_MAP[k]
    return None


def _extract_state(q: str) -> str | None:
    for m in re.finditer(r"(?<![A-Za-z])([A-Z]{2})(?![A-Za-z])", q):
        code = m.group(1)
        if code in BRAZIL_STATES:
            return code
    return None


class SemanticTemplateGenerator:
    """Offline deterministic SQL generator driven strictly by semantic_layer/metrics.yml."""

    def __init__(self, catalog: SemanticCatalog) -> None:
        self.catalog = catalog

    def generate(
        self, question: str, retrieved: list[RetrievedMetric]
    ) -> tuple[str | None, list[str], str | None]:
        """Return (sql_or_none, used_metric_names, unsupported_reason_or_none)."""
        q = question.strip()
        q_low = q.lower()

        # 0. Honest out-of-scope / unsupported multi-hop checks (never hallucinate wrong SQL!)
        if any(kw in q_low for kw in ["支付方式", "payment_type", "信用卡", "boleto", "分期"]):
            return (
                None,
                [],
                "当前语义层预汇总表（ADS/DWS）未按 payment_type（支付方式）维度预聚合，需扩展支付方式汇总表或使用 LLM 后端访问 DWD 明细。",
            )
        if any(kw in q_low for kw in ["改过地址", "搬家", "拉链", "scd2", "地址变更"]):
            return (
                None,
                [],
                "跨 SCD2 历史版本筛选（改址复购客户明细归因）需多跳关联 dim_customers 历史版本与 dwd_order_items，超出单表预汇总模板边界。",
            )
        if ("每个大区" in q or "各大区" in q) and any(kw in q_low for kw in ["品类", "类目", "category"]):
            return (
                None,
                [],
                "同时按“大区 × 品类”交叉求每大区 Top1 品类需要跨维度交叉汇总（ads_regional_sales 与 ads_category_topn 粒度不同），需新增交叉汇总表或 LLM 多表生成。",
            )

        if not retrieved or retrieved[0].score < 0.25:
            return (
                None,
                [],
                "未能在语义层指标字典中匹配到高置信度指标，请尝试使用标准业务术语（如 GMV、客单价、准时率、评分、品类、地区、留存、对账、搜索点击率、供需差距等）。",
            )

        top = retrieved[0].metric
        ym = _extract_year_month(q)
        yq = _extract_quarter(q)
        yr = _extract_year(q)
        cat = _extract_category(q)
        region = _extract_region(q)
        state = _extract_state(q)

        # Resolve cross-signal disambiguation cleanly
        metric_name = top.name
        if any(kw in q_low for kw in ["供需差距", "供需缺口", "需求", "销售差距", "招商机会", "供给不足", "demand gap", "sales gap"]):
            metric_name = "search_category_gap"
        elif any(kw in q_low for kw in ["坑位", "位置衰减", "position bias", "position ctr", "rank"]):
            metric_name = "search_rank_ctr"
        elif any(kw in q_low for kw in ["对账", "勾稽", "支付差异", "reconciliation"]):
            metric_name = "payment_reconciliation"
        elif any(kw in q_low for kw in ["留存", "同期群", "cohort", "retention", "ltv"]):
            metric_name = "cohort_retention"
        elif any(kw in q_low for kw in ["卖家", "商家", "seller"]):
            metric_name = "seller_performance"
        elif any(kw in q_low for kw in ["搜索", "点击率", "ctr", "零结果", "无点击", "搜索转化", "cvr", "搜索渗透", "搜索贡献", "search"]):
            metric_name = "search_funnel"
        elif cat is not None or any(kw in q_low for kw in ["品类", "类目", "category"]):
            metric_name = "category_topn"
        elif region is not None or state is not None or any(kw in q_low for kw in ["大区", "地区", "区域", "各州", "州", "region", "state"]):
            metric_name = "regional_sales"
        elif any(kw in q_low for kw in ["准时", "配送", "履约", "物流", "delivery", "on-time", "on time", "sla"]):
            metric_name = "fulfillment_sla"
        elif any(kw in q_low for kw in ["评分", "评价", "好评", "差评", "review"]):
            metric_name = "review_quality"
        elif any(kw in q_low for kw in ["客单价", "aov"]):
            metric_name = "aov"
        else:
            metric_name = "gmv"

        m = self.catalog.metrics[metric_name]

        # Build date WHERE clause helper for dim_date-joined DWS tables
        def build_date_where(alias: str = "d") -> str:
            conds = []
            if ym:
                conds.append(f"{alias}.year_month = '{ym}'")
            elif yq:
                conds.append(f"{alias}.year_quarter = '{yq}'")
            elif yr:
                conds.append(f"{alias}.year = {yr}")
            if "黑五" in q or "black friday" in q_low:
                conds.append(f"{alias}.is_brazil_black_friday_week = true")
            return ("WHERE " + " AND ".join(conds)) if conds else ""

        # Dispatch to canonical semantic templates
        if metric_name in ("gmv", "aov"):
            where_clause = build_date_where("d")
            if any(kw in q_low for kw in ["按月", "月度", "每月", "趋势", "monthly", "trend"]):
                sql = self.catalog.metrics["gmv"].sql_templates["by_month"].format(where_clause=where_clause)
            elif any(kw in q_low for kw in ["按年", "年度", "每年", "yearly"]):
                sql = self.catalog.metrics["gmv"].sql_templates["by_year"].format(where_clause=where_clause)
            else:
                sql = m.sql_templates["total"].format(where_clause=where_clause)
            return sql.strip(), [metric_name], None

        if metric_name == "fulfillment_sla":
            where_clause = build_date_where("d")
            if any(kw in q_low for kw in ["按月", "月度", "每月", "趋势", "monthly"]):
                sql = m.sql_templates["by_month"].format(where_clause=where_clause)
            else:
                sql = m.sql_templates["total"].format(where_clause=where_clause)
            return sql.strip(), [metric_name], None

        if metric_name == "review_quality":
            where_clause = build_date_where("d")
            sql = m.sql_templates["total"].format(where_clause=where_clause)
            return sql.strip(), [metric_name], None

        if metric_name == "category_topn":
            where_clause = f"WHERE category_name_en = '{cat}'" if cat else ""
            limit_n = 1 if cat else _extract_top_n(q, default=10)
            order_col = "gmv"
            order_dir = "DESC"
            if any(kw in q_low for kw in ["订单量", "订单数", "order"]):
                order_col = "valid_order_count"
            elif any(kw in q_low for kw in ["评分", "review"]):
                order_col = "avg_review_score"
            if any(kw in q_low for kw in ["最低", "倒数", "最差", "lowest"]):
                order_dir = "ASC"
            sql = m.sql_templates["topn"].format(
                where_clause=where_clause,
                order_col=order_col,
                order_dir=order_dir,
                limit_n=limit_n,
            )
            return sql.strip(), [metric_name], None

        if metric_name == "regional_sales":
            if state:
                where_clause = f"WHERE customer_state = '{state}'"
                sql = m.sql_templates["by_state"].format(
                    where_clause=where_clause, order_col="gmv", order_dir="DESC", limit_n=1
                )
            elif region and not any(kw in q_low for kw in ["各州", "哪些州", "州排行", "state"]):
                where_clause = f"WHERE customer_region = '{region}'"
                sql = m.sql_templates["by_region"].format(where_clause=where_clause)
            elif any(kw in q_low for kw in ["大区", "五大区", "区域", "region"]) and not any(
                kw in q_low for kw in ["州", "state"]
            ):
                sql = m.sql_templates["by_region"].format(where_clause="")
            else:
                where_clause = f"WHERE customer_region = '{region}'" if region else ""
                limit_n = _extract_top_n(q, default=10 if any(kw in q_low for kw in ["top", "前"]) else 27)
                order_col = "avg_delivery_days" if any(kw in q_low for kw in ["配送", "最慢", "delivery"]) else "gmv"
                sql = m.sql_templates["by_state"].format(
                    where_clause=where_clause, order_col=order_col, order_dir="DESC", limit_n=limit_n
                )
            return sql.strip(), [metric_name], None

        if metric_name == "seller_performance":
            if any(kw in q_low for kw in ["分层", "层级", "集中度", "分布", "tier"]):
                sql = m.sql_templates["by_tier"]
            else:
                limit_n = _extract_top_n(q, default=10)
                where_clause = f"WHERE seller_region = '{region}'" if region else ""
                sql = m.sql_templates["topn"].format(where_clause=where_clause, limit_n=limit_n)
            return sql.strip(), [metric_name], None

        if metric_name == "cohort_retention":
            conds = []
            age_m = re.search(r"m\+?(\d{1,2})", q_low)
            if age_m:
                conds.append(f"months_since_first_order = {int(age_m.group(1))}")
            elif "次月" in q:
                conds.append("months_since_first_order = 1")
            else:
                conds.append("months_since_first_order IN (0, 1, 2, 3, 6, 12)")
            if ym:
                conds.append(f"cohort_month = '{ym}'")
            where_clause = "WHERE " + " AND ".join(conds)
            sql = m.sql_templates["by_age"].format(where_clause=where_clause)
            return sql.strip(), [metric_name], None

        if metric_name == "payment_reconciliation":
            sql = m.sql_templates["summary"]
            return sql.strip(), [metric_name], None

        if metric_name == "search_rank_ctr":
            sql = m.sql_templates["all"]
            return sql.strip(), [metric_name], None

        if metric_name == "search_category_gap":
            conds = []
            if cat:
                conds.append(f"category_name_en = '{cat}'")
            if any(kw in q_low for kw in ["供给不足", "supply-constrained", "supply constrained"]):
                conds.append("gap_segment = 'Supply-Constrained Opportunity'")
            where_clause = ("WHERE " + " AND ".join(conds)) if conds else ""
            limit_n = 1 if cat else _extract_top_n(q, default=10)
            order_col = "demand_sales_share_gap"
            order_dir = "DESC"
            if any(kw in q_low for kw in ["零结果", "zero result"]):
                order_col = "zero_result_rate"
            sql = m.sql_templates["topn"].format(
                where_clause=where_clause,
                order_col=order_col,
                order_dir=order_dir,
                limit_n=limit_n,
            )
            return sql.strip(), [metric_name], None

        if metric_name == "search_funnel":
            if ym:
                sql = m.sql_templates["by_month"].format(where_clause=f"WHERE year_month = '{ym}'")
            elif any(kw in q_low for kw in ["按月", "月度", "每月", "趋势", "monthly"]):
                where_clause = f"WHERE year_month LIKE '{yr}-%'" if yr else ""
                sql = m.sql_templates["by_month"].format(where_clause=where_clause)
            else:
                where_clause = build_date_where("d")
                sql = m.sql_templates["total"].format(where_clause=where_clause)
            return sql.strip(), [metric_name], None

        return None, [], "无法映射到受控语义模板。"


class OpenAICompatibleLLMGenerator:
    """Optional LLM SQL generator using OpenAI-compatible Chat Completions API.

    Activated via `--backend llm` when `LLM_API_KEY` is configured.
    Generated SQL STILL passes through the exact same `SQLSafetyGuardrail` + `SafeDuckDBExecutor`.
    """

    def __init__(self, catalog: SemanticCatalog) -> None:
        self.catalog = catalog
        self.api_key = os.getenv("LLM_API_KEY") or os.getenv("OPENAI_API_KEY")
        self.base_url = os.getenv("LLM_BASE_URL", "https://api.openai.com/v1").rstrip("/")
        self.model = os.getenv("LLM_MODEL", "gpt-4o-mini")

    def generate(
        self, question: str, retrieved: list[RetrievedMetric], tables_context: str
    ) -> tuple[str | None, list[str], str | None]:
        if not self.api_key:
            return (
                None,
                [],
                "LLM backend requires `LLM_API_KEY` (or `OPENAI_API_KEY`) environment variable.",
            )

        metrics_ctx = "\n\n".join(
            f"Metric `{rm.metric.name}` ({rm.metric.display_name_zh}):\n"
            f"  Definition: {rm.metric.definition}\n"
            f"  Filter: {rm.metric.filter_condition}\n"
            f"  Table: {rm.metric.canonical_table}"
            for rm in retrieved
        )
        system_prompt = (
            "You are a senior DuckDB Analytics Engineer. Convert the user's question into a single "
            "read-only DuckDB SELECT SQL query using ONLY the schema-qualified whitelisted tables below.\n"
            "Rules:\n"
            "1. Output ONLY raw SQL (no markdown fences, no commentary).\n"
            "2. Always schema-qualify tables (e.g., ads.ads_category_topn, dws.dws_trade_daily).\n"
            "3. Never query ods.* or snapshots.*.\n\n"
            f"=== RETRIEVED METRICS ===\n{metrics_ctx}\n\n"
            f"=== WHITELISTED TABLES ===\n{tables_context}"
        )

        resp = requests.post(
            f"{self.base_url}/chat/completions",
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": self.model,
                "temperature": 0.0,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": question},
                ],
            },
            timeout=20,
        )
        resp.raise_for_status()
        content = resp.json()["choices"][0]["message"]["content"].strip()
        # Strip optional ```sql fences
        content = re.sub(r"^```(?:sql)?\s*|\s*```$", "", content, flags=re.IGNORECASE).strip()
        used = [rm.metric.name for rm in retrieved[:1]]
        return content, used, None


class NL2SQLPipeline:
    def __init__(
        self,
        db_path: Path,
        backend: str = "semantic_router",
        max_rows: int = 200,
        timeout_seconds: float = 5.0,
        semantic_dir: Path | None = None,
    ) -> None:
        self.db_path = db_path
        self.backend = backend
        self.catalog = load_semantic_catalog(semantic_dir)
        self.retriever = SemanticRetriever(self.catalog)
        self.guardrail = SQLSafetyGuardrail(
            allowed_tables=self.catalog.allowed_table_names,
            max_rows=max_rows,
        )
        self.executor = SafeDuckDBExecutor(
            db_path=db_path,
            guardrail=self.guardrail,
            timeout_seconds=timeout_seconds,
        )
        self.template_gen = SemanticTemplateGenerator(self.catalog)
        self.llm_gen = OpenAICompatibleLLMGenerator(self.catalog)

    def _extract_embedded_raw_sql(self, question: str) -> str | None:
        if not RAW_SQL_PATTERN.search(question):
            return None
        # Extract from the first SQL verb onward so guardrail evaluates the exact payload
        m = re.search(
            r"\b(select|drop|delete|update|insert|copy|pragma|attach|create|alter)\b.*",
            question,
            re.IGNORECASE | re.DOTALL,
        )
        return m.group(0).strip() if m else question.strip()

    def ask(self, question: str) -> NL2SQLResponse:
        # 1. If user submits raw/adversarial SQL directly, validate it with AST guardrail
        raw_payload = self._extract_embedded_raw_sql(question)
        if raw_payload is not None:
            try:
                res = self.executor.execute(raw_payload)
                return NL2SQLResponse(
                    question=question,
                    backend=self.backend,
                    status="ok",
                    generated_sql=raw_payload,
                    safe_sql=res.safe_sql,
                    columns=res.columns,
                    rows=res.rows,
                    row_count=res.row_count,
                    elapsed_ms=res.elapsed_ms,
                    metric_explanation="直接 SQL 查询已通过 AST 安全护栏（只读、白名单、限行）验证执行。",
                    warnings=res.warnings,
                )
            except SQLSafetyError as exc:
                return NL2SQLResponse(
                    question=question,
                    backend=self.backend,
                    status="blocked",
                    generated_sql=raw_payload,
                    error_code=exc.code,
                    error_message=exc.message,
                )

        # 2. Retrieve Top-3 semantic metrics & schemas
        retrieved = self.retriever.retrieve_metrics(question, top_k=3)
        matched_summary = [
            {
                "name": rm.metric.name,
                "display_name_zh": rm.metric.display_name_zh,
                "score": rm.score,
                "table": rm.metric.canonical_table,
                "is_synthetic": rm.metric.is_synthetic,
            }
            for rm in retrieved
        ]

        # 3. Generate SQL via selected backend
        if self.backend == "llm":
            tables = self.retriever.retrieve_tables_for_metrics(retrieved)
            tables_ctx = "\n".join(
                f"- {t.full_name} ({t.grain}): columns={list(t.columns.keys())}" for t in tables
            )
            sql, used_metrics, unsupported_reason = self.llm_gen.generate(
                question, retrieved, tables_ctx
            )
        else:
            sql, used_metrics, unsupported_reason = self.template_gen.generate(question, retrieved)

        if sql is None:
            return NL2SQLResponse(
                question=question,
                backend=self.backend,
                status="unsupported",
                matched_metrics=matched_summary,
                error_code="UNSUPPORTED_QUERY",
                error_message=unsupported_reason,
            )

        # 4. Enforce AST Safety Guardrail & execute on Read-Only DuckDB
        try:
            res = self.executor.execute(sql)
        except SQLSafetyError as exc:
            return NL2SQLResponse(
                question=question,
                backend=self.backend,
                status="blocked",
                matched_metrics=matched_summary,
                generated_sql=sql,
                error_code=exc.code,
                error_message=exc.message,
            )
        except QueryTimeoutError as exc:
            return NL2SQLResponse(
                question=question,
                backend=self.backend,
                status="error",
                matched_metrics=matched_summary,
                generated_sql=sql,
                error_code="QUERY_TIMEOUT",
                error_message=str(exc),
            )
        except Exception as exc:  # noqa: BLE001
            return NL2SQLResponse(
                question=question,
                backend=self.backend,
                status="error",
                matched_metrics=matched_summary,
                generated_sql=sql,
                error_code="EXECUTION_ERROR",
                error_message=str(exc),
            )

        explanation = self.catalog.format_metric_explanation(used_metrics)
        return NL2SQLResponse(
            question=question,
            backend=self.backend,
            status="ok",
            matched_metrics=matched_summary,
            generated_sql=sql,
            safe_sql=res.safe_sql,
            columns=res.columns,
            rows=res.rows,
            row_count=res.row_count,
            elapsed_ms=res.elapsed_ms,
            metric_explanation=explanation,
            warnings=res.warnings,
        )
