"""Read side shared by both MCP endpoints: project overviews, the owner card, long-term memory recall for memory_search and
reranking of caller passages."""
import dataclasses
import logging
import time

from agent_memory.core.chunking import chunks
from agent_memory.core.recall import RRF_K, RRF_SOURCE_COUNT, Recall

from .layout import CONVERSATION_TYPES, OVERVIEW
from .store import GLOBAL, project_of

BODY_LIMIT = 2000
RERANK_LIMIT = 10
HELD = 5
LIST_POOL = 20
RERANK_MEMORIES = 3
RERANK_BUDGET_MS = 2500
# Minimum reranker score for a reranked memory to be returned.
MIN_RERANK_SCORE = 0.1
# Reranker input per candidate: the reranker's cost grows with passage length, so it reads a short window only.
RERANK_CHARS = 800
# Generation limit: the most text one returned memory carries. A memory whose full body fits is returned whole; a longer
# one returns its matched section, clipped to this limit.
RESULT_CHARS = 1500
PROJECT_BOOST = 1.2
# Share of a fused score that recency can take away: a memory at the recency floor keeps 1 - share * (1 - floor) of its score.
RECENCY_SHARE = 0.5
logger = logging.getLogger(__name__)


def recency_factor(recency: float) -> float:
    """Softens the fused score toward newer memories; a strong older match still outranks a weak new one."""
    return 1 - RECENCY_SHARE * (1 - recency)


def single_channel(rank: int) -> float:
    """The fused score of a chunk found at `rank` in one channel only (fused scores run 0..1)."""
    return (1 / (RRF_K + rank)) / (RRF_SOURCE_COUNT / (RRF_K + 1))


class _KeywordStore:
    """The store as Recall sees it, with vector search turned off: entity names match by keyword only."""

    def __init__(self, store):
        self._store = store
        self.config = dataclasses.replace(store.config, index=dataclasses.replace(store.config.index, vector_enabled=False))

    def __getattr__(self, name):
        return getattr(self._store, name)


@dataclasses.dataclass
class _Hit:
    score: float
    name: str
    anchor: str
    heading: str
    recency: float
    found_by: str


