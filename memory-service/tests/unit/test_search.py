import threading
from types import SimpleNamespace
from unittest import mock

import pytest
from agent_memory.core.database import Database

from memory import search as search_module
from memory.reads import Reads
from memory.search import Search, clean
from helpers import FakeReranker, entity, fact, ids, passage


def search(store, ephemeral=None, reranker=None, **arguments):
    return Search(Reads(store, ephemeral, reranker)).search({"intent": "find the client", **arguments})


@pytest.mark.parametrize(("text", "expected"), [
    ("[telegram] What about Acme?\n\n[time] 2026-12-12 01:47:53 +00:00", "What about Acme?"),
    ("[telegram] ok\n\n[reply|from:7236046159] earlier note", "ok earlier note"),
    ("plain text", "plain text"),
], ids=["telegram-and-time", "reply-marker", "plain"])
def test_clean_strips_channel_metadata(text, expected):
    assert clean(text) == expected


def test_status_sources_and_project_report_what_answered(store):
    assert search(store, queries=["Acme"]) | {"sources": None} == {"status": "no_match", "sources": None, "reranked": False, "project": None, "results": [], "snippets": []}
    ephemeral = mock.Mock()
    ephemeral.find.side_effect = RuntimeError("private failure")
    failed = search(store, ephemeral, queries=["Acme"])
    assert failed["status"] == "ok"
    assert failed["sources"] == {"memories": "ok", "ephemeral": "unavailable"}
    assert "private" not in str(failed)
    store.record(**entity("mocktest", "acme-ltd", "Acme Ltd is the client"))
    answered = search(store, queries=["Acme Ltd client"], project="mocktest")
    assert (answered["status"], answered["project"]) == ("ok", "mocktest")
    assert search(store, queries=["Acme Ltd client"], project="atlas")["project"] is None


def test_web_passages_are_added_without_reranking(store):
    store.record(**entity("mocktest", "acme-ltd", "Acme Ltd is the client"))
    asked = []
    web = {**passage("page", "Acme pricing page", 0.4), "id": "page:0"}
    ephemeral = SimpleNamespace(find=lambda *args: asked.append(args) or [web])
    reranker = FakeReranker(scores=lambda documents: [0.9] * len(documents))
    result = search(store, ephemeral, reranker, queries=["Acme pricing"], entities=["Acme"], exclude=["old:1"])
    assert result["results"][-1] == {"source": "ephemeral", "id": "page:0", "via": "retrieved", "score": 0.4,
                                     "item": {"title": "Page", "url": "https://example.org/page", "text": "Acme pricing page"}}
    assert all("pricing page" not in text for _, documents in reranker.calls for text in documents)
    texts, entities, exclude, limit, floor = asked[0]
    assert (texts, entities, exclude, limit) == (["Acme pricing"], ["Acme"], {"old:1"}, 2)


def test_access_log_records_only_returned_memories(store):
    store.record(**entity("mocktest", "acme-ltd", "Acme Ltd is the client"))
    store.record(**fact("mocktest", "invoice", "Invoices go out monthly"))
    with Database(store.layout).connect() as connection:
        before = connection.execute("SELECT count(*) FROM access_log").fetchone()[0]
    search(store, queries=["Acme Ltd", "Acme client"], exclude=["mocktest-fact-invoice"])
    with Database(store.layout).connect() as connection:
        rows = connection.execute("SELECT name, query FROM access_log").fetchall()[before:]
    assert [(row["name"], row["query"]) for row in rows] == [("mocktest-entity-acme-ltd", "find the client")]


@pytest.mark.parametrize("arguments", [
    {"intent": "", "queries": ["Acme"]},
    {"intent": "x", "queries": []},
    {"intent": "x", "queries": ["a", "b", "c", "d"]},
    {"intent": "x", "queries": "Acme"},
    {"intent": "x", "queries": ["Acme"], "entities": ["a"] * 6},
    {"intent": "x", "queries": ["Acme"], "limit": 9},
    {"intent": "x", "queries": ["Acme"], "limit": True},
], ids=["no-intent", "no-queries", "too-many-queries", "queries-not-list", "too-many-entities", "limit-high", "limit-bool"])
def test_rejects_invalid_arguments(store, arguments):
    with pytest.raises(ValueError):
        Search(Reads(store)).search(arguments)


