import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np
import pytest

from embedding import model_setup
from embedding.embedder import QwenEmbedder
from memory.embedding import MEMORY_TASK, TaskEmbedder

END = 99


class FakeTokenizer:
    def __init__(self):
        self.seen = []

    def encode(self, text):
        self.seen.append(text)
        return SimpleNamespace(ids=[len(word) for word in text.split()] + [END])

    def token_to_id(self, token):
        return END


class FakeSession:
    def __init__(self):
        self.feeds = []

    def get_inputs(self):
        names = ("input_ids", "attention_mask", "position_ids", "past_key_values.0.key")
        return [SimpleNamespace(name=name, shape=["batch", 2, "past", 4]) for name in names]

    def run(self, _outputs, feeds):
        self.feeds.append(feeds)
        length = feeds["input_ids"].shape[1]
        hidden = np.zeros((1, length, 3))
        hidden[0, -1] = [3.0, 0.0, 4.0]
        return [hidden]


def test_query_has_instruction_and_documents_do_not():
    tokenizer = FakeTokenizer()
    memory = TaskEmbedder(QwenEmbedder(Path("/unused"), session=FakeSession(), tokenizer=tokenizer))
    memory.embed_documents(["Acme is the client"])
    memory.embed_query("who is the client")
    assert tokenizer.seen == ["Acme is the client", f"Instruct: {MEMORY_TASK}\nQuery: who is the client"]


def test_last_token_pooling_normalised_with_empty_cache():
    session = FakeSession()
    vector = QwenEmbedder(Path("/unused"), session=session, tokenizer=FakeTokenizer()).embed_query("hello", task="t")
    assert [round(value, 6) for value in vector] == [0.6, 0.0, 0.8]
    feeds = session.feeds[0]
    assert feeds["past_key_values.0.key"].shape == (1, 2, 0, 4)
    assert feeds["position_ids"].tolist()[0] == list(range(feeds["input_ids"].shape[1]))


@pytest.fixture
def source(tmp_path):
    source = tmp_path / "source"
    for name in model_setup.FILES:
        (source / name).parent.mkdir(parents=True, exist_ok=True)
        (source / name).write_bytes(name.encode())
    return source


@pytest.fixture
def digests():
    return {name: hashlib.sha256(name.encode()).hexdigest() for name in model_setup.FILES}


def test_install_from_directory_then_verify(tmp_path, source, digests):
    home = tmp_path / "home"
    with mock.patch.object(model_setup, "FILES", digests):
        manifest = model_setup.install_model(home, source)
        assert model_setup.verify_model(home) == manifest
        assert json.loads((model_setup.model_folder(home) / "battuta-manifest.json").read_text())["revision"] == model_setup.REVISION


def test_install_rejects_checksum_mismatch(tmp_path, source):
    home = tmp_path / "home"
    wrong = {name: "0" * 64 for name in model_setup.FILES}
    with mock.patch.object(model_setup, "FILES", wrong), pytest.raises(RuntimeError):
        model_setup.install_model(home, source)
    assert not model_setup.model_folder(home).exists()


def test_verify_rejects_tampered_file(tmp_path, source, digests):
    home = tmp_path / "home"
    with mock.patch.object(model_setup, "FILES", digests):
        model_setup.install_model(home, source)
        (model_setup.model_folder(home) / "tokenizer.json").write_text("tampered")
        with pytest.raises(RuntimeError):
            model_setup.verify_model(home)


def embedder(tokenizer=None):
    return QwenEmbedder(Path("/unused"), session=FakeSession(), tokenizer=tokenizer or FakeTokenizer())


def test_query_task_uses_the_trained_instruction_shape():
    tokenizer = FakeTokenizer()
    embedder(tokenizer).embed_query("what now", task="Reference notes useful in the given conversation situation")
    assert tokenizer.seen[-1] == "Instruct: Reference notes useful in the given conversation situation\nQuery: what now"


def test_chunk_defaults_stay_within_450_tokens_and_overlap():
    words = [f"w{i}" for i in range(2000)]
    chunks = embedder().chunk(". ".join(words))
    tokens = FakeTokenizer()
    assert len(chunks) > 1
    assert all(len(tokens.encode(text).ids) <= 450 for _start, _end, text in chunks)
    for (_s1, end1, _t1), (start2, _e2, _t2) in zip(chunks, chunks[1:]):
        assert start2 < end1  # consecutive chunks share text


def test_chunk_offsets_point_into_the_text_and_empty_text_has_no_chunks():
    text = "First paragraph here.\n\nSecond paragraph there."
    assert all(text[start:end] == chunk for start, end, chunk in embedder().chunk(text, chunk_size=8, chunk_overlap=2))
    assert embedder().chunk("") == []


@pytest.mark.parametrize("size,overlap", [(462, 50), (400, 112), (0, 0), (10, -1), (10, 10), (1.5, 0)],
                         ids=["size-over-limit", "overlap-over-limit", "zero-size", "negative-overlap", "overlap-not-below-size", "not-integer"])
def test_chunk_rejects_invalid_sizes(size, overlap):
    with pytest.raises(ValueError):
        embedder().chunk("text", chunk_size=size, chunk_overlap=overlap)


def test_queries_must_name_their_task():
    with pytest.raises(TypeError):
        embedder().embed_query("what now")  # type: ignore[call-arg]
