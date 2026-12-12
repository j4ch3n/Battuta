"""memory_search: several caller-written queries for one intent, merged per memory, a small rerank pool, a capped result.

Built for CoS's recall sub-agent. Long-term lists are hybrid (BM25 + vectors) per query; entity names are matched by
keyword only and scored on the fused scale as a single-channel match, so every list shares one scale. Each memory keeps
its best score across lists. The top memories are held as retrieved; only the next few are reranked against the intent.
"""
import dataclasses
import re

from agent_memory.core.access_log import KIND_RECALL, AccessEntry, AccessLog
from agent_memory.core.database import Database
from agent_memory.core.recall import RRF_K, RRF_SOURCE_COUNT, Recall

from .layout import OVERVIEW
from .ranking import MIN_RERANK_SCORE
from .store import project_of

MAX_QUERIES = 3
MAX_ENTITIES = 5
MAX_EXCLUDE = 50
MAX_LIMIT = 8
QUERY_CHARS = 500
NOTE_CHARS = 1000
ENTITY_CHARS = 80
HELD = 5
LIST_POOL = 20
RERANK_MEMORIES = 3
RERANK_WEB = 1
WEB_POOL = 4
RERANK_BUDGET_MS = 2500
TEXT_CHARS = 600
RERANK_CHARS = 2000
PROJECT_BOOST = 1.2
# Channel metadata the bot runtime adds to owner messages; it carries no meaning for search.
MARKERS = re.compile(r"\[(?:telegram|reply\|from:[^\]]*)\]|\[time\][^\n]*", re.IGNORECASE)


def clean(text: str) -> str:
    return " ".join(MARKERS.sub(" ", text).split())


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


def _text_list(value, name, most, chars, least=0) -> list[str]:
    if value is None:
        value = []
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError(f"{name} must be a list of strings")
    items = [clean(item)[:chars] for item in value]
    items = [item for item in items if item]
    if not least <= len(items) <= most:
        raise ValueError(f"{name} takes {least} to {most} non-empty strings")
    return items


@dataclasses.dataclass
class _Hit:
    score: float
    name: str
    anchor: str
    heading: str
    recency: float


class Search:
    def __init__(self, reads):
        self.reads = reads
        self.store = reads.store

    def search(self, arguments: dict) -> dict:
        intent = clean(str(arguments.get("intent") or ""))[:QUERY_CHARS]
        if not intent:
            raise ValueError("intent is required")
        queries = _text_list(arguments.get("queries"), "queries", MAX_QUERIES, QUERY_CHARS, least=1)
        note = clean(str(arguments.get("hypothetical_note") or ""))[:NOTE_CHARS]
        entities = _text_list(arguments.get("entities"), "entities", MAX_ENTITIES, ENTITY_CHARS)
        exclude = set(_text_list(arguments.get("exclude"), "exclude", MAX_EXCLUDE, 200))
        limit = arguments.get("limit", MAX_LIMIT)
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= MAX_LIMIT:
            raise ValueError(f"limit must be 1 to {MAX_LIMIT}")
        project = arguments.get("project")
        segment = self.reads._resolve(project) if isinstance(project, str) and project.strip() else None

        texts = [*queries, *([note] if note else [])]
        sources = {"memories": "ok", **({"ephemeral": "ok"} if self.reads.ephemeral is not None else {})}
        try:
            memories = self._memories(texts, entities, segment, exclude)
        except Exception:
            memories, sources["memories"] = [], "unavailable"
        web = []
        if self.reads.ephemeral is not None:
            try:
                web = self._web(texts, exclude)
            except Exception:
                web, sources["ephemeral"] = [], "unavailable"

        held = memories[:min(HELD, limit)]
        pool = [("memory", hit) for hit in memories[len(held):len(held) + RERANK_MEMORIES]] + [("ephemeral", passage) for passage in web[:RERANK_WEB]]
        extras = self._rerank(intent, pool)[:limit - len(held)]
        results = [self._memory_result(hit, "held") for hit in held]
        results += [self._memory_result(item, "reranked", score) if source == "memory" else self._web_result(item, score)
                    for score, source, item in extras]
        self._log([result["id"] for result in results if result["source"] == "memory"], intent)
        status = "ok" if results or "unavailable" in sources.values() else "no_match"
        return {"status": status, "sources": sources, "project": self.store.segment(project) if segment else None, "results": results}

    def _memories(self, texts, entities, segment, exclude) -> list[_Hit]:
        best: dict[str, _Hit] = {}

        def keep(hit, score):
            if hit.type == OVERVIEW or hit.name in exclude:
                return
            if hit.name not in best or score > best[hit.name].score:
                best[hit.name] = _Hit(score, hit.name, hit.anchor, hit.heading, hit.recency)

        hybrid = Recall(self.store)
        for text in texts:
            for hit in hybrid.recall(text, limit=LIST_POOL, log=False):
                keep(hit, hit.relevance)
        if entities:
            keyword = Recall(_KeywordStore(self.store))
            for rank, hit in enumerate(keyword.recall(" ".join(entities), limit=LIST_POOL, log=False), 1):
                keep(hit, single_channel(rank))
        hits = []
        for hit in best.values():
            record = self.store.find(hit.name)
            if record is None:
                continue
            if segment and project_of(record) == segment:
                hit.score *= PROJECT_BOOST
            hits.append(hit)
        return sorted(hits, key=lambda hit: (-hit.score, hit.name))

    def _web(self, texts, exclude) -> list[dict]:
        best: dict[str, dict] = {}
        for text in texts:
            for passage in self.reads.ephemeral.search(text, WEB_POOL):
                key = f"{passage['document_id']}:{passage['chunk']}"
                if key not in exclude and (key not in best or passage["score"] > best[key]["score"]):
                    best[key] = {**passage, "id": key}
        return sorted(best.values(), key=lambda passage: (-passage["score"], passage["id"]))

    def _rerank(self, intent, pool) -> list[tuple[float, str, object]]:
        if not pool or self.reads.reranker is None:
            return []
        documents = []
        for source, item in pool:
            if source == "memory":
                record = self.store.find(item.name)
                documents.append(f"{item.name}\n{self._text(record, item)}"[:RERANK_CHARS])
            else:
                documents.append(f"{item['title']}\n{item['text']}"[:RERANK_CHARS])
        scores = self.reads.rerank(intent, documents, RERANK_BUDGET_MS)["scores"]
        scored = [(score, source, item) for score, (source, item) in zip(scores, pool) if score is not None and score >= MIN_RERANK_SCORE]
        return sorted(scored, key=lambda entry: -entry[0])

    def _text(self, record, hit) -> str:
        return self.reads._matched_text(record, hit) if record else ""

    def _memory_result(self, hit, via, score=None) -> dict:
        record = self.store.find(hit.name)
        return {"source": "memory", "id": hit.name, "via": via, "score": round(hit.score if score is None else score, 6),
                "item": {"name": record.name, "type": record.type, "project": project_of(record), "abstract": record.abstract,
                         "updated": record.updated, "text": self._text(record, hit)[:TEXT_CHARS]}}

    def _web_result(self, passage, score) -> dict:
        return {"source": "ephemeral", "id": passage["id"], "via": "reranked", "score": round(score, 6),
                "item": {"title": passage["title"], "url": passage["url"], "text": passage["text"][:TEXT_CHARS]}}

    def _log(self, names, intent):
        if not names:
            return
        at = self.store.clock.now().isoformat()
        with Database(self.store.layout).connect() as connection:
            AccessLog(connection).append([AccessEntry(at, name, intent, KIND_RECALL, self.store.agent) for name in names])
