from unittest import mock

import pytest

from memory.reads import Reads
from helpers import FakeReranker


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
