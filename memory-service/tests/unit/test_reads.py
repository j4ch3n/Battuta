from unittest import mock
from threading import Barrier
from types import SimpleNamespace

import pytest

from memory.reads import Reads
from helpers import entity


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


def test_recall_projects_types_query_scopes_to_pair(store, reads):
    store.record(**entity("mocktest", "acme-ltd", "Acme Ltd is the client for MockTest"))
    store.record(type="fact", fields={"project": "mocktest", "subject": "client-contract"}, abstract="The Acme client contract runs to 2027")
    store.record(**entity("battuta", "acme-ltd", "Acme Ltd also advises battuta"))
    result = reads.recall(projects=["mocktest"], types=["entity"], query="who is the client")
    assert [memory["name"] for memory in result["memories"]] == ["mocktest-entity-acme-ltd"]


def test_recall_projects_only_returns_overview_or_abstracts(store, reads):
    store.record(**entity("mocktest", "acme-ltd", "Acme Ltd is the client", "Signed 2026."))
    abstracts = reads.recall(projects=["mocktest"])["memories"]
    assert [(m["name"], m["body"]) for m in abstracts] == [("mocktest-entity-acme-ltd", "")]
    overview(store, "mocktest", "2026-11-26", "Banking prototype", "Client Acme Ltd.")
    assert [m["type"] for m in reads.recall(projects=["mocktest"])["memories"]] == ["overview"]


@pytest.mark.parametrize("arguments", [{"projects": ["atlas"], "query": "x"}, {"types": ["person"], "query": "x"}, {}],
                         ids=["unknown-project", "unknown-type", "no-filter"])
def test_recall_rejects_unknown_project_or_type_with_lists(reads, arguments):
    result = reads.recall(**arguments)
    assert result["status"] == "invalid"
    assert "mocktest" in result["projects"]
    assert "entity" in result["types"]


def test_query_recall_skips_overviews(store, reads):
    store.record(**entity("mocktest", "acme-ltd", "Acme Ltd is the client for MockTest"))
    overview(store, "mocktest", "2026-11-26", "Acme client banking prototype", "Acme Ltd is the client.")
    assert [m["type"] for m in reads.recall(query="Acme client")["memories"]] == ["entity"]


def test_profile_reads_global_overview(store, reads):
    assert reads.profile() == {"status": "not_written"}
    overview(store, "global", "2026-11-26", "Jason, CEO of Fiscum", "Jason Chen is the founder and CEO of Fiscum.")
    assert reads.profile() == {"status": "ok", "body": "Jason Chen is the founder and CEO of Fiscum."}


def test_types_lists_conversation_types_only(reads):
    assert "overview" not in [item["type"] for item in reads.types()]


def passage(document, text, score=0.5, title="Page"):
    return {"document_id": document, "chunk": 0, "title": title, "url": f"https://example.org/{document}", "text": text, "score": score}


def without_score(item):
    return {key: value for key, value in item.items() if key != "score"}


class FakeReranker:
    def __init__(self, scores=None, fails=False):
        self.scores, self.fails, self.calls = scores, fails, []
        self.deadlines = []

    def score(self, query, documents):
        self.calls.append((query, list(documents)))
        if self.fails:
            raise RuntimeError("model unavailable")
        return self.scores(documents) if callable(self.scores) else self.scores

    def score_within(self, query, documents, deadline):
        self.deadlines.append(deadline)
        scores = self.score(query, documents)
        return [None] * len(documents) if scores is None else list(scores)


@pytest.mark.parametrize("filters", [{}, {"projects": ["mocktest"]}, {"types": ["entity"]}, {"projects": ["mocktest"], "types": ["entity"]}])
def test_scoped_recall_includes_web_passages(store, filters):
    store.record(**entity("mocktest", "acme-ltd", "Acme Ltd is the client"))
    ephemeral = SimpleNamespace(search=lambda query, limit: [passage("page", "Acme web page")])
    result = Reads(store, ephemeral).recall(query="Acme", **filters)
    assert [without_score(item) for item in result["ephemeral"]] == [without_score(passage("page", "Acme web page"))]
    assert result["sources"] == {"memories": "ok", "ephemeral": "ok"}
    assert any(pair["source"] == "ephemeral" for pair in result["results"])


