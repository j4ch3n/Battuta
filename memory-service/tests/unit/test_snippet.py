import sqlite3

import pytest

from snippet import notes
from snippet.store import SNIPPET_TASK, SnippetStore
from helpers import SnippetEmbedder

PAGE = "Agents work best with small verified steps.\n\nReview every diff before merging it.\n\nCaching tokens saves cost."
SNIPPET = dict(title="Small steps for coding agents", summary="Break agent work into small verified steps.",
               useful_when=["planning how an AI agent should tackle a large refactor", "an agent keeps producing broken code"],
               origin="https://x.test/osmani", doc_id="0123456789abcdef", markdown=PAGE)


@pytest.fixture
def store(tmp_path):
    return SnippetStore(tmp_path / "index", tmp_path / "vault" / "snippet", SnippetEmbedder())


def test_note_round_trip_keeps_fields_and_content():
    fields = {"id": "abc", "title": "T: a title", "origin": "https://x.test", "useful_when": ["a", "b"], "tags": ["snippet"]}
    text = notes.render(fields, "# Heading\n\n## Content\nbody")
    assert notes.parse(text) == (fields, "# Heading\n\n## Content\nbody")


@pytest.mark.parametrize("title,slug", [("Small steps: for Agents!", "small-steps-for-agents"), ("???", "snippet"), ("x" * 90, "x" * 60)])
def test_slug(title, slug):
    assert notes.slug(title) == slug


def test_add_writes_the_note_and_indexes_each_kind(store, tmp_path):
    saved = store.add(**SNIPPET)
    note = tmp_path / "vault/snippet/small-steps-for-coding-agents.md"
    assert saved["note_path"] == str(note) and saved["id"] == store.read(saved["id"])["id"]
    fields, body = notes.parse(note.read_text())
    assert fields["origin"] == SNIPPET["origin"] and fields["useful_when"] == SNIPPET["useful_when"] and PAGE in body
    with sqlite3.connect(tmp_path / "index/index.db") as db:
        kinds = sorted(kind for (kind,) in db.execute("select kind from entries"))
    assert kinds == ["chunk"] * 3 + ["summary"] + ["useful_when"] * 2


def test_search_ranks_by_best_entry_and_reports_the_match(store):
    saved = store.add(**SNIPPET)
    store.add(**{**SNIPPET, "title": "Sourdough", "summary": "Bread baking.", "useful_when": ["baking bread at home"],
                 "origin": "https://x.test/bread", "markdown": "Flour water salt."})
    [best, other] = store.search("the agent keeps producing broken code, what should we do", limit=2)
    assert best["id"] == saved["id"] and best["matched"]["kind"] == "useful_when"
    assert best["matched"]["text"] == "an agent keeps producing broken code" and best["score"] > other["score"]
    assert store.embedder.tasks[-1] == SNIPPET_TASK


def test_search_can_be_limited_to_chunks_and_can_match_exact_text(store):
    store.add(**SNIPPET)
    assert {r["matched"]["kind"] for r in store.search("small verified steps", kinds=["chunk"])} == {"chunk"}
    [hit] = store.search("", exact="review every DIFF")
    assert hit["matched"] == {"kind": "chunk", "text": "Review every diff before merging it."} and hit["score"] == 1.0
    assert store.search("", exact="not in any note") == []


def test_read_returns_passages_closest_to_the_query(store):
    saved = store.add(**SNIPPET)
    read = store.read(saved["id"], query="caching cost", limit=1)
    assert read["passages"] == ["Caching tokens saves cost."] and read["origin"] == SNIPPET["origin"]
    with pytest.raises(ValueError):
        store.read("missing")


def test_same_title_different_origin_gets_distinct_notes(store):
    first = store.add(**SNIPPET)
    second = store.add(**{**SNIPPET, "origin": "https://x.test/other"})
    assert first["note_path"] != second["note_path"] and len({r["id"] for r in store.search("agent", limit=5)}) == 2


def test_resave_replaces_entries(store, tmp_path):
    first = store.add(**SNIPPET)
    second = store.add(**{**SNIPPET, "useful_when": ["only one situation"]})
    assert first["note_path"] == second["note_path"]
    with sqlite3.connect(tmp_path / "index/index.db") as db:
        assert db.execute("select count(*) from entries where kind = 'useful_when'").fetchone() == (1,)
        assert db.execute("select count(*) from snippets").fetchone() == (1,)


def test_rebuild_reproduces_results(store, tmp_path):
    store.add(**SNIPPET)
    store.add(**{**SNIPPET, "origin": "https://x.test/other", "title": "Other"})
    before = store.search("broken code agent", limit=5)
    (tmp_path / "index/index.db").unlink()
    fresh = SnippetStore(tmp_path / "index", tmp_path / "vault" / "snippet", SnippetEmbedder())
    assert fresh.rebuild() == {"indexed": 2, "skipped": []}
    assert fresh.search("broken code agent", limit=5) == before


def test_add_requires_vault(tmp_path):
    store = SnippetStore(tmp_path / "index", None, SnippetEmbedder())
    with pytest.raises(ValueError, match="OBSIDIAN_FOLDER"):
        store.add(**SNIPPET)


@pytest.mark.parametrize("field,value", [("title", " "), ("summary", ""), ("useful_when", []), ("markdown", " "), ("origin", "ftp://x")],
                         ids=["title", "summary", "useful-when", "markdown", "origin"])
def test_add_rejects_missing_fields(store, field, value):
    with pytest.raises(ValueError):
        store.add(**{**SNIPPET, field: value})
    assert store.search("agent") == []


def test_find_merges_queries_matches_entities_and_respects_floor_exclude_limit(store):
    agents = store.add(**SNIPPET)["id"]
    bread = store.add(**{**SNIPPET, "title": "Sourdough by Zephyrine", "summary": "Bread baking.", "useful_when": ["baking bread at home"],
                         "origin": "https://x.test/bread", "markdown": "Flour water salt."})["id"]
    [best, other] = store.find(["an agent keeps producing broken code", "baking bread at home"])
    assert {best["id"], other["id"]} == {agents, bread}
    assert best["matched"]["kind"] == "useful_when" and best["similarity"] == pytest.approx(1.0)
    assert [hit["id"] for hit in store.find(["an agent keeps producing broken code"], ["Zephyrine"], floor=2.0)] == [bread]
    assert [hit["id"] for hit in store.find(["an agent keeps producing broken code", "baking bread at home"], exclude=[agents])] == [bread]
    assert len(store.find(["an agent keeps producing broken code", "baking bread at home"], limit=1)) == 1
    assert store.embedder.tasks[-1] == SNIPPET_TASK
