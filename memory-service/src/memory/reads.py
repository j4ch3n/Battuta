"""Read side shared by both MCP endpoints: project overviews, the owner card and reranking of caller passages."""
import logging
import time

from agent_memory.core.chunking import chunks

from .layout import CONVERSATION_TYPES, OVERVIEW
from .store import GLOBAL, project_of

BODY_LIMIT = 2000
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