class Reads:
    def __init__(self, store, ephemeral=None, reranker=None, snippets=None):
        self.store, self.ephemeral, self.reranker, self.snippets = store, ephemeral, reranker, snippets

    def types(self) -> list[dict]:
        return [{"type": schema.type, "description": schema.description} for schema in self.store.schemas.all() if schema.type in CONVERSATION_TYPES]

    def _segments(self) -> dict[str, str]:
        return {self.store.segment(name): name for name in self.store.catalog()}

    def _resolve(self, project: str) -> str | None:
        return self._segments().get(self.store.segment(project)) and self.store.segment(project)

    def _overviews(self, segment: str) -> list:
        found = [record for record in self.store.records() if record.type == OVERVIEW and project_of(record) == segment]
        return sorted(found, key=lambda record: (record.created, record.name), reverse=True)

    def project_overview(self, project: str) -> dict:
        segment = self._resolve(project)
        if segment is None:
            return {"status": "unknown_project", "projects": self.store.catalog()}
        overviews = self._overviews(segment)
        if not overviews:
            return {"status": "not_written"}
        return {"status": "ok", "overview": {"body": "\n\n".join(record.body.strip() for record in overviews),
            "abstract": overviews[0].abstract, "created": overviews[0].created}}

    def project_descriptions(self, projects: list[str] | None = None) -> dict:
        names = projects if projects is not None else self.store.catalog()
        descriptions = {}
        for name in names:
            segment = self._resolve(name)
            overviews = self._overviews(segment) if segment else []
            descriptions[name] = overviews[0].abstract if overviews else None
        return {"descriptions": descriptions}

    def profile(self) -> dict:
        result = self.project_overview(GLOBAL)
        return {"status": "ok", "body": result["overview"]["body"]} if result["status"] == "ok" else {"status": "not_written"}

    def memories(self, texts: list[str], entities: list[str], exclude: set[str], segment: str | None, note: str,
                 limit: int) -> tuple[list[dict], bool]:
        """Long-term memory results for memory_search: the best few held as retrieved, then the next few reranked, at most
        `limit` in all. Also reports whether reranking scored anything."""
        memories = self._memories(texts, entities, segment, exclude)
        held = memories[:min(HELD, limit)]
        extras, reranked = self._rerank(note, memories[len(held):len(held) + RERANK_MEMORIES])
        extras = extras[:limit - len(held)]
        results = [self._memory_result(hit, "held", segment) for hit in held]
        results += [self._memory_result(hit, "reranked", segment, score) for score, hit in extras]
        return results, reranked

    def _memories(self, texts, entities, segment, exclude) -> list[_Hit]:
        best: dict[str, _Hit] = {}

        def keep(hit, score, found_by):
            if hit.type == OVERVIEW or hit.name in exclude:
                return
            if hit.name not in best or score > best[hit.name].score:
                best[hit.name] = _Hit(score, hit.name, hit.anchor, hit.heading, hit.recency, found_by)

        hybrid = Recall(self.store)
        for text in texts:
            for hit in hybrid.recall(text, limit=LIST_POOL, log=False):
                keep(hit, hit.relevance, text)
        if entities:
            names = " ".join(entities)
            keyword = Recall(_KeywordStore(self.store))
            for rank, hit in enumerate(keyword.recall(names, limit=LIST_POOL, log=False), 1):
                keep(hit, single_channel(rank), names)
        hits = []
        for hit in best.values():
            record = self.store.find(hit.name)
            if record is None:
                continue
            if segment and project_of(record) == segment:
                hit.score *= PROJECT_BOOST
            hit.score *= recency_factor(hit.recency)
            hits.append(hit)
        return sorted(hits, key=lambda hit: (-hit.score, hit.name))

    def _rerank(self, note, hits) -> tuple[list[tuple[float, _Hit]], bool]:
        """Scores each hit, in rank order, against the text that found it joined with the note; one shared time budget,
        so when it runs out the lower-ranked hits go unscored. Also reports whether any hit actually received a score."""
        if not hits or self.reranker is None:
            return [], False
        deadline = time.monotonic() + RERANK_BUDGET_MS / 1000
        scored, reranked = [], False
        for hit in hits:
            remaining = int((deadline - time.monotonic()) * 1000)
            if remaining <= 0:
                break
            query = hit.found_by if not note or hit.found_by == note else f"{hit.found_by}\n{note}"
            document = f"{hit.name}\n{self._text(self.store.find(hit.name), hit)}"[:RERANK_CHARS]
            [score] = self.rerank(query, [document], remaining)["scores"]
            if score is None:
                continue
            reranked = True
            if score >= MIN_RERANK_SCORE:
                scored.append((score, hit))
        return sorted(scored, key=lambda entry: -entry[0]), reranked

    def _text(self, record, hit) -> str:
        return self._matched_text(record, hit) if record else ""

    def _result_text(self, record, hit) -> str:
        body = record.body.strip()
        if body and len(body) <= RESULT_CHARS:
            return body
        matched = self._text(record, hit)
        # A match on the abstract alone has no body section to show, so the body's opening stands in for it.
        if not body or not matched or matched == record.abstract:
            return body[:RESULT_CHARS] or matched[:RESULT_CHARS]
        return matched[:RESULT_CHARS]

    def _memory_result(self, hit, via, segment, score=None) -> dict:
        record = self.store.find(hit.name)
        # With a chosen project, each memory says whether it belongs to that project or to another one.
        scope = {} if not segment else {"scope": "chosen" if project_of(record) == segment else "other"}
        return {"source": "memory", "id": hit.name, "via": via, "score": round(hit.score if score is None else score, 6),
                "item": {"name": record.name, "type": record.type, "project": project_of(record), "abstract": record.abstract,
                         "updated": record.updated, "heading": hit.heading, "text": self._result_text(record, hit), **scope}}

    def rerank(self, query: str, documents: list[str], budget_ms: int) -> dict:
        """Scores for caller-chosen passages within a time budget; null where the budget ran out or no reranker runs."""
        if not isinstance(documents, list) or len(documents) > RERANK_LIMIT or not all(isinstance(text, str) for text in documents):
            raise ValueError(f"documents must be a list of at most {RERANK_LIMIT} strings")
        unscored = {"status": "ok", "reranked": False, "scores": [None] * len(documents)}
        if self.reranker is None or not documents or not query.strip():
            return unscored
        deadline = time.monotonic() + budget_ms / 1000
        try:
            scores = self.reranker.score_within(query, documents, deadline)
        except Exception as error:
            logger.warning("Reranking failed (%s); returning no scores", type(error).__name__)
            return unscored
        return {"status": "ok", "reranked": True, "scores": [None if score is None else round(score, 6) for score in scores]}

    def _matched_text(self, record, hit) -> str:
        for chunk in chunks(record, self.store.config):
            if (chunk.anchor, chunk.heading) == (hit.anchor, hit.heading):
                return chunk.text[:BODY_LIMIT]
        return record.abstract
