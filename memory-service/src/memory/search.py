"""memory_search: several caller-written queries for one intent, merged per memory, a small rerank pool, a capped result.

Built for CoS's recall sub-agent. Long-term lists are hybrid (BM25 + vectors) per query; entity names are matched by
keyword only and scored on the fused scale as a single-channel match, so every list shares one scale. Each memory keeps
its best score across lists and remembers the query (or note, or entity names) that gave it. The top memories are held as
retrieved; only the next few are reranked, each against the text that found it joined with the note, so a badly worded
intent cannot push down a memory another perspective found.
Web passages are ranked the same way (keyword plus vector per query, entities by keyword) but never reranked.
"""
import dataclasses
import re
import time
from concurrent.futures import ThreadPoolExecutor

from agent_memory.core.access_log import KIND_RECALL, AccessEntry, AccessLog
from agent_memory.core.database import Database
from agent_memory.core.recall import RRF_K, RRF_SOURCE_COUNT, Recall

from .layout import OVERVIEW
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
WEB_LIMIT = 2
# Web passages are not reranked: one qualifies on vector similarity or an entity match.
WEB_FLOOR = 0.6
RERANK_BUDGET_MS = 2500
# Minimum reranker score for a reranked memory to be returned.
MIN_RERANK_SCORE = 0.1
# Reranker input per candidate: the reranker's cost grows with passage length, so it reads a short window only.
RERANK_CHARS = 800
# Generation limit: the most text one returned memory or web passage carries. A memory whose full body fits is returned
# whole; a longer one returns its matched section, clipped to this limit.
RESULT_CHARS = 1500
PROJECT_BOOST = 1.2
# Share of a fused score that recency can take away: a memory at the recency floor keeps 1 - share * (1 - floor) of its score.
RECENCY_SHARE = 0.5
# Pre-turn snippets: at most 2, each needing vector similarity of at least the floor or an entity match. The floor matches
# the snippet store's own pre-turn floor; it is kept here so memory does not import the snippet package.
SNIPPET_LIMIT = 2
SNIPPET_FLOOR = 0.6
# Channel metadata the bot runtime adds to owner messages; it carries no meaning for search.
MARKERS = re.compile(r"\[(?:telegram|reply\|from:[^\]]*)\]|\[time\][^\n]*", re.IGNORECASE)


def recency_factor(recency: float) -> float:
    """Softens the fused score toward newer memories; a strong older match still outranks a weak new one."""
    return 1 - RECENCY_SHARE * (1 - recency)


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
    found_by: str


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
        # Long-term and web lookups are independent stores, so they run at the same time; a failure in one is its own.
        tasks = {"memories": lambda: self._memories(texts, entities, segment, exclude)}
        if self.reads.ephemeral is not None:
            tasks["ephemeral"] = lambda: self.reads.ephemeral.find(texts, entities, exclude, WEB_LIMIT, WEB_FLOOR)
        if arguments.get("snippets") is True and self.reads.snippets is not None:
            tasks["snippets"] = lambda: self.reads.snippets.find(texts, entities, exclude, SNIPPET_LIMIT, SNIPPET_FLOOR)
        sources.update({name: "ok" for name in tasks if name not in sources})
        found = {}
        with ThreadPoolExecutor(max_workers=len(tasks)) as workers:
            futures = {name: workers.submit(task) for name, task in tasks.items()}
            for name, future in futures.items():
                try:
                    found[name] = future.result()
                except Exception:
                    found[name] = []
                    sources[name] = "unavailable"
        memories, web, snippets = found["memories"], found.get("ephemeral", []), found.get("snippets", [])

        held = memories[:min(HELD, limit)]
        extras, reranked = self._rerank(note, memories[len(held):len(held) + RERANK_MEMORIES])
        extras = extras[:limit - len(held)]
        results = [self._memory_result(hit, "held", segment) for hit in held]
        results += [self._memory_result(hit, "reranked", segment, score) for score, hit in extras]
        results += [self._web_result(passage) for passage in web]
        self._log([result["id"] for result in results if result["source"] == "memory"], intent)
        status = "ok" if results or snippets or "unavailable" in sources.values() else "no_match"
        return {"status": status, "sources": sources, "reranked": reranked, "project": self.store.segment(project) if segment else None,
                "results": results, "snippets": snippets}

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
        if not hits or self.reads.reranker is None:
            return [], False
        deadline = time.monotonic() + RERANK_BUDGET_MS / 1000
        scored, reranked = [], False
        for hit in hits:
            remaining = int((deadline - time.monotonic()) * 1000)
            if remaining <= 0:
                break
            query = hit.found_by if not note or hit.found_by == note else f"{hit.found_by}\n{note}"
            document = f"{hit.name}\n{self._text(self.store.find(hit.name), hit)}"[:RERANK_CHARS]
            [score] = self.reads.rerank(query, [document], remaining)["scores"]
            if score is None:
                continue
            reranked = True
            if score >= MIN_RERANK_SCORE:
                scored.append((score, hit))
        return sorted(scored, key=lambda entry: -entry[0]), reranked

    def _text(self, record, hit) -> str:
        return self.reads._matched_text(record, hit) if record else ""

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

    def _web_result(self, passage) -> dict:
        return {"source": "ephemeral", "id": passage["id"], "via": "retrieved", "score": round(passage["score"], 6),
                "item": {"title": passage["title"], "url": passage["url"], "text": passage["text"][:RESULT_CHARS]}}

    def _log(self, names, intent):
        if not names:
            return
        at = self.store.clock.now().isoformat()
        with Database(self.store.layout).connect() as connection:
            AccessLog(connection).append([AccessEntry(at, name, intent, KIND_RECALL, self.store.agent) for name in names])
