"""Pydantic-validated loader & DuckDB schema verifier for the Semantic Layer."""

from __future__ import annotations

from pathlib import Path

import duckdb
import yaml
from pydantic import BaseModel, Field


class TableDefinition(BaseModel):
    full_name: str
    layer: str
    domain: str
    is_synthetic: bool = False
    grain: str
    primary_key: str
    description: str
    columns: dict[str, str] = Field(default_factory=dict)


class MetricDefinition(BaseModel):
    name: str
    display_name_zh: str
    display_name_en: str
    domain: str
    is_synthetic: bool = False
    aliases: list[str] = Field(default_factory=list)
    definition: str
    filter_condition: str
    grain: str
    canonical_table: str
    available_dimensions: list[str] = Field(default_factory=list)
    sql_templates: dict[str, str] = Field(default_factory=dict)


class SemanticCatalog(BaseModel):
    tables: dict[str, TableDefinition]
    metrics: dict[str, MetricDefinition]

    @property
    def allowed_table_names(self) -> set[str]:
        return {name.lower() for name in self.tables.keys()}

    def format_metric_explanation(self, metric_names: list[str]) -> str:
        """Render human-readable metric口径 disclosure for NL2SQL responses."""
        blocks: list[str] = []
        for mname in metric_names:
            m = self.metrics.get(mname)
            if not m:
                continue
            syn_tag = " [合成搜索数据 / Synthetic Data]" if m.is_synthetic else " [Olist 真实数据]"
            blocks.append(
                f"- **{m.display_name_zh} ({m.display_name_en})**{syn_tag}\n"
                f"  - 口径定义：{m.definition}\n"
                f"  - 过滤条件：{m.filter_condition}\n"
                f"  - 粒度与来源表：{m.grain}（主表 `{m.canonical_table}`）"
            )
        return "\n".join(blocks)

    def verify_against_duckdb(self, db_path: Path) -> list[str]:
        """Verify every whitelisted table & declared column exists in live DuckDB."""
        errors: list[str] = []
        con = duckdb.connect(str(db_path), read_only=True)
        try:
            for full_name, tbl in self.tables.items():
                schema, name = full_name.split(".", 1)
                rows = con.execute(
                    """
                    SELECT column_name
                    FROM information_schema.columns
                    WHERE table_schema = ? AND table_name = ?
                    """,
                    [schema, name],
                ).fetchall()
                if not rows:
                    errors.append(f"Missing table in DuckDB: {full_name}")
                    continue
                actual_cols = {r[0].lower() for r in rows}
                for col in tbl.columns:
                    if col.lower() not in actual_cols:
                        errors.append(f"Missing column {full_name}.{col} in DuckDB")
            for m in self.metrics.values():
                if m.canonical_table.lower() not in self.allowed_table_names:
                    errors.append(
                        f"Metric '{m.name}' references non-whitelisted table '{m.canonical_table}'"
                    )
        finally:
            con.close()
        return errors


def load_semantic_catalog(semantic_dir: Path | None = None) -> SemanticCatalog:
    base = semantic_dir or Path(__file__).resolve().parent
    tables_raw = yaml.safe_load((base / "tables.yml").read_text(encoding="utf-8"))
    metrics_raw = yaml.safe_load((base / "metrics.yml").read_text(encoding="utf-8"))

    tables: dict[str, TableDefinition] = {}
    for full_name, spec in tables_raw["allowed_tables"].items():
        tables[full_name.lower()] = TableDefinition(full_name=full_name.lower(), **spec)

    metrics: dict[str, MetricDefinition] = {}
    for m_spec in metrics_raw["metrics"]:
        m = MetricDefinition(**m_spec)
        metrics[m.name] = m

    return SemanticCatalog(tables=tables, metrics=metrics)
