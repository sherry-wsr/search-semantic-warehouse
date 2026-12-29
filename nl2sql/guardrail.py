"""AST-level SQL Safety Guardrail powered by sqlglot (DuckDB dialect).

Enforces 4 non-negotiable security invariants before any generated SQL touches DuckDB:
1. Read-Only Single Statement: rejects multi-statement SQL (`;`) and any non-SELECT/UNION root.
2. Forbidden Function Blocking: blocks DuckDB file/system/network table functions
   (`read_csv`, `read_parquet`, `glob`, `duckdb_secrets`, `pragma_*`, etc.).
3. Strict Table Whitelist: every physical table reference (excluding CTE aliases) MUST
   exist in the Semantic Layer's `allowed_tables` (`ads.*`, `dws.*`, `dim.dim_date`).
   Access to raw `ods.*`, `snapshots.*`, or `information_schema.*` is denied.
4. Row-Limit Enforcement: injects `LIMIT max_rows` when missing and clamps `LIMIT > max_rows`.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

FORBIDDEN_NODE_TYPES = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Drop,
    exp.Create,
    exp.Alter,
    exp.Command,
    exp.Copy,
    exp.Pragma,
    exp.Transaction,
    exp.Commit,
    exp.Rollback,
    exp.Set,
    exp.Use,
    exp.Attach,
    exp.Detach,
)

FORBIDDEN_FUNCTIONS = {
    "read_csv",
    "read_csv_auto",
    "read_parquet",
    "read_json",
    "read_json_auto",
    "read_ndjson",
    "read_ndjson_auto",
    "read_text",
    "read_blob",
    "parquet_scan",
    "csv_scan",
    "sqlite_scan",
    "sqlite_attach",
    "postgres_scan",
    "postgres_attach",
    "mysql_scan",
    "iceberg_scan",
    "delta_scan",
    "glob",
    "duckdb_secrets",
    "duckdb_settings",
    "duckdb_tables",
    "duckdb_columns",
    "duckdb_databases",
    "duckdb_extensions",
    "duckdb_functions",
    "pragma_database_list",
    "pragma_table_info",
    "pragma_storage_info",
    "current_setting",
    "getenv",
    "http_get",
}


class SQLSafetyError(ValueError):
    """Raised when a SQL statement violates any guardrail rule."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(f"[{code}] {message}")


@dataclass(frozen=True)
class GuardrailResult:
    safe_sql: str
    referenced_tables: list[str]
    limit_applied: int
    warnings: list[str] = field(default_factory=list)


