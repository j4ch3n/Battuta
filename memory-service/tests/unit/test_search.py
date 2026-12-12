import datetime as dt
import threading
from types import SimpleNamespace
from unittest import mock

import pytest
from agent_memory.core.clock import FrozenClock
from agent_memory.core.database import Database

from memory import search as search_module
from memory.reads import Reads
from memory.search import HELD, Search, clean
from helpers import FakeReranker, entity, passage


def fact(project, subject, abstract):
    return {"type": "fact", "fields": {"project": project, "subject": subject}, "abstract": abstract}


def search(store, ephemeral=None, reranker=None, **arguments):
    return Search(Reads(store, ephemeral, reranker)).search({"intent": "find the client", **arguments})


def ids(result):
    return [item["id"] for item in result["results"]]


@pytest.mark.parametrize(("text", "expected"), [
    ("[telegram] What about Acme?\n\n[time] 2026-12-12 01:47:53 +00:00", "What about Acme?"),
    ("[telegram] ok\n\n[reply|from:7236046159] earlier note", "ok earlier note"),
    ("plain text", "plain text"),
], ids=["telegram-and-time", "reply-marker", "plain"])
def test_clean_strips_channel_metadata(text, expected):
    assert clean(text) == expected


def test_holds_best_matches_then_adds_reranked_extras_within_limit(store):
    for index in range(8):
        store.record(**fact("mocktest", f"acme-{index}", f"Acme client note {index}"))
    reranker = FakeReranker(scores=lambda documents: [0.9 if "note-5" in text or "acme-5" in text else 0.05 for text in documents])
    result = search(store, reranker=reranker, queries=["Acme client"], limit=6)
    vias = [item["via"] for item in result["results"]]
    assert vias[:HELD] == ["held"] * HELD
    assert len(result["results"]) <= 6
    assert {query for query, _ in reranker.calls} == {"Acme client"}
    reranked = [item for item in result["results"] if item["via"] == "reranked"]
    assert all(item["score"] >= 0.1 for item in reranked)
    assert result["status"] == "ok"


def test_each_pooled_memory_is_reranked_against_the_text_that_found_it(store):
    store.record(**fact("mocktest", "kiwi", "Kiwi orchard harvest"))
    store.record(**fact("mocktest", "violin", "Violin lessons weekly"))
    store.record(**entity("mocktest", "zephyrine", "Zephyrine signed"))
    reranker = FakeReranker(scores=lambda documents: [0.9] * len(documents))
    note = "Fact: violin lessons happen weekly."
    with mock.patch.object(search_module, "HELD", 0):
        result = search(store, reranker=reranker, queries=["kiwi orchard harvest"], hypothetical_note=note, entities=["Zephyrine"])
    asked = {(query, document.split("\n")[0]) for query, documents in reranker.calls for document in documents}
    assert {query for query, _ in asked} <= {"kiwi orchard harvest\n" + note, note, "Zephyrine\n" + note}
    assert ("kiwi orchard harvest\n" + note, "mocktest-fact-kiwi") in asked
    assert (note, "mocktest-fact-violin") in asked
    assert {item["via"] for item in result["results"]} == {"reranked"}


def test_rerank_pairs_share_one_budget_in_rank_order(store):
    store.record(**fact("mocktest", "kiwi", "Kiwi orchard harvest"))
    store.record(**fact("mocktest", "violin", "Violin lessons weekly"))
    reranker = FakeReranker(scores=lambda documents: [0.9] * len(documents))
    clock = iter([0.0, 0.0, 100.0])
    with mock.patch.object(search_module, "HELD", 0), mock.patch.object(search_module, "time", SimpleNamespace(monotonic=lambda: next(clock))):
        result = search(store, reranker=reranker, queries=["kiwi orchard harvest", "violin lessons weekly"])
    assert len(reranker.calls) == 1
    assert [item["id"] for item in result["results"]] == [reranker.calls[0][1][0].split("\n")[0]]


def test_memory_keeps_its_best_score_across_queries(store):
    store.record(**entity("mocktest", "acme-ltd", "Acme Ltd is the client"))
    store.record(**fact("mocktest", "invoice", "Invoices go out monthly"))
    result = search(store, queries=["Acme Ltd client", "monthly invoices"])
    assert ids(result).count("mocktest-entity-acme-ltd") == 1
    assert set(ids(result)) == {"mocktest-entity-acme-ltd", "mocktest-fact-invoice"}


