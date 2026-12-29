"""Interactive CLI for querying the Olist + Synthetic Search Warehouse via NL2SQL.

Usage:
  uv run python scripts/ask_dw.py "2017年11月的GMV和有效订单量是多少？"
  uv run python scripts/ask_dw.py "品类搜索需求与实际销售差距最大的前5个品类是什么？"
  uv run python scripts/ask_dw.py --backend llm "Top 5 categories by GMV"
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from nl2sql.engine import NL2SQLPipeline


def format_table(columns: list[str], rows: list[tuple]) -> str:
    if not columns:
        return "(no columns)"
    str_rows = [[str(v) for v in r] for r in rows]
    widths = [
        max(len(col), *(len(r[i]) for r in str_rows)) if str_rows else len(col)
        for i, col in enumerate(columns)
    ]
    header = " | ".join(col.ljust(widths[i]) for i, col in enumerate(columns))
    sep = "-+-".join("-" * w for w in widths)
    body = [" | ".join(r[i].ljust(widths[i]) for i in range(len(columns))) for r in str_rows]
    return "\n".join([header, sep, *body])


def main() -> None:
    parser = argparse.ArgumentParser(description="Ask the warehouse in natural language (safe NL2SQL).")
    parser.add_argument("question", type=str, help="Natural language analytics question (ZH or EN).")
    parser.add_argument(
        "--backend",
        choices=["semantic_router", "llm"],
        default="semantic_router",
        help="SQL generation backend (default: semantic_router, zero API key required).",
    )
    parser.add_argument(
        "--db-path",
        type=Path,
        default=PROJECT_ROOT / "data" / "warehouse.duckdb",
        help="Path to DuckDB database.",
    )
    parser.add_argument("--json", action="store_true", help="Output structured JSON.")
    args = parser.parse_args()

    pipeline = NL2SQLPipeline(db_path=args.db_path, backend=args.backend)
    resp = pipeline.ask(args.question)

    if args.json:
        print(
            json.dumps(
                {
                    "question": resp.question,
                    "backend": resp.backend,
                    "status": resp.status,
                    "safe_sql": resp.safe_sql,
                    "columns": resp.columns,
                    "rows": [[str(v) for v in r] for r in resp.rows],
                    "row_count": resp.row_count,
                    "elapsed_ms": resp.elapsed_ms,
                    "metric_explanation": resp.metric_explanation,
                    "error_code": resp.error_code,
                    "error_message": resp.error_message,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return

    print(f"Question : {resp.question}")
    print(f"Status   : {resp.status} (backend={resp.backend}, {resp.elapsed_ms:.2f} ms)")
    if resp.status != "ok":
        print(f"Code     : {resp.error_code}")
        print(f"Message  : {resp.error_message}")
        return

    print("\n--- Safe SQL (Validated by sqlglot AST Guardrail) ---")
    print(resp.safe_sql)
    print(f"\n--- Result ({resp.row_count} rows) ---")
    print(format_table(resp.columns, resp.rows[:20]))
    if resp.row_count > 20:
        print(f"... ({resp.row_count - 20} more rows truncated for display)")
    print("\n--- 指标口径说明 (Metric Definition) ---")
    print(resp.metric_explanation)


if __name__ == "__main__":
    main()
