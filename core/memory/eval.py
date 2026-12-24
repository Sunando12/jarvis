"""Retrieval evaluation harness measuring Precision@K, Recall@K, and MRR."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, List, Sequence, Set


@dataclass(frozen=True)
class RetrievalEvalCase:
    query: str
    relevant_substrings: Set[str]


@dataclass(frozen=True)
class RetrievalEvalReport:
    cases: int
    k: int
    mean_precision_at_k: float
    mean_recall_at_k: float
    mrr: float


def evaluate_retrieval(
    retriever: Callable[[str, int], Sequence[str]],
    cases: Sequence[RetrievalEvalCase],
    k: int = 3,
) -> RetrievalEvalReport:
    """Evaluate a retrieval callable against labeled ground-truth substrings."""
    if not cases:
        return RetrievalEvalReport(0, k, 0.0, 0.0, 0.0)

    precisions: List[float] = []
    recalls: List[float] = []
    reciprocal_ranks: List[float] = []

    for case in cases:
        results = list(retriever(case.query, k))[:k]
        matched_targets: Set[str] = set()
        hits = 0
        first_rank = 0

        for idx, doc_text in enumerate(results, start=1):
            lowered = doc_text.lower()
            doc_hit = False
            for target in case.relevant_substrings:
                if target.lower() in lowered:
                    matched_targets.add(target)
                    doc_hit = True
            if doc_hit:
                hits += 1
                if first_rank == 0:
                    first_rank = idx

        precisions.append(hits / max(1, len(results)) if results else 0.0)
        recalls.append(len(matched_targets) / max(1, len(case.relevant_substrings)))
        reciprocal_ranks.append((1.0 / first_rank) if first_rank > 0 else 0.0)

    n = len(cases)
    return RetrievalEvalReport(
        cases=n,
        k=k,
        mean_precision_at_k=round(sum(precisions) / n, 4),
        mean_recall_at_k=round(sum(recalls) / n, 4),
        mrr=round(sum(reciprocal_ranks) / n, 4),
    )
