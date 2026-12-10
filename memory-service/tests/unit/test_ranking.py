import math

import pytest

from memory.ranking import MIN_RERANK_SCORE, Candidate, adjusted, balance, rank


def memory(key, recency=1.0, similarity=0.5):
    return Candidate("memory", {"name": key}, key, similarity, key, recency=recency)


def passage(document, index, similarity=0.5):
    return Candidate("ephemeral", {"document_id": document, "chunk": index}, f"{document}{index}", similarity,
                     f"{document}:{index}", document_id=document)


def test_recency_moves_the_odds_not_the_probability():
    assert adjusted(0.95, 1.0) == pytest.approx(0.95)
    assert adjusted(0.95, 0.25) == pytest.approx(0.826, abs=1e-3)
    assert adjusted(0.95, 0.25) > adjusted(0.30, 1.0)


@pytest.mark.parametrize("recency", [0.25, 0.5, 0.9])
def test_recency_penalty_is_the_log_of_the_factor(recency):
    odds = 0.7 / 0.3
    assert adjusted(0.7, recency) == pytest.approx(odds * recency / (1 + odds * recency))
    assert math.isclose(math.log(odds * recency) - math.log(odds), math.log(recency))


def test_balance_shares_the_quota_across_documents():
    ranked = [(0.9 - i / 100, passage("a", i)) for i in range(3)] + [(0.5 - i / 100, passage("b", i)) for i in range(3)]
    chosen = balance(ranked, 4)
    assert sorted(candidate.document_id for _, candidate in chosen) == ["a", "a", "b", "b"]


def test_balance_fills_unused_share_from_the_best_remaining_chunks():
    ranked = [(0.9, passage("a", 0)), (0.8, passage("a", 1)), (0.7, passage("a", 2)), (0.1, passage("b", 0))]
    assert [candidate.text for _, candidate in balance(ranked, 4)] == ["a0", "a1", "a2", "b0"]


def test_balance_without_candidates_is_empty():
    assert balance([], 4) == []


def test_rank_uses_probabilities_with_recency_for_memory_only():
    long_term = [memory("old", recency=0.25), memory("fresh", recency=1.0)]
    ephemeral = [passage("web", 0)]
    pairs = rank(long_term, ephemeral, 2, probabilities=[0.95, 0.30, 0.6])
    assert [item.get("name", item.get("document_id")) for _, _, item in pairs] == ["old", "web", "fresh"]


def test_rank_falls_back_to_similarity_without_probabilities():
    long_term = [memory("low", recency=0.25, similarity=0.2), memory("high", recency=0.25, similarity=0.8)]
    pairs = rank(long_term, [], 1, probabilities=None)
    assert [item["name"] for _, _, item in pairs] == ["high"]


def test_rank_orders_equal_scores_by_source_then_key():
    long_term = [memory("b"), memory("a")]
    pairs = rank(long_term, [passage("web", 0)], 2, probabilities=[0.5, 0.5, 0.5])
    assert [item.get("name", item.get("document_id")) for _, _, item in pairs] == ["web", "a", "b"]


def test_rank_drops_candidates_below_the_reranker_minimum():
    long_term = [memory("weak", similarity=0.9)]
    pairs = rank(long_term, [passage("web", 0)], 5, probabilities=[0.04, MIN_RERANK_SCORE - 0.01])
    assert pairs == []


def test_rank_keeps_candidates_at_the_reranker_minimum():
    pairs = rank([memory("kept")], [], 5, probabilities=[MIN_RERANK_SCORE])
    assert [item["name"] for _, _, item in pairs] == ["kept"]


def test_similarity_fallback_ignores_the_reranker_minimum():
    pairs = rank([memory("low", similarity=0.01)], [], 5, probabilities=None)
    assert [item["name"] for _, _, item in pairs] == ["low"]
