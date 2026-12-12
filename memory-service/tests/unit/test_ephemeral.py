import json
import stat
import os
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

import pytest

from memory.ephemeral import EphemeralStore
from memory.dream import DreamState


class Embedder:
    def chunk(self, text):
        return [(0, len(text), text)]

    def embed_documents(self, texts):
        return [[1.0, 0.0] for _ in texts]

    def embed_query(self, text, task):
        return [1.0, 0.0]


def document(url="https://example.org/page", content="Useful content"):
    return {"kind": "web", "source": {"url": url, "title": "Example"}, "content": content, "producer": "cos"}


def test_capture_is_idempotent_and_searchable_across_restart(tmp_path):
    store = EphemeralStore(tmp_path, Embedder())
    first = store.put(document())
    assert first["created"] is True
    assert store.put(document()) == {"id": first["id"], "created": False}
    assert store.put(document(content="Different content"))["id"] != first["id"]
    reopened = EphemeralStore(tmp_path, Embedder())
    assert any(hit["text"] == "Useful content" for hit in reopened.find(["Useful"], limit=8, floor=0.0))
    records = list(tmp_path.rglob("*.json"))
    assert len(records) == 2
    assert all(stat.S_IMODE(path.stat().st_mode) == 0o600 for path in records)


def test_url_secrets_do_not_reach_disk(tmp_path):
    store = EphemeralStore(tmp_path, Embedder())
    store.put(document(url="https://example.org/page?token=private#fragment"))
    record = json.loads(next(tmp_path.rglob("*.json")).read_text())
    assert "private" not in record["source"]["url"]
    assert "fragment" not in record["source"]["url"]


@pytest.mark.parametrize("key", ["code", "CODE", "%63ode"])
def test_oauth_code_is_redacted(tmp_path, key):
    store = EphemeralStore(tmp_path, Embedder())
    store.put(document(url=f"https://example.org/?{key}=oauth-secret&foo=a%20b"))
    assert store.find(["content"], limit=1, floor=0.0)[0]["url"] == f"https://example.org/?{key}=%5Bredacted%5D&foo=a%20b"


@pytest.mark.parametrize("value", [
    document(url="https://user:secret@example.org/"),
    document(url="file:///etc/passwd"),
    document(content=""),
    document(content="a" * (8 * 1024 * 1024 + 1)),
    {"kind": [], "source": {}, "content": "x", "producer": {}},
    {"kind": "web", "source": {"url": [], "title": "x"}, "content": "x", "producer": "cos"},
    document(url="https://example.org/\ud800"),
    document(url="https://example.org:invalid/"),
])
def test_invalid_documents_are_rejected_without_persisting(tmp_path, value):
    store = EphemeralStore(tmp_path, Embedder())
    with pytest.raises(ValueError):
        store.put(value)
    assert not list(tmp_path.rglob("*.json"))


def test_url_preserves_non_sensitive_query_encoding(tmp_path):
    store = EphemeralStore(tmp_path, Embedder())
    store.put(document(url="https://example.org/page?q=a%20b&token=secret#part"))
    result = store.find(["content"], limit=1, floor=0.0)[0]
    assert result["url"] == "https://example.org/page?q=a%20b&token=%5Bredacted%5D"


def test_failed_index_is_repaired_on_retry(tmp_path):
    class FailingEmbedder(Embedder):
        fail = True

        def embed_documents(self, texts):
            if self.fail:
                raise RuntimeError("index failed")
            return super().embed_documents(texts)

    embedder = FailingEmbedder()
    store = EphemeralStore(tmp_path, embedder)
    with pytest.raises(RuntimeError):
        store.put(document())
    embedder.fail = False
    assert store.put(document())["created"] is False
    assert store.find(["content"], limit=1, floor=0.0)[0]["text"] == "Useful content"