@pytest.mark.parametrize(("memory_fails", "web_fails"), [(False, False), (True, False), (False, True), (True, True)])
def test_searches_overlap_and_fail_independently(store, memory_fails, web_fails):
    gate = Barrier(2, timeout=3)
    def search(fails, value):
        gate.wait()
        if fails:
            raise RuntimeError("private path and credentials")
        return value

    ephemeral = SimpleNamespace(search=lambda query, limit: search(web_fails, [passage("web", "original")]))
    with mock.patch("memory.reads.Recall") as recall:
        recall.return_value.recall.side_effect = lambda *args, **kwargs: search(memory_fails, [])
        result = Reads(store, ephemeral).recall(query="Acme")
    assert result["memories"] == []
    assert result["ephemeral"] == ([] if web_fails else [without_score(passage("web", "original"))])
    assert result["sources"] == {
        "memories": "unavailable" if memory_fails else "ok",
        "ephemeral": "unavailable" if web_fails else "ok",
    }
    assert "private" not in str(result)


def test_failed_web_search_keeps_long_term_results(store):
    store.record(**entity("mocktest", "acme-ltd", "Acme Ltd is the client"))
    ephemeral = mock.Mock()
    ephemeral.search.side_effect = RuntimeError("private failure")
    result = Reads(store, ephemeral).recall(query="Acme")
    assert [item["name"] for item in result["memories"]] == ["mocktest-entity-acme-ltd"]
    assert result["sources"] == {"memories": "ok", "ephemeral": "unavailable"}


def test_reranked_pairs_put_the_best_passage_first(store):
    ephemeral = SimpleNamespace(search=lambda query, limit: [passage("low", "weak", 0.9), passage("high", "strong", 0.1)])
    reranker = FakeReranker(scores=lambda documents: [0.2 if "weak" in text else 0.95 for text in documents])
    result = Reads(store, ephemeral, reranker).recall(query="Acme", limit=2)
    assert result["reranked"] is True
    assert [pair["item"]["document_id"] for pair in result["results"]] == ["high", "low"]
    assert result["results"][0]["source"] == "ephemeral"
    assert "Page\nstrong" in reranker.calls[0][1]


def test_recall_without_rerank_never_calls_the_reranker(store):
    ephemeral = SimpleNamespace(search=lambda query, limit: [passage("low", "weak", 0.2), passage("high", "strong", 0.9)])
    reranker = FakeReranker(scores=[0.99, 0.01])
    result = Reads(store, ephemeral, reranker).recall(query="Acme", limit=2, rerank=False)
    assert result["reranked"] is False
    assert reranker.calls == []
    assert [pair["item"]["document_id"] for pair in result["results"]] == ["high", "low"]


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


def test_reranker_failure_falls_back_to_retrieval_similarity(store, caplog):
    ephemeral = SimpleNamespace(search=lambda query, limit: [passage("low", "weak", 0.2), passage("high", "strong", 0.9)])
    result = Reads(store, ephemeral, FakeReranker(fails=True)).recall(query="Acme", limit=2)
    assert result["reranked"] is False
    assert [pair["item"]["document_id"] for pair in result["results"]] == ["high", "low"]
    assert "model unavailable" not in caplog.text


def test_ephemeral_output_is_capped_per_document(store):
    passages = [passage("a", f"a{i}", 0.9 - i / 100) for i in range(6)] + [passage("b", "b0", 0.1)]
    ephemeral = SimpleNamespace(search=lambda query, limit: passages)
    result = Reads(store, ephemeral, FakeReranker(scores=lambda documents: [0.5] * len(documents))).recall(query="Acme", limit=5)
    documents = [item["document_id"] for item in result["ephemeral"]]
    assert documents.count("a") == 3 and documents.count("b") == 1
    assert len(documents) == 4


def test_ephemeral_budget_is_shared_evenly_when_documents_allow(store):
    passages = [passage("a", f"a{i}", 0.9 - i / 100) for i in range(3)] + [passage("b", f"b{i}", 0.5 - i / 100) for i in range(3)]
    ephemeral = SimpleNamespace(search=lambda query, limit: passages)
    result = Reads(store, ephemeral, FakeReranker(scores=lambda documents: [0.5] * len(documents))).recall(query="Acme", limit=5)
    documents = [item["document_id"] for item in result["ephemeral"]]
    assert documents.count("a") == 2 and documents.count("b") == 2
