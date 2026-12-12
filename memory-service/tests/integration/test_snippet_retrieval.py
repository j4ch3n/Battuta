"""Retrieval check with the real model: a matching situation must outrank a near miss and unrelated chat."""

import os
from pathlib import Path

import pytest

from embedding.embedder import load_embedder
from snippet.store import SnippetStore

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(os.environ.get("BATTUTA_MEMORY_INTEGRATION") != "1",
                                 reason="set BATTUTA_MEMORY_INTEGRATION=1 with the model provisioned")]

PAGE = "\n\n".join([
    "When you hand a large change to a coding agent, the failure mode is rarely syntax. It is drift: the agent makes "
    "a plausible change, then builds ten more on top of it before anything is checked.",
    "Break the work into steps small enough that each one can be verified by running the tests or reading the diff. "
    "Ask the agent for a plan first, review it, then let it implement one step at a time.",
    "Keep a running spec file the agent updates as it goes, so a fresh session can pick up where the last one stopped.",
])
SNIPPET = dict(title="Small verified steps for coding agents",
               summary="Coding agents drift on large changes; split the work into small steps, each checked by tests or review, "
                       "and keep a spec file the agent updates.",
               useful_when=["planning how a coding agent should tackle a large refactor",
                            "an AI agent keeps producing broken or drifting code across many files",
                            "deciding how much work to hand an agent before reviewing it"],
               origin="https://x.test/small-steps", doc_id=None, markdown=PAGE)
MATCH = "Claude rewrote half the payments module overnight and now nothing passes. How should I run it next time?"
NEAR_MISS = "Which unit testing framework should I pick for a new TypeScript library?"
UNRELATED = "Can you book a table for two at an Italian place on Friday evening?"
THRESHOLD = 0.45  # separation bar for snippet_search on a raw message; snippet_find (rewritten queries) uses FIND_FLOOR


@pytest.fixture(scope="module")
def embedder():
    return load_embedder(Path.home())


def scores(store, kinds=None):
    return {name: (store.search(text, limit=1, kinds=kinds) or [{"score": 0.0}])[0]["score"]
            for name, text in (("match", MATCH), ("near_miss", NEAR_MISS), ("unrelated", UNRELATED))}


def test_situation_outranks_near_miss(embedder, tmp_path):
    store = SnippetStore(tmp_path / "index", tmp_path / "vault", embedder)
    store.add(**SNIPPET)
    contextual, chunks_only = scores(store), scores(store, kinds=["chunk"])
    print("\ncontextual", contextual, "\nchunks only", chunks_only)
    assert contextual["match"] >= THRESHOLD > max(contextual["near_miss"], contextual["unrelated"])
    assert contextual["match"] >= chunks_only["match"]


def test_query_instruction_effect(embedder):
    import numpy as np
    lines = np.asarray(embedder.embed_documents(SNIPPET["useful_when"]))
    for label, task in (("snippet task", "Reference notes useful in the given conversation situation"), ("no instruction", None)):
        row = {}
        for name, text in (("match", MATCH), ("near_miss", NEAR_MISS), ("unrelated", UNRELATED)):
            vector = embedder._embed(text) if task is None else embedder.embed_query(text, task=task)
            row[name] = round(float((lines @ np.asarray(vector)).max()), 4)
        print(f"\n{label}", row)
