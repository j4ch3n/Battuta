"""Keyword (BM25) plus vector ranking over rows already loaded for a vector scan, for stores without a keyword index.

Several queries for one intent are ranked separately; each item keeps its best score. Within one query the vector and
keyword ranks are fused by reciprocal rank, the vector term scaled by the item's positive cosine, and normalised so an
item first in both scores 1. Entity names are matched by keyword only and scored as a single-channel match on the same
scale. Rows sharing a key (a snippet's entries) count as one item, at their best row.
"""
from collections import Counter
from dataclasses import dataclass
import math

import numpy as np
import stopwordsiso
from agent_memory.core.tokenization import TOKENIZER_CJK, query_tokens

RRF_K = 60
CHANNELS = 2
BM25_K1 = 1.2
BM25_B = 0.75
STOPWORDS = frozenset(stopwordsiso.stopwords(["en", "zh"]))


def terms(text: str, tokenizer: str = TOKENIZER_CJK) -> list[str]:
    """Query-side terms without stopwords; a query of only stopwords keeps them."""
    tokens = query_tokens(text, tokenizer)
    return [token for token in tokens if token not in STOPWORDS] or tokens


def _bm25(query: list[str], documents: list[list[str]]) -> np.ndarray:
    scores = np.zeros(len(documents))
    if not documents or not query:
        return scores
    lengths = np.array([len(document) for document in documents], dtype=float)
    average = lengths.mean() or 1.0
    counts = [Counter(document) for document in documents]
    for term in set(query):
        frequency = np.array([count[term] for count in counts], dtype=float)
        holders = int((frequency > 0).sum())
        if not holders:
            continue
        idf = math.log(1 + (len(documents) - holders + 0.5) / (holders + 0.5))
        scores += idf * frequency * (BM25_K1 + 1) / (frequency + BM25_K1 * (1 - BM25_B + BM25_B * lengths / average))
    return scores


def _per_key(keys: list[str], scores: np.ndarray, positive_only: bool) -> list[str]:
    best: dict[str, float] = {}
    for key, score in zip(keys, scores.tolist()):
        if positive_only and score <= 0:
            continue
        if key not in best or score > best[key]:
            best[key] = score
    return sorted(best, key=lambda key: (-best[key], key))


@dataclass(frozen=True)
class Ranked:
    key: str
    score: float  # best fused score across the queries and the entity list
    similarity: float  # best vector similarity of the item's rows across the queries
    entity: bool  # matched an entity name


def rank(keys: list[str], texts: list[str], vectors: np.ndarray, queries: list[str], query_vectors: list[list[float]],
         entities: list[str] | None = None, tokenizer: str = TOKENIZER_CJK) -> list[Ranked]:
    """Items ranked by best score; `keys[i]`, `texts[i]` and `vectors[i]` describe row i, `query_vectors[j]` embeds `queries[j]`."""
    if not keys:
        return []
    documents = [query_tokens(text, tokenizer) for text in texts]
    scores: dict[str, float] = {}
    similarity: dict[str, float] = {}

    def keep(key, score):
        scores[key] = max(scores.get(key, 0.0), score)

    for query, query_vector in zip(queries, query_vectors):
        dense = vectors @ np.asarray(query_vector, dtype=vectors.dtype)
        best_dense: dict[str, float] = {}
        for key, value in zip(keys, dense.tolist()):
            best_dense[key] = max(best_dense.get(key, -1.0), value)
        for key, value in best_dense.items():
            similarity[key] = max(similarity.get(key, -1.0), value)
        fused: dict[str, float] = {}
        for position, key in enumerate(_per_key(keys, dense, True), 1):
            fused[key] = fused.get(key, 0.0) + best_dense[key] / (RRF_K + position)
        for position, key in enumerate(_per_key(keys, _bm25(terms(query, tokenizer), documents), True), 1):
            fused[key] = fused.get(key, 0.0) + 1 / (RRF_K + position)
        for key, value in fused.items():
            keep(key, value / (CHANNELS / (RRF_K + 1)))
    matched = set()
    if entities:
        entity_terms = [term for entity in entities for term in query_tokens(entity, tokenizer)]
        for position, key in enumerate(_per_key(keys, _bm25(entity_terms, documents), True), 1):
            matched.add(key)
            keep(key, (1 / (RRF_K + position)) / (CHANNELS / (RRF_K + 1)))
    ranked = [Ranked(key, scores[key], similarity.get(key, -1.0), key in matched) for key in scores]
    return sorted(ranked, key=lambda item: (-item.score, item.key))
