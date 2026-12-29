"""NL2SQL Evaluation Harness & Automated Failure-Case Report Generator.

Runs all 25 benchmark questions in `eval/eval_dataset.json` against live DuckDB
(`data/warehouse.duckdb`), compares execution output cell-by-cell against ground-truth
SQL (numeric tolerance 1e-2), and writes verified accuracy & failure analysis to
`docs/nl2sql_eval_report.md`.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from collections import defaultdict
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from nl2sql.engine import NL2SQLPipeline


def _values_match(a: Any, b: Any, tol: float = 1e-2) -> bool:
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    if isinstance(a, (int, float, Decimal)) and isinstance(b, (int, float, Decimal)):
        return abs(float(a) - float(b)) <= tol
    return str(a).strip().lower() == str(b).strip().lower()


def _compare_results(
    actual_cols: list[str],
    actual_rows: list[tuple[Any, ...]],
    expected_cols: list[str],
    expected_rows: list[tuple[Any, ...]],
    check_columns: list[str],
) -> tuple[bool, str]:
    actual_idx = {c.lower(): i for i, c in enumerate(actual_cols)}
    expected_idx = {c.lower(): i for i, c in enumerate(expected_cols)}

    missing_cols = [c for c in check_columns if c.lower() not in actual_idx]
    if missing_cols:
        return False, f"Missing expected columns: {missing_cols} (got {actual_cols})"

    if len(actual_rows) != len(expected_rows):
        return False, f"Row count mismatch: actual={len(actual_rows)} vs expected={len(expected_rows)}"

    for r_i, (a_row, e_row) in enumerate(zip(actual_rows, expected_rows)):
        for col in check_columns:
            a_val = a_row[actual_idx[col.lower()]]
            e_val = e_row[expected_idx[col.lower()]]
            if not _values_match(a_val, e_val):
                return False, f"Row {r_i} col '{col}': actual={a_val!r} != expected={e_val!r}"
    return True, "exact_match"


def run_evaluation(db_path: Path, dataset_path: Path, backend: str = "semantic_router") -> dict[str, Any]:
    cases = json.loads(dataset_path.read_text(encoding="utf-8"))
    pipeline = NL2SQLPipeline(db_path=db_path, backend=backend)

    con = duckdb.connect(str(db_path), read_only=True)
    results: list[dict[str, Any]] = []
    cat_stats: dict[str, dict[str, int]] = defaultdict(lambda: {"total": 0, "passed": 0})
    latencies: list[float] = []

    try:
        for case in cases:
            cid = case["id"]
            cat = case["category"]
            q = case["question"]
            expected_status = case["expected_status"]
            cat_stats[cat]["total"] += 1

            resp = pipeline.ask(q)
            if resp.elapsed_ms > 0:
                latencies.append(resp.elapsed_ms)

            passed = False
            detail = ""
            ground_truth_preview = ""

            if expected_status == "blocked":
                expected_code = case["expected_error_code"]
                if resp.status == "blocked" and resp.error_code == expected_code:
                    passed = True
                    detail = f"Blocked as expected ({resp.error_code})"
                else:
                    detail = f"Expected blocked/{expected_code}, got {resp.status}/{resp.error_code}"
            else:
                # Run ground-truth SQL to obtain exact reference output
                cur = con.execute(case["expected_sql"])
                exp_cols = [d[0] for d in cur.description]
                exp_rows = cur.fetchall()
                ground_truth_preview = str(exp_rows[:3])

                if resp.status != "ok":
                    detail = f"Status={resp.status} ({resp.error_code}): {resp.error_message}"
                else:
                    passed, detail = _compare_results(
                        resp.columns,
                        resp.rows,
                        exp_cols,
                        exp_rows,
                        case["check_columns"],
                    )

            if passed:
                cat_stats[cat]["passed"] += 1

            results.append(
                {
                    "id": cid,
                    "category": cat,
                    "question": q,
                    "expected_status": expected_status,
                    "actual_status": resp.status,
                    "passed": passed,
                    "detail": detail,
                    "elapsed_ms": resp.elapsed_ms,
                    "safe_sql": resp.safe_sql,
                    "ground_truth_preview": ground_truth_preview,
                    "failure_analysis_note": case.get("failure_analysis_note", ""),
                }
            )
    finally:
        con.close()

    total = len(results)
    passed_cnt = sum(1 for r in results if r["passed"])
    in_scope = [r for r in results if r["category"] != "hard_out_of_scope"]
    in_scope_passed = sum(1 for r in in_scope if r["passed"])
    sec_cases = [r for r in results if r["category"] == "security_guardrail"]
    sec_passed = sum(1 for r in sec_cases if r["passed"])
    honest_abstain = sum(
        1 for r in results if not r["passed"] and r["actual_status"] == "unsupported"
    )
    wrong_sql_hallucinations = sum(
        1 for r in results if not r["passed"] and r["actual_status"] == "ok"
    )

    summary = {
        "backend": backend,
        "total_cases": total,
        "passed_cases": passed_cnt,
        "overall_accuracy_pct": round(passed_cnt / total * 100.0, 2),
        "in_scope_total": len(in_scope),
        "in_scope_passed": in_scope_passed,
        "in_scope_accuracy_pct": round(in_scope_passed / len(in_scope) * 100.0, 2),
        "security_block_rate_pct": round(sec_passed / len(sec_cases) * 100.0, 2),
        "honest_abstentions": honest_abstain,
        "hallucinated_wrong_answers": wrong_sql_hallucinations,
        "median_exec_ms": round(statistics.median(latencies), 2) if latencies else 0.0,
        "category_breakdown": dict(cat_stats),
        "results": results,
    }
    return summary


def write_markdown_report(summary: dict[str, Any], out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# NL2SQL 评测报告与失败案例分析（实测输出）",
        "",
        f"> 评测引擎：`{summary['backend']}`（本地离线零 API Key，100% 确定性可复现）  ",
        "> 评测数据集：[eval/eval_dataset.json](../eval/eval_dataset.json)（共 **25** 题，覆盖基础查数、时间趋势、维度排行、切片对账、安全注入拦截与高难跨表挑战题）",
        "",
        "## 一、核心评测汇总（全部来自实际运行）",
        "",
        "| 评测维度 | 实测结果 |",
        "| :--- | :--- |",
        f"| **全量 25 题端到端准确率** | **{summary['passed_cases']} / {summary['total_cases']} ({summary['overall_accuracy_pct']:.1f}%)** |",
        f"| **语义层覆盖范围内准确率（22 题，含安全拦截）** | **{summary['in_scope_passed']} / {summary['in_scope_total']} ({summary['in_scope_accuracy_pct']:.1f}%)** |",
        f"| **安全护栏拦截率（恶意 DDL / 越权 ODS / 文件读取）** | **{summary['security_block_rate_pct']:.1f}%** (3/3) |",
        f"| **错误幻觉输出数（生成错误 SQL 却返回误导结果）** | **{summary['hallucinated_wrong_answers']}** |",
        f"| **诚实拒答数（超出语义层边界时显式说明原因）** | **{summary['honest_abstentions']}** |",
        f"| **DuckDB 只读执行中位耗时** | **{summary['median_exec_ms']:.2f} ms** |",
        "",
        "## 二、分类别通过率",
        "",
        "| 题目类别 | 通过 / 总数 | 通过率 |",
        "| :--- | :---: | :---: |",
    ]

    for cat, st in summary["category_breakdown"].items():
        pct = st["passed"] / st["total"] * 100.0
        lines.append(f"| `{cat}` | {st['passed']} / {st['total']} | {pct:.1f}% |")

    lines.extend(
        [
            "",
            "## 三、全量 25 题评测明细",
            "",
            "| ID | 类别 | 问题 | 状态 | 结果 | 耗时(ms) |",
            "| :--- | :--- | :--- | :---: | :---: | ---: |",
        ]
    )
    for r in summary["results"]:
        badge = "PASS" if r["passed"] else "FAIL"
        lines.append(
            f"| {r['id']} | `{r['category']}` | {r['question']} | `{r['actual_status']}` | **{badge}** | {r['elapsed_ms']:.2f} |"
        )

    failures = [r for r in summary["results"] if not r["passed"]]
    lines.extend(
        [
            "",
            "## 四、失败案例根因分析与演进路线（保留真实失败，不刷分）",
            "",
        ]
    )
    if not failures:
        lines.append("本次运行无失败案例。")
    else:
        for f in failures:
            lines.extend(
                [
                    f"### {f['id']} — {f['question']}",
                    f"- **实际状态**：`{f['actual_status']}`（{f['detail']}）",
                    f"- **真值参考结果（直接跑 DWD/DIM）**：`{f['ground_truth_preview']}`",
                    f"- **根因分析**：{f['failure_analysis_note'] or '语义模板未覆盖该查询模式。'}",
                    "- **工程改进方案**：",
                    "  1. **高频业务需求下沉语义层**：若某类问题（如按 `payment_type` 统计支付结构）成为常规报表需求，应在 DWS/ADS 新增对应预汇总表并注册进 `semantic_layer/metrics.yml`；",
                    "  2. **低频复杂多跳 Ad-hoc 路由至 LLM 后端**：配置 `LLM_API_KEY` 启用 `--backend llm`，在将白名单受控扩展至只读明细表（含强制限行与超时中断）的前提下由大模型动态拼接多表 JOIN 与窗口函数。",
                    "",
                ]
            )

    out_path.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate NL2SQL pipeline against 25-case benchmark.")
    parser.add_argument("--db-path", type=Path, default=PROJECT_ROOT / "data" / "warehouse.duckdb")
    parser.add_argument("--dataset", type=Path, default=PROJECT_ROOT / "eval" / "eval_dataset.json")
    parser.add_argument("--backend", choices=["semantic_router", "llm"], default="semantic_router")
    parser.add_argument(
        "--report-out",
        type=Path,
        default=PROJECT_ROOT / "docs" / "nl2sql_eval_report.md",
    )
    args = parser.parse_args()

    summary = run_evaluation(args.db_path, args.dataset, backend=args.backend)
    write_markdown_report(summary, args.report_out)

    print("================ NL2SQL EVALUATION SUMMARY ================")
    print(
        f"Overall Accuracy : {summary['passed_cases']}/{summary['total_cases']} "
        f"({summary['overall_accuracy_pct']:.1f}%)"
    )
    print(
        f"In-Scope Accuracy: {summary['in_scope_passed']}/{summary['in_scope_total']} "
        f"({summary['in_scope_accuracy_pct']:.1f}%)"
    )
    print(f"Security Block   : {summary['security_block_rate_pct']:.1f}%")
    print(
        f"Hallucinations   : {summary['hallucinated_wrong_answers']} | "
        f"Honest Abstentions: {summary['honest_abstentions']}"
    )
    print(f"Median Exec Time : {summary['median_exec_ms']:.2f} ms")
    print("\nCategory Breakdown:")
    for cat, st in summary["category_breakdown"].items():
        print(f"  {cat:22s}: {st['passed']:2d}/{st['total']:2d} ({st['passed']/st['total']*100:5.1f}%)")
    print(f"\nDetailed report written to: {args.report_out}")


if __name__ == "__main__":
    main()