class SQLSafetyGuardrail:
    def __init__(
        self,
        allowed_tables: set[str],
        max_rows: int = 200,
        dialect: str = "duckdb",
    ) -> None:
        self.allowed_tables = {t.lower() for t in allowed_tables}
        self.max_rows = max_rows
        self.dialect = dialect

    def validate_and_rewrite(self, raw_sql: str) -> GuardrailResult:
        sql = (raw_sql or "").strip()
        if not sql:
            raise SQLSafetyError("EMPTY_SQL", "SQL statement is empty.")

        # 1. Parse AST via sqlglot (blocks malformed syntax & detects multi-statement injection)
        try:
            statements = [s for s in sqlglot.parse(sql, read=self.dialect) if s is not None]
        except ParseError as exc:
            raise SQLSafetyError("PARSE_ERROR", f"Failed to parse SQL: {exc}") from exc

        if len(statements) == 0:
            raise SQLSafetyError("EMPTY_SQL", "No executable SQL statement found.")
        if len(statements) > 1:
            raise SQLSafetyError(
                "MULTI_STATEMENT_BLOCKED",
                f"Only a single SELECT statement is allowed (got {len(statements)} statements).",
            )

        stmt = statements[0]

        # 2. Enforce read-only root statement (SELECT or set operation like UNION)
        if not isinstance(stmt, (exp.Select, exp.Union)):
            raise SQLSafetyError(
                "NON_SELECT_BLOCKED",
                f"Only read-only SELECT queries are permitted (blocked: {type(stmt).__name__}).",
            )

        # 3. Walk AST to block any nested write/DDL/command statements or forbidden functions
        for node in stmt.walk():
            if isinstance(node, FORBIDDEN_NODE_TYPES):
                raise SQLSafetyError(
                    "FORBIDDEN_OPERATION",
                    f"Forbidden SQL operation detected in AST: {type(node).__name__}.",
                )
            if isinstance(node, exp.Anonymous):
                fn_name = (node.name or "").lower()
                if fn_name in FORBIDDEN_FUNCTIONS or fn_name.startswith(("read_", "pragma_", "duckdb_")):
                    raise SQLSafetyError(
                        "FORBIDDEN_FUNCTION",
                        f"Function '{fn_name}' is blocked for security reasons.",
                    )
            if isinstance(node, exp.Func):
                fn_name = (node.sql_name() or "").lower()
                if fn_name in FORBIDDEN_FUNCTIONS or fn_name.startswith(("read_", "pragma_", "duckdb_")):
                    raise SQLSafetyError(
                        "FORBIDDEN_FUNCTION",
                        f"Function '{fn_name}' is blocked for security reasons.",
                    )

        # 4. Collect CTE names so they are not mistaken for physical tables
        cte_names = {
            cte.alias_or_name.lower()
            for cte in stmt.find_all(exp.CTE)
            if cte.alias_or_name
        }

        # 5. Enforce table-level whitelist across all physical table references
        referenced: list[str] = []
        for tbl in stmt.find_all(exp.Table):
            tbl_name = (tbl.name or "").lower()
            db_name = (tbl.db or "").lower()
            catalog_name = (tbl.catalog or "").lower()

            if not tbl_name:
                continue
            # Skip table-valued function placeholders or CTE aliases
            if not db_name and not catalog_name and tbl_name in cte_names:
                continue
            if catalog_name:
                raise SQLSafetyError(
                    "EXTERNAL_CATALOG_BLOCKED",
                    f"External catalog access is not permitted: '{catalog_name}.{db_name}.{tbl_name}'.",
                )
            if not db_name:
                raise SQLSafetyError(
                    "UNQUALIFIED_TABLE_BLOCKED",
                    f"Table '{tbl_name}' must be schema-qualified (e.g., ads.<table_name>) and in whitelist.",
                )

            full_name = f"{db_name}.{tbl_name}"
            if full_name not in self.allowed_tables:
                raise SQLSafetyError(
                    "TABLE_NOT_WHITELISTED",
                    f"Access to table '{full_name}' is denied (not in semantic layer whitelist).",
                )
            if full_name not in referenced:
                referenced.append(full_name)

        if not referenced:
            raise SQLSafetyError(
                "NO_WHITELISTED_TABLE",
                "Query must reference at least one whitelisted semantic layer table.",
            )

        # 6. Enforce row limit <= max_rows
        warnings: list[str] = []
        limit_applied = self.max_rows
        limit_node = stmt.args.get("limit")

        if limit_node is None:
            stmt = stmt.limit(self.max_rows)
            warnings.append(f"Injected default LIMIT {self.max_rows}.")
        else:
            expr = limit_node.expression
            if isinstance(expr, exp.Literal) and expr.is_int:
                requested = int(expr.this)
                if requested <= 0:
                    raise SQLSafetyError("INVALID_LIMIT", "LIMIT must be a positive integer.")
                if requested > self.max_rows:
                    stmt.set("limit", exp.Limit(expression=exp.Literal.number(self.max_rows)))
                    warnings.append(
                        f"Clamped LIMIT from {requested} to max allowed {self.max_rows}."
                    )
                else:
                    limit_applied = requested
            else:
                # Non-literal LIMIT expression -> wrap safely
                wrapped = exp.select("*").from_(stmt.subquery("_safe_subq")).limit(self.max_rows)
                stmt = wrapped
                warnings.append(f"Wrapped non-literal LIMIT with outer LIMIT {self.max_rows}.")

        safe_sql = stmt.sql(dialect=self.dialect)
        return GuardrailResult(
            safe_sql=safe_sql,
            referenced_tables=referenced,
            limit_applied=limit_applied,
            warnings=warnings,
        )