def test_restart_rebuilds_corrupt_index(tmp_path):
    store = EphemeralStore(tmp_path, Embedder())
    store.put(document())
    (tmp_path / "active" / "index.db").write_bytes(b"not sqlite")
    reopened = EphemeralStore(tmp_path, Embedder())
    assert reopened.find(["content"], limit=1, floor=0.0)[0]["text"] == "Useful content"


def test_restart_reuses_healthy_index_and_repairs_only_missing_records(tmp_path):
    class CountingEmbedder(Embedder):
        def __init__(self):
            self.calls = []

        def embed_documents(self, texts):
            self.calls.extend(texts)
            return super().embed_documents(texts)

    embedder = CountingEmbedder()
    store = EphemeralStore(tmp_path, embedder)
    first = store.put(document(content="indexed"))
    missing = store.put(document(content="missing"))
    embedder.calls.clear()
    EphemeralStore(tmp_path, embedder)
    assert embedder.calls == []
    with sqlite3.connect(tmp_path / "active" / "index.db") as db:
        db.execute("delete from chunks where document_id = ?", (missing["id"],))
    reopened = EphemeralStore(tmp_path, embedder)
    assert embedder.calls == ["missing"]
    assert {item["document_id"] for item in reopened.find(["anything"], limit=8, floor=0.0)} == {first["id"], missing["id"]}


def test_restart_repairs_invalid_vector(tmp_path):
    store = EphemeralStore(tmp_path, Embedder())
    store.put(document())
    with sqlite3.connect(tmp_path / "active" / "index.db") as db:
        db.execute("update chunks set vector = x'00'")
    assert EphemeralStore(tmp_path, Embedder()).find(["content"], limit=1, floor=0.0)[0]["text"] == "Useful content"


def test_duplicate_retry_repairs_invalid_index_entry(tmp_path):
    store = EphemeralStore(tmp_path, Embedder())
    store.put(document())
    with sqlite3.connect(tmp_path / "active" / "index.db") as db:
        db.execute("update chunks set vector = x'00'")
    assert store.put(document())["created"] is False
    assert store.find(["content"], limit=1, floor=0.0)[0]["text"] == "Useful content"


def test_capture_embedding_does_not_block_dream_or_search(tmp_path):
    class BlockingEmbedder(Embedder):
        def __init__(self):
            self.started = threading.Event()
            self.release = threading.Event()

        def embed_documents(self, texts):
            if texts == ["pending"]:
                self.started.set()
                assert self.release.wait(5)
            return super().embed_documents(texts)

    embedder = BlockingEmbedder()
    root = tmp_path / "ephemeral"
    store = EphemeralStore(root, embedder)
    store.put(document(content="before"))
    state = DreamState(tmp_path / "store")
    state.start(os.getpid())
    with ThreadPoolExecutor(max_workers=3) as pool:
        capture = pool.submit(store.put, document(content="pending"))
        try:
            assert embedder.started.wait(2)
            reader = pool.submit(EphemeralStore, root, embedder).result(timeout=2)
            assert pool.submit(reader.find, ["before"], limit=8, floor=0.0).result(timeout=2)
            assert pool.submit(reader.clear_after_dream, state, {}).result(timeout=2)
        finally:
            embedder.release.set()
        assert capture.result(timeout=2)["created"] is True
    assert [item["text"] for item in store.find(["pending"], limit=8, floor=0.0)] == ["pending"]


def test_restart_indexes_record_left_by_failed_embedding(tmp_path):
    class Broken(Embedder):
        def embed_documents(self, texts):
            raise RuntimeError("embedding unavailable")

    store = EphemeralStore(tmp_path, Broken())
    with pytest.raises(RuntimeError):
        store.put(document())
    reopened = EphemeralStore(tmp_path, Embedder())
    assert reopened.find(["content"], limit=1, floor=0.0)[0]["text"] == "Useful content"


