import datetime as dt
from types import SimpleNamespace
from unittest import mock

import pytest
from agent_memory.core.clock import FrozenClock

from memory import reads as reads_module
from memory.reads import HELD, Reads
from helpers import FakeReranker, entity, fact, ids

PAYMENT_TERMS = "Payment terms apply to every invoice. " * 30
MATCHED_SECTION = "## Terms\n" + "Net thirty days after invoice. " * 80


def overview(store, project, day, abstract, body):
    with store.overview_writes():
        return store.record(type="overview", fields={"project": project, "subject": day}, abstract=abstract, body=body)


@pytest.fixture
def reads(store):
    return Reads(store)


def test_project_overview_ok_one_and_several_newest_first(store, reads):
    with mock.patch.object(store.clock, "timestamp", return_value="2026-11-25T05:00:00+00:00"):
        overview(store, "battuta", "2026-11-25", "Old line", "Old digest.")
    assert reads.project_overview("battuta")["overview"]["body"] == "Old digest."
    with mock.patch.object(store.clock, "timestamp", return_value="2026-11-26T05:00:00+00:00"):
        overview(store, "battuta", "2026-11-26", "New line", "New digest.")
    result = reads.project_overview("battuta")
    assert result["status"] == "ok"
    assert result["overview"]["body"] == "New digest.\n\nOld digest."
    assert result["overview"]["abstract"] == "New line"


@pytest.mark.parametrize(("project", "expected"), [
    ("battuta", {"status": "not_written"}),
    ("atlas", {"status": "unknown_project", "projects": ["battuta", "global", "mocktest"]}),
], ids=["not-written", "unknown-project"])
def test_project_overview_without_overview(reads, project, expected):
    assert reads.project_overview(project) == expected


def test_descriptions_none_for_missing(store, reads):
    overview(store, "battuta", "2026-11-26", "AI team project", "Digest.")
    assert reads.project_descriptions()["descriptions"] == {"battuta": "AI team project", "global": None, "mocktest": None}


def test_profile_reads_global_overview(store, reads):
    assert reads.profile() == {"status": "not_written"}
    overview(store, "global", "2026-11-26", "Jason, CEO of Fiscum", "Jason Chen is the founder and CEO of Fiscum.")
    assert reads.profile() == {"status": "ok", "body": "Jason Chen is the founder and CEO of Fiscum."}


def test_types_lists_conversation_types_only(reads):
    assert "overview" not in [item["type"] for item in reads.types()]


def test_rerank_scores_caller_passages_within_the_budget(store):
    reranker = FakeReranker(scores=lambda documents: [0.9 if "good" in text else 0.1 for text in documents])
    result = Reads(store, None, reranker).rerank("Acme", ["good passage", "weak passage"], budget_ms=4000)
    assert result == {"status": "ok", "reranked": True, "scores": [0.9, 0.1]}
    assert reranker.deadlines and reranker.deadlines[0] > 0


def test_rerank_without_a_reranker_or_on_failure_returns_nulls(store, caplog):
    assert Reads(store, None, None).rerank("Acme", ["a", "b"], budget_ms=10) == {"status": "ok", "reranked": False, "scores": [None, None]}
    assert Reads(store, None, FakeReranker(fails=True)).rerank("Acme", ["a"], budget_ms=10) == {"status": "ok", "reranked": False, "scores": [None]}
    assert "model unavailable" not in caplog.text


@pytest.mark.parametrize("documents", ["text", [1], ["ok"] * 11])
def test_rerank_rejects_malformed_or_oversized_documents(store, documents):
    with pytest.raises(ValueError, match="documents must be"):
        Reads(store, None, FakeReranker(scores=[0.5])).rerank("Acme", documents, budget_ms=10)


def recall(store, queries, reranker=None, note="", entities=(), exclude=(), project=None, limit=8):
    reads = Reads(store, None, reranker)
    segment = reads._resolve(project) if project else None
    results, reranked = reads.memories([*queries, *([note] if note else [])], list(entities), set(exclude), segment, note, limit)
    return {"results": results, "reranked": reranked}


def test_holds_best_matches_then_adds_reranked_extras_within_limit(store):
    for index in range(8):
        store.record(**fact("mocktest", f"acme-{index}", f"Acme client note {index}"))
    reranker = FakeReranker(scores=lambda documents: [0.9 if "note-5" in text or "acme-5" in text else 0.05 for text in documents])
    result = recall(store, ["Acme client"], reranker=reranker, limit=6)
    vias = [item["via"] for item in result["results"]]
    assert vias[:HELD] == ["held"] * HELD
    assert len(result["results"]) <= 6
    assert {query for query, _ in reranker.calls} == {"Acme client"}
    reranked = [item for item in result["results"] if item["via"] == "reranked"]
    assert all(item["score"] >= 0.1 for item in reranked)


