"""Hybrid Semantic Retriever over the YAML Metric Dictionary & Table Catalog.

Combines:
1. Exact & weighted alias phrase matching (handles both Chinese & English domain terms).
2. Character bigram + word token TF-IDF cosine similarity for fuzzy/paraphrased queries.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass

from semantic_layer.loader import MetricDefinition, SemanticCatalog, TableDefinition


def _tokenize(text: str) -> list[str]:
    """Mixed Chinese character-bigram + English word tokenizer."""
    s = text.lower().strip()
    tokens: list[str] = []
    # English / numeric words (including snake_case parts)
    for w in re.findall(r"[a-z0-9_]+", s):
        tokens.append(w)
        if "_" in w:
            tokens.extend(p for p in w.split("_") if p)
    # Chinese character unigrams & bigrams
    zh_runs = re.findall(r"[\u4e00-\u9fff]+", s)
    for run in zh_runs:
        for ch in run:
            tokens.append(ch)
        for i in range(len(run) - 1):
            tokens.append(run[i : i + 2])
    return tokens


@dataclass(frozen=True)
class RetrievedMetric:
    metric: MetricDefinition
    score: float
    matched_aliases: list[str]


class SemanticRetriever:
    def __init__(self, catalog: SemanticCatalog) -> None:
        self.catalog = catalog
        self._doc_tf: dict[str, Counter[str]] = {}
        self._idf: dict[str, float] = {}
        self._build_index()

    def _build_index(self) -> None:
        df: Counter[str] = Counter()
        for name, m in self.catalog.metrics.items():
            corpus = " ".join(
                [
                    m.name,
                    m.display_name_zh,
                    m.display_name_en,
                    m.domain,
                    m.definition,
                    " ".join(m.aliases),
                    " ".join(m.available_dimensions),
                ]
            )
            tf = Counter(_tokenize(corpus))
            self._doc_tf[name] = tf
            for tok in tf:
                df[tok] += 1

        n_docs = max(len(self.catalog.metrics), 1)
        self._idf = {tok: math.log((n_docs + 1) / (cnt + 1)) + 1.0 for tok, cnt in df.items()}

    def _tfidf_cosine(self, q_tokens: list[str], doc_tf: Counter[str]) -> float:
        if not q_tokens or not doc_tf:
            return 0.0
        q_tf = Counter(q_tokens)
        dot = 0.0
        q_norm = 0.0
        d_norm = 0.0
        for tok, cnt in q_tf.items():
            w = cnt * self._idf.get(tok, 1.0)
            q_norm += w * w
            if tok in doc_tf:
                dot += w * (doc_tf[tok] * self._idf.get(tok, 1.0))
        for tok, cnt in doc_tf.items():
            w = cnt * self._idf.get(tok, 1.0)
            d_norm += w * w
        if q_norm == 0.0 or d_norm == 0.0:
            return 0.0
        return dot / (math.sqrt(q_norm) * math.sqrt(d_norm))

    def retrieve_metrics(self, question: str, top_k: int = 3) -> list[RetrievedMetric]:
        q_lower = question.lower().strip()
        q_tokens = _tokenize(q_lower)

        scored: list[RetrievedMetric] = []
        for name, m in self.catalog.metrics.items():
            matched_aliases: list[str] = []
            alias_bonus = 0.0
            for alias in m.aliases:
                a_low = alias.lower()
                if len(a_low) <= 3 and re.fullmatch(r"[a-z0-9]+", a_low):
                    # Avoid false substring hits on short English acronyms (e.g. "ctr" inside "electric")
                    if re.search(rf"(?<![a-z0-9]){re.escape(a_low)}(?![a-z0-9])", q_lower):
                        matched_aliases.append(alias)
                        alias_bonus += 0.45 + 0.05 * len(a_low)
                elif a_low in q_lower:
                    matched_aliases.append(alias)
                    # Longer, more specific domain phrases receive stronger weight
                    alias_bonus += 0.35 + 0.08 * min(len(a_low), 12)

            cos_sim = self._tfidf_cosine(q_tokens, self._doc_tf[name])
            total_score = round(alias_bonus + cos_sim, 4)
            scored.append(
                RetrievedMetric(metric=m, score=total_score, matched_aliases=matched_aliases)
            )

        scored.sort(key=lambda x: (-x.score, x.metric.name))
        return scored[:top_k]

    def retrieve_tables_for_metrics(
        self, retrieved: list[RetrievedMetric]
    ) -> list[TableDefinition]:
        seen: set[str] = set()
        tables: list[TableDefinition] = []
        for rm in retrieved:
            tname = rm.metric.canonical_table.lower()
            if tname in self.catalog.tables and tname not in seen:
                seen.add(tname)
                tables.append(self.catalog.tables[tname])
        # Always include dim_date as shared calendar dimension
        if "dim.dim_date" in self.catalog.tables and "dim.dim_date" not in seen:
            tables.append(self.catalog.tables["dim.dim_date"])
        return tables