def test_failed_dream_does_not_embed_pending_capture_during_recovery(tmp_path):
    class BlockingEmbedder(Embedder):
        def __init__(self):
            self.started = threading.Event()
            self.release = threading.Event()

        def embed_documents(self, texts):
            if texts == ["pending"]:
                self.started.set()
                assert self.release.wait(5)
            return super().embed_documents(texts)

    embedder = BlockingEmbedder()
    root = tmp_path / "ephemeral"
    store = EphemeralStore(root, embedder)
    store.put(document(content="before"))
    reader = EphemeralStore(root, embedder)
    state = DreamState(tmp_path / "store")
    state.start(os.getpid())
    state.finish = lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("state failed"))
    with ThreadPoolExecutor(max_workers=2) as pool:
        capture = pool.submit(store.put, document(content="pending"))
        try:
            assert embedder.started.wait(2)
            clear = pool.submit(reader.clear_after_dream, state, {})
            with pytest.raises(RuntimeError, match="state failed"):
                clear.result(timeout=2)
        finally:
            embedder.release.set()
        capture.result(timeout=2)
    assert {item["text"] for item in store.find(["any"], limit=8, floor=0.0)} == {"before", "pending"}


def test_clear_records_success_and_keeps_later_capture(tmp_path):
    store = EphemeralStore(tmp_path / "ephemeral", Embedder())
    state = DreamState(tmp_path / "store")
    state.start(os.getpid())
    store.put(document(content="before"))
    store.clear_after_dream(state, {})
    store.put(document(content="after"))
    assert state.read()["status"] == "succeeded"
    assert [hit["text"] for hit in store.find(["after"], limit=8, floor=0.0)] == ["after"]


def test_failed_success_update_retains_documents(tmp_path):
    store = EphemeralStore(tmp_path / "ephemeral", Embedder())
    state = DreamState(tmp_path / "store")
    state.start(os.getpid())
    store.put(document(content="before"))

    def fail(*args, **kwargs):
        raise RuntimeError("state failure")

    state.finish = fail
    with pytest.raises(RuntimeError):
        store.clear_after_dream(state, {})
    assert store.find(["before"], limit=8, floor=0.0)[0]["text"] == "before"


@pytest.mark.parametrize("success", [False, True], ids=["failed", "succeeded"])
def test_restart_recovers_detached_generation_and_new_capture(tmp_path, success):
    root = tmp_path / "ephemeral"
    store = EphemeralStore(root, Embedder())
    state = DreamState(tmp_path / "store")
    state.start(os.getpid())
    store.put(document(content="old"))
    (root / "cleanup.json").write_text(json.dumps({"started_at": state._load()["started_at"]}))
    (root / "active").rename(root / "detached")
    (root / "active" / "documents").mkdir(parents=True)
    if success:
        state.finish(True)
    # Simulate a capture already committed to the new generation before recovery.
    other = tmp_path / "other"
    captured = EphemeralStore(other, Embedder())
    captured.put(document(content="new"))
    for path in (other / "active" / "documents").glob("*.json"):
        path.rename(root / "active" / "documents" / path.name)
    reopened = EphemeralStore(root, Embedder())
    assert {hit["text"] for hit in reopened.find(["content"], limit=8, floor=0.0)} == ({"new"} if success else {"old", "new"})


@pytest.mark.parametrize("corrupt", ["detached", "active", "both"])
def test_recovery_rebuilds_corrupt_generation_indexes(tmp_path, corrupt):
    root = tmp_path / "ephemeral"
    store = EphemeralStore(root, Embedder())
    state = DreamState(tmp_path / "store")
    state.start(os.getpid())
    store.put(document(content="old"))
    (root / "cleanup.json").write_text(json.dumps({"started_at": state._load()["started_at"]}))
    (root / "active").rename(root / "detached")
    other = EphemeralStore(tmp_path / "other", Embedder())
    other.put(document(content="new"))
    (tmp_path / "other" / "active").rename(root / "active")
    if corrupt in ("detached", "both"):
        (root / "detached" / "index.db").write_bytes(b"corrupt")
    if corrupt in ("active", "both"):
        (root / "active" / "index.db").write_bytes(b"corrupt")
    restored = EphemeralStore(root, Embedder())
    assert {hit["text"] for hit in restored.find(["any"], limit=8, floor=0.0)} == {"old", "new"}


