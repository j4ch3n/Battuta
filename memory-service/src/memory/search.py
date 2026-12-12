"""memory_search: several caller-written queries for one intent, merged across the sources and capped.

Built for CoS's recall sub-agent. The orchestrator validates the arguments, runs each source at the same time and assembles
one response; each source owns its own recall, filtering and floor. Long-term memories come from Reads.memories, web
passages from the ephemeral store and pre-turn snippets from the snippet store. A failed source is reported as
unavailable and the others still answer.
"""
import re
from concurrent.futures import ThreadPoolExecutor

from agent_memory.core.access_log import KIND_RECALL, AccessEntry, AccessLog
from agent_memory.core.database import Database

MAX_QUERIES = 3
MAX_ENTITIES = 5
MAX_EXCLUDE = 50
MAX_LIMIT = 8
QUERY_CHARS = 500
NOTE_CHARS = 1000
ENTITY_CHARS = 80
WEB_LIMIT = 2
WEB_FLOOR = 0.6
SNIPPET_LIMIT = 2
SNIPPET_FLOOR = 0.6
# Channel metadata the bot runtime adds to owner messages; it carries no meaning for search.
MARKERS = re.compile(r"\[(?:telegram|reply\|from:[^\]]*)\]|\[time\][^\n]*", re.IGNORECASE)
RESULT_CHARS = 1500


def clean(text: str) -> str:
    return " ".join(MARKERS.sub(" ", text).split())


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
        # The sources are independent stores, so they run at the same time; a failure in one is its own.
        tasks = {"memories": lambda: self.reads.memories(texts, entities, exclude, segment, note, limit)}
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
                    found[name] = None
                    sources[name] = "unavailable"
        memory_results, reranked = found["memories"] or ([], False)
        web, snippets = found.get("ephemeral") or [], found.get("snippets") or []

        results = memory_results + [self._web_result(passage) for passage in web]
        self._log([result["id"] for result in results if result["source"] == "memory"], intent)
        status = "ok" if results or snippets or "unavailable" in sources.values() else "no_match"
        return {"status": status, "sources": sources, "reranked": reranked, "project": self.store.segment(project) if segment else None,
                "results": results, "snippets": snippets}

    def _web_result(self, passage) -> dict:
        return {"source": "ephemeral", "id": passage["id"], "via": "retrieved", "score": round(passage["score"], 6),
                "item": {"title": passage["title"], "url": passage["url"], "text": passage["text"][:RESULT_CHARS]}}

    def _log(self, names, intent):
        if not names:
            return
        at = self.store.clock.now().isoformat()
        with Database(self.store.layout).connect() as connection:
            AccessLog(connection).append([AccessEntry(at, name, intent, KIND_RECALL, self.store.agent) for name in names])