@pytest.mark.parametrize(("memory_fails", "web_fails"), [(False, False), (True, False), (False, True), (True, True)])
def test_lookups_fail_independently_and_keep_the_other_results(store, memory_fails, web_fails):
    store.record(**entity("mocktest", "acme-ltd", "Acme Ltd is the client"))
    gate = threading.Barrier(2, timeout=5)

    def lookup(fails, value):
        gate.wait()
        if fails:
            raise RuntimeError("private path and credentials")
        return value

    ephemeral = SimpleNamespace(find=lambda *args: lookup(web_fails, [{**passage("web", "Acme web page", 0.7), "id": "web:0"}]))
    original = Reads.memories

    def memories(self, *args):
        gate.wait()
        if memory_fails:
            raise RuntimeError("private path and credentials")
        return original(self, *args)

    with mock.patch.object(Reads, "memories", memories):
        result = search(store, ephemeral, queries=["Acme client"])
    assert ids(result) == ([] if memory_fails else ["mocktest-entity-acme-ltd"]) + ([] if web_fails else ["web:0"])
    assert result["sources"] == {"memories": "unavailable" if memory_fails else "ok", "ephemeral": "unavailable" if web_fails else "ok"}
    assert "private" not in str(result)


def test_long_term_and_web_lookups_run_at_the_same_time(store):
    gate = threading.Barrier(2, timeout=5)
    original = Reads.memories

    class Ephemeral:
        def find(self, *args):
            gate.wait()
            return []

    def memories(self, *args):
        gate.wait()
        return original(self, *args)

    with mock.patch.object(Reads, "memories", memories):
        result = Search(Reads(store, Ephemeral(), None)).search({"intent": "find the client", "queries": ["Acme client"]})
    assert result["sources"] == {"memories": "ok", "ephemeral": "ok"}


def test_snippets_come_only_when_asked_for_and_are_capped_at_two(store):
    asked = []
    hit = {"id": "snip:1", "title": "Pricing", "origin": "https://x.test", "summary": "s", "score": 0.7, "matched": {"kind": "summary", "text": "s"}}
    snippets = SimpleNamespace(find=lambda *args: asked.append(args) or [hit])
    result = Search(Reads(store, None, None, snippets)).search({"intent": "pricing", "queries": ["Acme pricing"], "snippets": True})
    assert result["snippets"] == [hit]
    assert result["sources"]["snippets"] == "ok"
    texts, entities, exclude, limit, floor = asked[0]
    assert (limit, floor) == (search_module.SNIPPET_LIMIT, search_module.SNIPPET_FLOOR) == (2, 0.6)
    assert search(store, snippets=snippets, queries=["Acme pricing"])["snippets"] == []
    assert len(asked) == 1 and "snippets" not in search(store, snippets=snippets, queries=["Acme pricing"])["sources"]


def test_a_failed_snippet_lookup_is_unavailable_not_no_match(store):
    store.record(**entity("mocktest", "acme-ltd", "Acme Ltd is the client"))
    failing = SimpleNamespace(find=mock.Mock(side_effect=RuntimeError("private failure")))
    result = Search(Reads(store, None, None, failing)).search({"intent": "x", "queries": ["Acme Ltd"], "snippets": True})
    assert result["status"] == "ok"
    assert result["sources"]["snippets"] == "unavailable"
    assert "private" not in str(result)


def test_snippet_lookup_runs_at_the_same_time_as_the_memory_lookup(store):
    gate = threading.Barrier(2, timeout=5)
    original = Reads.memories

    def memories(self, *args):
        gate.wait()
        return original(self, *args)

    class Snippets:
        def find(self, *args):
            gate.wait()
            return []

    with mock.patch.object(Reads, "memories", memories):
        result = Search(Reads(store, None, None, Snippets())).search({"intent": "x", "queries": ["Acme"], "snippets": True})
    assert result["sources"]["snippets"] == "ok"
