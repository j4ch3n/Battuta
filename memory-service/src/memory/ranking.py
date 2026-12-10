"""Choose recall output from candidate pools: reranked when a reranker runs, retrieval similarity otherwise."""
from collections import Counter
from dataclasses import dataclass
import math

EPHEMERAL_OUTPUT = 4
RECALL_POOL_MULTIPLIER = 2
# Minimum reranker score. Applied only when the reranker ran: similarity scores are not on a comparable scale.
MIN_RERANK_SCORE = 0.1


@dataclass(frozen=True)
class Candidate:
    source: str  # "memory" or "ephemeral"
    item: dict
    text: str  # what the reranker reads: title plus matched chunk
    similarity: float  # retrieval score, used when reranking is unavailable
    key: str  # deterministic tie-breaker
    recency: float = 1.0  # long-term only; ephemeral chunks are short-term
    document_id: str = ""


def adjusted(probability: float, recency: float) -> float:
    """Apply recency in log-odds space: multiplying the odds keeps the result bounded and monotonic."""
    p = min(max(probability, 1e-9), 1 - 1e-9)
    logit = math.log(p / (1 - p)) + math.log(max(recency, 1e-9))
    return 1 / (1 + math.exp(-logit))


def balance(ranked: list[tuple[float, Candidate]], quota: int) -> list[tuple[float, Candidate]]:
    """Take chunks in score order, each document capped at an equal share; leftover slots go to the best remaining chunks."""
    documents = len({candidate.document_id for _, candidate in ranked})
    if not documents:
        return []
    cap = math.ceil(quota / documents)
    counts: Counter[str] = Counter()
    chosen = []
    for score, candidate in ranked:
        if counts[candidate.document_id] < cap:
            counts[candidate.document_id] += 1
            chosen.append((score, candidate))
    for pair in ranked:
        if len(chosen) >= quota:
            break
        if pair not in chosen:
            chosen.append(pair)
    return sorted(chosen[:quota], key=lambda pair: ranked.index(pair))


def rank(long_term: list[Candidate], ephemeral: list[Candidate], limit: int,
         probabilities: list[float] | None) -> list[tuple[str, float, dict]]:
    """Return ranked (source, score, item) pairs. probabilities align with long_term + ephemeral, or None for fallback."""
    if probabilities is None:
        long_scores = [candidate.similarity for candidate in long_term]
        ephemeral_scores = [candidate.similarity for candidate in ephemeral]
    else:
        long_probabilities = probabilities[: len(long_term)]
        ephemeral_scores = probabilities[len(long_term):]
        long_scores = [adjusted(p, candidate.recency) for p, candidate in zip(long_probabilities, long_term)]

    memory_ranked = sorted(zip(long_scores, long_term), key=lambda pair: (-pair[0], pair[1].key))[:limit]
    ephemeral_ranked = sorted(zip(ephemeral_scores, ephemeral), key=lambda pair: (-pair[0], pair[1].document_id, pair[1].key))
    chosen = [*memory_ranked, *balance(ephemeral_ranked, EPHEMERAL_OUTPUT)]
    ordered = sorted(chosen, key=lambda pair: (-pair[0], pair[1].source, pair[1].key))
    if probabilities is not None:
        ordered = [pair for pair in ordered if pair[0] >= MIN_RERANK_SCORE]
    return [(candidate.source, float(score), candidate.item) for score, candidate in ordered]
