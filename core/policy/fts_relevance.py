"""Shared FTS relevance cutoff for plain and hybrid recall."""

from __future__ import annotations

from collections.abc import Sequence


def filter_fts_relevance(
    scored: Sequence[tuple[str, float]], ratio: float,
) -> tuple[str, ...]:
    """Keep hits at least ``ratio`` as relevant as the strongest hit.

    FTS5 ``bm25`` scores are negative, where the smallest value is strongest;
    non-negative custom scores are compared in the opposite direction. A zero
    ratio or a single hit keeps every candidate.
    """
    clipped = max(0.0, min(1.0, ratio))
    if not scored:
        return ()
    if clipped == 0.0 or len(scored) <= 1:
        return tuple(memory_id for memory_id, _ in scored)
    if all(score >= 0 for _, score in scored):
        best = max(score for _, score in scored)
        cutoff = best * clipped
        return tuple(
            memory_id for memory_id, score in scored if score >= cutoff
        )
    best = min(score for _, score in scored)
    cutoff = best * clipped
    return tuple(
        memory_id for memory_id, score in scored if score <= cutoff
    )
