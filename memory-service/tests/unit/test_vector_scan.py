import pytest
from agent_memory.core.database import Database
from agent_memory.core.vector_index import VectorIndex

from memory.vector_scan import ORIGINAL_MATCH, match
from helpers import entity


def fact(project, subject, abstract):
    return {"type": "fact", "fields": {"project": project, "subject": subject}, "abstract": abstract}


@pytest.mark.parametrize("eligible", [None, {"mocktest-entity-acme-ltd", "mocktest-fact-tie-b"}], ids=["all", "eligible-only"])
def test_matches_the_original_scores_and_order(store, eligible):
    store.record(**entity("mocktest", "acme-ltd", "Acme Ltd is the client", "Signed in 2026 for two years."))
    store.record(**fact("mocktest", "tie-a", "Invoices go out monthly"))
    store.record(**fact("mocktest", "tie-b", "Invoices go out monthly"))
    store.record(**fact("battuta", "unrelated", "Nothing about it here"))
    with Database(store.layout).connect() as connection:
        index = VectorIndex(connection, store.embedder, store.config.index.vector_model)
        for query in ("Acme client", "monthly invoices", "zzz"):
            expected = ORIGINAL_MATCH(index, query, 10, eligible_names=eligible)
            actual = match(index, query, 10, eligible_names=eligible)
            assert [(c.name, c.kind, c.anchor, c.heading) for c in actual] == [(c.name, c.kind, c.anchor, c.heading) for c in expected]
            assert [c.relevance for c in actual] == pytest.approx([c.relevance for c in expected], abs=1e-6)


def test_rejects_a_query_vector_of_another_dimension(store):
    store.record(**entity("mocktest", "acme-ltd", "Acme Ltd is the client"))
    with Database(store.layout).connect() as connection:
        index = VectorIndex(connection, store.embedder, store.config.index.vector_model)
        index._embedder = type("Short", (), {"embed_query": lambda self, text: [1.0, 0.0]})()
        with pytest.raises(ValueError, match="dimensions"):
            match(index, "Acme", 5)
