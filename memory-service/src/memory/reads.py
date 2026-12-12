"""Read side shared by both MCP endpoints: recall mapping, project overviews and the owner card."""
import logging
import time
from concurrent.futures import ThreadPoolExecutor

from agent_memory.core.chunking import chunks
from agent_memory.core.recall import Recall

from .layout import CONVERSATION_TYPES, OVERVIEW
from .ranking import RECALL_POOL_MULTIPLIER, Candidate, rank
from .store import GLOBAL, project_of

BODY_LIMIT = 2000
ABSTRACT_LIMIT = 50
EPHEMERAL_POOL = 8
RERANK_LIMIT = 10
logger = logging.getLogger(__name__)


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

    def _memory(self, record) -> dict:
        return {"name": record.name, "type": record.type, "project": project_of(record), "abstract": record.abstract,
            "body": record.body.strip()[:BODY_LIMIT], "updated": record.updated}

    def recall(self, projects=None, types=None, query=None, limit: int = 10, rerank: bool = True) -> dict:
        projects, types, query = projects or [], types or [], (query or "").strip()
        unknown = [name for name in projects if self._resolve(name) is None]
        bad_types = [name for name in types if name not in CONVERSATION_TYPES]
        if unknown or bad_types or not (projects or query):
            return {"status": "invalid", "error": "unknown projects or types, or nothing to look up",
                "unknown_projects": unknown, "unknown_types": bad_types, "projects": self.store.catalog(), "types": list(CONVERSATION_TYPES)}
        segments = [self._resolve(name) for name in projects]
        if not query:
            memories = []
            for segment in segments:
                overviews = self._overviews(segment)
                if overviews:
                    memories.extend(self._memory(record) for record in overviews)
                else:
                    active = [record for record in self.store.records() if project_of(record) == segment and record.type != OVERVIEW]
                    memories.extend({**self._memory(record), "body": ""} for record in sorted(active, key=lambda r: (r.type, r.name))[:ABSTRACT_LIMIT])
            result = {"status": "ok", "memories": memories}
            return result | {"ephemeral": []} if self.ephemeral else result
        return self._query_recall(segments, types, query, limit, rerank)

    def _query_recall(self, segments, types, query, limit, rerank=True):
        pool = limit * RECALL_POOL_MULTIPLIER
        tasks = {"memories": lambda: self._long_term(segments, types, query, pool)}
        if self.ephemeral is not None:
            tasks["ephemeral"] = lambda: self.ephemeral.search(query, EPHEMERAL_POOL)
        found, sources = {}, {}
        with ThreadPoolExecutor(max_workers=len(tasks)) as workers:
            futures = {name: workers.submit(task) for name, task in tasks.items()}
            for name, future in futures.items():
                try:
                    found[name] = future.result()
                    sources[name] = "ok"
                except Exception:
                    found[name] = []
                    sources[name] = "unavailable"
        long_term = found["memories"]
        ephemeral = [Candidate("ephemeral", {key: value for key, value in passage.items() if key != "score"},
                               f"{passage['title']}\n{passage['text']}"[:BODY_LIMIT], passage["score"],
                               f"{passage['document_id']}:{passage['chunk']}", document_id=passage["document_id"])
                     for passage in found.get("ephemeral", [])]
        probabilities = self._rerank(query, [candidate.text for candidate in long_term + ephemeral]) if rerank else None
        pairs = rank(long_term, ephemeral, limit, probabilities)
        return {"status": "ok", "sources": sources, "reranked": probabilities is not None,
                "results": [{"source": source, "score": round(score, 6), "item": item} for source, score, item in pairs],
                "memories": [item for source, _, item in pairs if source == "memory"],
                "ephemeral": [item for source, _, item in pairs if source == "ephemeral"]}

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

    def _rerank(self, query, texts):
        """Probabilities aligned with texts, or None when no reranker is available or it fails."""
        if self.reranker is None:
            return None
        if not texts:
            return []
        try:
            return self.reranker.score(query, texts)
        except Exception as error:
            logger.warning("Reranking failed (%s); ranking by retrieval similarity", type(error).__name__)
            return None

    def _long_term(self, segments, types, query, pool):
        recall = Recall(self.store)
        if segments:
            hits = [hit for segment in segments for kind in (types or CONVERSATION_TYPES) for hit in recall.recall(query, scope=f"{kind}/{segment}", limit=pool)]
        else:
            hits = [hit for hit in recall.recall(query, limit=pool * 2) if hit.type != OVERVIEW and (not types or hit.type in types)]
        best = {}
        for hit in sorted(hits, key=lambda hit: hit.relevance, reverse=True):
            best.setdefault(hit.name, hit)
        candidates = []
        for hit in list(best.values())[:pool]:
            record = self.store.find(hit.name)
            if record is None:
                continue
            text = self._matched_text(record, hit)
            item = {"name": record.name, "type": record.type, "project": project_of(record), "abstract": record.abstract,
                    "updated": record.updated, "heading": hit.heading, "text": text}
            candidates.append(Candidate("memory", item, f"{record.name}\n{text}"[:BODY_LIMIT], hit.relevance, record.name, recency=hit.recency))
        return candidates

    def _matched_text(self, record, hit) -> str:
        for chunk in chunks(record, self.store.config):
            if (chunk.anchor, chunk.heading) == (hit.anchor, hit.heading):
                return chunk.text[:BODY_LIMIT]
        return record.abstract