@pytest.mark.parametrize("table", ["documents", "chunks"])
def test_recovery_rebuilds_detached_index_with_missing_schema(tmp_path, table):
    root = tmp_path / "ephemeral"
    store = EphemeralStore(root, Embedder())
    state = DreamState(tmp_path / "store")
    state.start(os.getpid())
    store.put(document(content="old"))
    (root / "cleanup.json").write_text(json.dumps({"started_at": state._load()["started_at"]}))
    (root / "active").rename(root / "detached")
    with sqlite3.connect(root / "detached" / "index.db") as db:
        db.execute(f"drop table {table}")
    other = EphemeralStore(tmp_path / "other", Embedder())
    other.put(document(content="new"))
    (tmp_path / "other" / "active").rename(root / "active")
    restored = EphemeralStore(root, Embedder())
    assert {hit["text"] for hit in restored.find(["any"], limit=8, floor=0.0)} == {"old", "new"}


def test_identical_concurrent_captures_embed_once(tmp_path):
    class BlockingEmbedder(Embedder):
        def __init__(self):
            self.started, self.release = threading.Event(), threading.Event()
            self.calls = 0

        def embed_documents(self, texts):
            self.calls += 1
            self.started.set()
            assert self.release.wait(5)
            return super().embed_documents(texts)

    embedder = BlockingEmbedder()
    store = EphemeralStore(tmp_path, embedder)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(store.put, document())
        assert embedder.started.wait(2)
        second = pool.submit(store.put, document())
        embedder.release.set()
        results = [first.result(timeout=3), second.result(timeout=3)]
    assert sorted(item["created"] for item in results) == [False, True]
    assert embedder.calls == 1
    store.put(document())
    assert embedder.calls == 1


def test_successful_cleanup_failure_keeps_new_data_searchable_and_blocks_next_dream(tmp_path, monkeypatch):
    from memory import ephemeral

    root = tmp_path / "ephemeral"
    store = EphemeralStore(root, Embedder())
    state = DreamState(tmp_path / "store")
    state.start(os.getpid())
    store.put(document(content="old"))
    original = ephemeral.shutil.rmtree
    monkeypatch.setattr(ephemeral.shutil, "rmtree", lambda *args, **kwargs: (_ for _ in ()).throw(OSError("private")))
    assert store.clear_after_dream(state, {}) is False
    assert state.read()["report"]["warnings"]
    store.put(document(content="new"))
    assert [hit["text"] for hit in store.find(["new"], limit=8, floor=0.0)] == ["new"]
    with pytest.raises(RuntimeError, match="cleanup"):
        store.prepare_dream()
    monkeypatch.setattr(ephemeral.shutil, "rmtree", original)
    store.prepare_dream()
    assert not (root / "detached").exists()


def test_find_ranks_by_keyword_and_vector_with_floor_entities_exclude_and_limit(tmp_path):
    store = EphemeralStore(tmp_path, Embedder())
    ids = {name: store.put(document(f"https://example.org/{name}", content))["id"]
           for name, content in [("pricing", "Acme pricing plans"), ("weather", "Weather in Leeds"), ("person", "Zephyrine joined Acme")]}
    found = store.find(["Acme pricing"], limit=2)
    assert [hit["document_id"] for hit in found] == [ids["pricing"], ids["person"]]
    assert found[0]["similarity"] == pytest.approx(1.0)
    assert [hit["document_id"] for hit in store.find(["Acme pricing"], ["Zephyrine"], floor=2.0)] == [ids["person"]]
    assert store.find(["Acme pricing"], exclude=[found[0]["id"]], limit=1)[0]["document_id"] == ids["person"]
    with mock.patch.object(store.embedder, "embed_query", return_value=[0.0, 1.0]):
        assert store.find(["Acme pricing"], limit=8) == []
        assert [hit["document_id"] for hit in store.find(["Acme pricing"], ["Zephyrine"], limit=8)] == [ids["person"]]