def test_each_pooled_memory_is_reranked_against_the_text_that_found_it(store):
    store.record(**fact("mocktest", "kiwi", "Kiwi orchard harvest"))
    store.record(**fact("mocktest", "violin", "Violin lessons weekly"))
    store.record(**entity("mocktest", "zephyrine", "Zephyrine signed"))
    reranker = FakeReranker(scores=lambda documents: [0.9] * len(documents))
    note = "Fact: violin lessons happen weekly."
    with mock.patch.object(reads_module, "HELD", 0):
        result = recall(store, ["kiwi orchard harvest"], reranker=reranker, note=note, entities=["Zephyrine"])
    asked = {(query, document.split("\n")[0]) for query, documents in reranker.calls for document in documents}
    assert {query for query, _ in asked} <= {"kiwi orchard harvest\n" + note, note, "Zephyrine\n" + note}
    assert ("kiwi orchard harvest\n" + note, "mocktest-fact-kiwi") in asked
    assert (note, "mocktest-fact-violin") in asked
    assert {item["via"] for item in result["results"]} == {"reranked"}


def test_rerank_pairs_share_one_budget_in_rank_order(store):
    store.record(**fact("mocktest", "kiwi", "Kiwi orchard harvest"))
    store.record(**fact("mocktest", "violin", "Violin lessons weekly"))
    reranker = FakeReranker(scores=lambda documents: [0.9] * len(documents))
    clock = iter([0.0, 0.0, 0.0, 100.0])
    with mock.patch.object(reads_module, "HELD", 0), mock.patch.object(reads_module, "time", SimpleNamespace(monotonic=lambda: next(clock))):
        result = recall(store, ["kiwi orchard harvest", "violin lessons weekly"], reranker=reranker)
    assert len(reranker.calls) == 1
    assert [item["id"] for item in result["results"]] == [reranker.calls[0][1][0].split("\n")[0]]


def test_memory_keeps_its_best_score_across_queries(store):
    store.record(**entity("mocktest", "acme-ltd", "Acme Ltd is the client"))
    store.record(**fact("mocktest", "invoice", "Invoices go out monthly"))
    result = recall(store, ["Acme Ltd client", "monthly invoices"])
    assert ids(result).count("mocktest-entity-acme-ltd") == 1
    assert set(ids(result)) == {"mocktest-entity-acme-ltd", "mocktest-fact-invoice"}


def test_exclude_drops_returned_ids(store):
    store.record(**entity("mocktest", "acme-ltd", "Acme Ltd is the client"))
    store.record(**fact("mocktest", "acme-contract", "The Acme contract runs to 2027"))
    result = recall(store, ["Acme"], exclude=["mocktest-entity-acme-ltd"])
    assert ids(result) == ["mocktest-fact-acme-contract"]


@pytest.mark.parametrize(("project", "first"), [(None, "battuta-entity-acme-ltd"), ("mocktest", "mocktest-entity-acme-ltd")],
                         ids=["no-project", "project-boost"])
def test_project_boosts_without_excluding_others(store, project, first):
    store.record(**entity("battuta", "acme-ltd", "Acme Ltd is the client"))
    store.record(**entity("mocktest", "acme-ltd", "Acme Ltd is the client"))
    result = recall(store, ["Acme Ltd client"], project=project)
    assert ids(result)[0] == first
    assert len(ids(result)) == 2


@pytest.mark.parametrize("chosen", ["mocktest", "battuta"], ids=["mocktest-chosen", "battuta-chosen"])
def test_scope_marks_memories_against_the_chosen_project(store, chosen):
    store.record(**entity("mocktest", "acme-ltd", "Acme Ltd is the client"))
    store.record(**entity("battuta", "acme-ltd", "Acme Ltd is the client"))
    other = "battuta" if chosen == "mocktest" else "mocktest"
    result = recall(store, ["Acme Ltd client"], project=chosen)
    scopes = {item["id"]: item["item"]["scope"] for item in result["results"]}
    assert scopes == {f"{chosen}-entity-acme-ltd": "chosen", f"{other}-entity-acme-ltd": "other"}