def test_exclude_drops_returned_ids(store):
    store.record(**entity("mocktest", "acme-ltd", "Acme Ltd is the client"))
    store.record(**fact("mocktest", "acme-contract", "The Acme contract runs to 2027"))
    result = search(store, queries=["Acme"], exclude=["mocktest-entity-acme-ltd"])
    assert ids(result) == ["mocktest-fact-acme-contract"]


@pytest.mark.parametrize(("project", "first"), [(None, "battuta-entity-acme-ltd"), ("mocktest", "mocktest-entity-acme-ltd")],
                         ids=["no-project", "project-boost"])
def test_project_boosts_without_excluding_others(store, project, first):
    store.record(**entity("battuta", "acme-ltd", "Acme Ltd is the client"))
    store.record(**entity("mocktest", "acme-ltd", "Acme Ltd is the client"))
    result = search(store, queries=["Acme Ltd client"], **({"project": project} if project else {}))
    assert ids(result)[0] == first
    assert len(ids(result)) == 2
    assert result["project"] == project


@pytest.mark.parametrize("chosen", ["mocktest", "battuta"], ids=["mocktest-chosen", "battuta-chosen"])
def test_scope_marks_memories_against_the_chosen_project(store, chosen):
    store.record(**entity("mocktest", "acme-ltd", "Acme Ltd is the client"))
    store.record(**entity("battuta", "acme-ltd", "Acme Ltd is the client"))
    other = "battuta" if chosen == "mocktest" else "mocktest"
    result = search(store, queries=["Acme Ltd client"], project=chosen)
    scopes = {item["id"]: item["item"]["scope"] for item in result["results"]}
    assert scopes == {f"{chosen}-entity-acme-ltd": "chosen", f"{other}-entity-acme-ltd": "other"}


def test_scope_is_absent_without_a_project(store):
    store.record(**entity("mocktest", "acme-ltd", "Acme Ltd is the client"))
    result = search(store, queries=["Acme Ltd client"])
    assert result["results"] and all("scope" not in item["item"] for item in result["results"])


def test_unknown_project_is_ignored(store):
    store.record(**entity("mocktest", "acme-ltd", "Acme Ltd is the client"))
    result = search(store, queries=["Acme"], project="atlas")
    assert ids(result) == ["mocktest-entity-acme-ltd"]
    assert result["project"] is None


def test_entities_match_by_keyword_only(store):
    store.record(**entity("mocktest", "zephyrine", "Zephyrine signed the pilot"))
    queried = []
    original = store.embedder.embed_query
    with mock.patch.object(store.embedder, "embed_query", side_effect=lambda text: queried.append(text) or original(text)):
        result = search(store, queries=["unrelated words entirely"], entities=["Zephyrine"])
    assert "mocktest-entity-zephyrine" in ids(result)
    assert all("Zephyrine" not in text for text in queried)


def test_overviews_are_never_returned(store):
    with store.overview_writes():
        store.record(type="overview", fields={"project": "mocktest", "subject": "2026-12-01"}, abstract="Acme client overview", body="Acme.")
    store.record(**entity("mocktest", "acme-ltd", "Acme Ltd is the client"))
    assert ids(search(store, queries=["Acme client"])) == ["mocktest-entity-acme-ltd"]


def test_no_match_only_when_every_source_answered(store):
    assert search(store, queries=["Acme"]) | {"sources": None} == {"status": "no_match", "sources": None, "reranked": False, "project": None, "results": [], "snippets": []}
    ephemeral = mock.Mock()
    ephemeral.find.side_effect = RuntimeError("private failure")
    failed = search(store, ephemeral, queries=["Acme"])
    assert failed["status"] == "ok"
    assert failed["sources"] == {"memories": "ok", "ephemeral": "unavailable"}
    assert "private" not in str(failed)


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


def test_without_reranker_only_held_memories_return(store):
    for index in range(HELD + 2):
        store.record(**fact("mocktest", f"acme-{index}", f"Acme client note {index}"))
    assert [item["via"] for item in search(store, queries=["Acme client"])["results"]] == ["held"] * HELD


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


PAYMENT_TERMS = "Payment terms apply to every invoice. " * 30
MATCHED_SECTION = "## Terms\n" + "Net thirty days after invoice. " * 80


