"""Read-only DuckDB Executor with wall-clock timeout interruption."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import duckdb

from nl2sql.guardrail import SQLSafetyGuardrail


class QueryTimeoutError(TimeoutError):
    """Raised when a DuckDB query exceeds the configured timeout."""


@dataclass
class QueryResult:
    safe_sql: str
    referenced_tables: list[str]
    columns: list[str]
    rows: list[tuple[Any, ...]]
    row_count: int
    elapsed_ms: float
    warnings: list[str] = field(default_factory=list)


class SafeDuckDBExecutor:
    def __init__(
        self,
        db_path: Path,
        guardrail: SQLSafetyGuardrail,
        timeout_seconds: float = 5.0,
    ) -> None:
        self.db_path = db_path
        self.guardrail = guardrail
        self.timeout_seconds = timeout_seconds

    def execute(self, raw_sql: str) -> QueryResult:
        check = self.guardrail.validate_and_rewrite(raw_sql)

        t0 = time.perf_counter()
        con = duckdb.connect(str(self.db_path), read_only=True)
        timed_out = threading.Event()

        def _interrupt() -> None:
            timed_out.set()
            try:
                con.interrupt()
            except duckdb.Error:
                return

        timer = threading.Timer(self.timeout_seconds, _interrupt)
        timer.start()
        try:
            cursor = con.execute(check.safe_sql)
            columns = [desc[0] for desc in cursor.description] if cursor.description else []
            rows = cursor.fetchall()
        except duckdb.InterruptException as exc:
            if timed_out.is_set():
                raise QueryTimeoutError(
                    f"Query exceeded timeout of {self.timeout_seconds:.1f}s and was interrupted."
                ) from exc
            raise
        finally:
            timer.cancel()
            con.close()

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return QueryResult(
            safe_sql=check.safe_sql,
            referenced_tables=check.referenced_tables,
            columns=columns,
            rows=rows,
            row_count=len(rows),
            elapsed_ms=elapsed_ms,
            warnings=check.warnings,
        )