def test_scope_is_absent_without_a_project(store):
    store.record(**entity("mocktest", "acme-ltd", "Acme Ltd is the client"))
    result = recall(store, ["Acme Ltd client"])
    assert result["results"] and all("scope" not in item["item"] for item in result["results"])


def test_unknown_project_is_ignored(store):
    store.record(**entity("mocktest", "acme-ltd", "Acme Ltd is the client"))
    result = recall(store, ["Acme"], project="atlas")
    assert ids(result) == ["mocktest-entity-acme-ltd"]
    assert all("scope" not in item["item"] for item in result["results"])


def test_entities_match_by_keyword_only(store):
    store.record(**entity("mocktest", "zephyrine", "Zephyrine signed the pilot"))
    queried = []
    original = store.embedder.embed_query
    with mock.patch.object(store.embedder, "embed_query", side_effect=lambda text: queried.append(text) or original(text)):
        result = recall(store, ["unrelated words entirely"], entities=["Zephyrine"])
    assert "mocktest-entity-zephyrine" in ids(result)
    assert all("Zephyrine" not in text for text in queried)


def test_overviews_are_never_returned(store):
    with store.overview_writes():
        store.record(type="overview", fields={"project": "mocktest", "subject": "2026-12-01"}, abstract="Acme client overview", body="Acme.")
    store.record(**entity("mocktest", "acme-ltd", "Acme Ltd is the client"))
    assert ids(recall(store, ["Acme client"])) == ["mocktest-entity-acme-ltd"]


def test_without_reranker_only_held_memories_return(store):
    for index in range(HELD + 2):
        store.record(**fact("mocktest", f"acme-{index}", f"Acme client note {index}"))
    assert [item["via"] for item in recall(store, ["Acme client"])["results"]] == ["held"] * HELD


def test_rerank_reads_a_shorter_window_than_the_result_returns(store):
    store.record(**entity("mocktest", "acme-terms", "Acme payment terms", body=PAYMENT_TERMS))
    assert reads_module.RERANK_CHARS < len(PAYMENT_TERMS.strip()) <= reads_module.RESULT_CHARS
    reranker = FakeReranker(scores=lambda documents: [0.9] * len(documents))
    with mock.patch.object(reads_module, "HELD", 0):
        result = recall(store, ["Acme payment terms"], reranker=reranker)
    documents = [document for _, batch in reranker.calls for document in batch]
    assert documents and all(len(document) <= reads_module.RERANK_CHARS for document in documents)
    assert result["results"][0]["item"]["text"] == PAYMENT_TERMS.strip()


@pytest.mark.parametrize(("body", "shown"), [
    ("Acme signed in March. Payment is net 30.", "Acme signed in March. Payment is net 30."),
    (MATCHED_SECTION, MATCHED_SECTION),
], ids=["fits-whole", "matched-section-clipped"])
def test_result_text_is_the_full_body_within_the_generation_limit(store, body, shown):
    store.record(**entity("mocktest", "acme-ltd", "Acme Ltd is the client", body=body))
    text = recall(store, ["Acme Ltd"])["results"][0]["item"]["text"]
    assert len(text) <= reads_module.RESULT_CHARS
    assert shown.startswith(text) or text in shown
    if len(body) <= reads_module.RESULT_CHARS:
        assert text == body


def test_newer_memory_sorts_above_an_equal_older_one(store):
    store.clock = FrozenClock(dt.datetime(2026, 1, 1, tzinfo=dt.UTC))
    store.record(**fact("mocktest", "aa-first", "Acme client renewal date"))
    store.clock.advance(days=400)
    store.record(**fact("mocktest", "zz-second", "Acme client renewal date"))
    assert ids(recall(store, ["Acme client renewal date"]))[:2] == ["mocktest-fact-zz-second", "mocktest-fact-aa-first"]


def test_reports_whether_reranking_scored_anything(store):
    store.record(**fact("mocktest", "acme-a", "Acme client note"))
    assert recall(store, ["Acme client"])["reranked"] is False
    reranker = FakeReranker(scores=lambda documents: [0.9] * len(documents))
    with mock.patch.object(reads_module, "HELD", 0):
        assert recall(store, ["Acme client"], reranker=reranker)["reranked"] is True


def test_memory_items_carry_the_matched_heading(store):
    store.record(**fact("mocktest", "acme-a", "Acme client note"))
    assert recall(store, ["Acme client"])["results"][0]["item"]["heading"]
