"""Dense scoring as one matrix product: same cosine scores, order and errors as agent-memory's match, without the per-row Python loop."""
import math

import numpy as np
from agent_memory.core import vector_index
from agent_memory.core.search_index import Candidate

ORIGINAL_MATCH = vector_index.VectorIndex.match


def match(self, query: str, pool: int, eligible_names: set[str] | None = None) -> list[Candidate]:
    query_vector = self._embedder.embed_query(query)
    if not query_vector or any(not math.isfinite(value) for value in query_vector):
        raise ValueError("embedding backend returned an invalid query vector")
    rows = self._connection.execute(
        "SELECT name, kind, anchor, heading, embedding FROM vector_chunks JOIN vector_files USING(path) WHERE model = ?",
        (self._model,),
    ).fetchall()
    rows = [row for row in rows if eligible_names is None or str(row["name"]) in eligible_names]
    if not rows:
        return []
    sizes = {len(row["embedding"]) // 4 for row in rows}
    if sizes != {len(query_vector)}:
        raise ValueError("embedding query dimensions do not match the stored model")
    matrix = np.frombuffer(b"".join(row["embedding"] for row in rows), dtype=np.float32).reshape(len(rows), -1).astype(np.float64)
    query_array = np.asarray(query_vector, dtype=np.float64)
    denominators = np.linalg.norm(matrix, axis=1) * np.linalg.norm(query_array)
    dots = matrix @ query_array
    scores = np.divide(dots, denominators, out=np.zeros_like(dots), where=denominators != 0)
    candidates = [Candidate(name=str(row["name"]), kind=str(row["kind"]), anchor=str(row["anchor"]), heading=str(row["heading"]),
                            relevance=float(score)) for row, score in zip(rows, scores.tolist())]
    candidates.sort(key=lambda item: (-item.relevance, item.name, item.kind, item.anchor, item.heading))
    return candidates[:pool]


# shortcut: patches the pinned agent-memory's dense scan, which scores row by row in Python (~0.6 s per query on 2k chunks); move upstream.
vector_index.VectorIndex.match = match