def test_rerank_reads_a_shorter_window_than_the_result_returns(store):
    store.record(**entity("mocktest", "acme-terms", "Acme payment terms", body=PAYMENT_TERMS))
    assert search_module.RERANK_CHARS < len(PAYMENT_TERMS.strip()) <= search_module.RESULT_CHARS
    reranker = FakeReranker(scores=lambda documents: [0.9] * len(documents))
    with mock.patch.object(search_module, "HELD", 0):
        result = search(store, reranker=reranker, queries=["Acme payment terms"])
    documents = [document for _, batch in reranker.calls for document in batch]
    assert documents and all(len(document) <= search_module.RERANK_CHARS for document in documents)
    assert result["results"][0]["item"]["text"] == PAYMENT_TERMS.strip()


@pytest.mark.parametrize(("body", "shown"), [
    ("Acme signed in March. Payment is net 30.", "Acme signed in March. Payment is net 30."),
    (MATCHED_SECTION, MATCHED_SECTION),
], ids=["fits-whole", "matched-section-clipped"])
def test_result_text_is_the_full_body_within_the_generation_limit(store, body, shown):
    store.record(**entity("mocktest", "acme-ltd", "Acme Ltd is the client", body=body))
    text = search(store, queries=["Acme Ltd"])["results"][0]["item"]["text"]
    assert len(text) <= search_module.RESULT_CHARS
    assert shown.startswith(text) or text in shown
    if len(body) <= search_module.RESULT_CHARS:
        assert text == body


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
    original = Search._memories

    def memories(self, *args):
        gate.wait()
        if memory_fails:
            raise RuntimeError("private path and credentials")
        return original(self, *args)

    with mock.patch.object(Search, "_memories", memories):
        result = search(store, ephemeral, queries=["Acme client"])
    assert ids(result) == ([] if memory_fails else ["mocktest-entity-acme-ltd"]) + ([] if web_fails else ["web:0"])
    assert result["sources"] == {"memories": "unavailable" if memory_fails else "ok", "ephemeral": "unavailable" if web_fails else "ok"}
    assert "private" not in str(result)


def test_long_term_and_web_lookups_run_at_the_same_time(store):
    gate = threading.Barrier(2, timeout=5)
    original = Search._memories

    class Ephemeral:
        def find(self, *args):
            gate.wait()
            return []

    def memories(self, *args):
        gate.wait()
        return original(self, *args)

    with mock.patch.object(Search, "_memories", memories):
        result = Search(Reads(store, Ephemeral(), None)).search({"intent": "find the client", "queries": ["Acme client"]})
    assert result["sources"] == {"memories": "ok", "ephemeral": "ok"}


def test_newer_memory_sorts_above_an_equal_older_one(store):
    store.clock = FrozenClock(dt.datetime(2026, 1, 1, tzinfo=dt.UTC))
    store.record(**fact("mocktest", "aa-first", "Acme client renewal date"))
    store.clock.advance(days=400)
    store.record(**fact("mocktest", "zz-second", "Acme client renewal date"))
    assert ids(search(store, queries=["Acme client renewal date"]))[:2] == ["mocktest-fact-zz-second", "mocktest-fact-aa-first"]


def test_reports_whether_reranking_scored_anything(store):
    store.record(**fact("mocktest", "acme-a", "Acme client note"))
    assert search(store, queries=["Acme client"])["reranked"] is False
    reranker = FakeReranker(scores=lambda documents: [0.9] * len(documents))
    with mock.patch.object(search_module, "HELD", 0):
        assert search(store, reranker=reranker, queries=["Acme client"])["reranked"] is True


def test_memory_items_carry_the_matched_heading(store):
    store.record(**fact("mocktest", "acme-a", "Acme client note"))
    assert search(store, queries=["Acme client"])["results"][0]["item"]["heading"]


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
    original = Search._memories

    def memories(self, *args):
        gate.wait()
        return original(self, *args)

    class Snippets:
        def find(self, *args):
            gate.wait()
            return []

    with mock.patch.object(Search, "_memories", memories):
        result = Search(Reads(store, None, None, Snippets())).search({"intent": "x", "queries": ["Acme"], "snippets": True})
    assert result["sources"]["snippets"] == "ok"
