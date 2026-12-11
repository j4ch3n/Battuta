import dataclasses
import hashlib
from types import SimpleNamespace
from unittest import mock

import numpy as np
import pytest

from embedding import model_setup
from embedding.reranker import QwenReranker, load_reranker

YES, NO = 1, 2


class FakeTokenizer:
    def encode(self, text):
        return SimpleNamespace(ids=[len(word) for word in text.split()] or [0])

    def token_to_id(self, token):
        return {"yes": YES, "no": NO}[token]


class FakeSession:
    def __init__(self, margins):
        self.margins = list(margins)
        self.feeds = []

    def get_inputs(self):
        names = ("input_ids", "attention_mask", "position_ids", "past_key_values.0.key")
        return [SimpleNamespace(name=name, shape=["batch", 2, "past", 4]) for name in names]

    def run(self, outputs, feeds):
        self.feeds.append(feeds)
        logits = np.zeros((1, feeds["input_ids"].shape[1], 10), dtype=np.float32)
        logits[0, -1, YES] = self.margins.pop(0)
        return [logits]


def test_each_pair_is_one_run_scored_as_yes_against_no():
    session = FakeSession([2.0, -3.0])
    scores = QwenReranker(None, session=session, tokenizer=FakeTokenizer()).score("question", ["relevant", "unrelated"])
    assert scores == pytest.approx([1 / (1 + np.exp(-2.0)), 1 / (1 + np.exp(3.0))])
    assert len(session.feeds) == 2
    assert session.feeds[0]["past_key_values.0.key"].shape == (1, 2, 0, 4)
    assert session.feeds[0]["input_ids"].shape[0] == 1


def test_no_documents_runs_nothing():
    session = FakeSession([])
    assert QwenReranker(None, session=session, tokenizer=FakeTokenizer()).score("question", []) == []
    assert session.feeds == []


class Clock:
    def __init__(self):
        self.now = 0.0


class TimedSession(FakeSession):
    """Each pair takes half a second of the fake clock."""

    def __init__(self, clock, margins):
        super().__init__(margins)
        self.clock = clock

    def run(self, outputs, feeds):
        self.clock.now += 0.5
        return super().run(outputs, feeds)


def test_scores_stop_before_a_pair_that_would_overrun_the_deadline():
    clock = Clock()
    session = TimedSession(clock, [2.0, 2.0, 2.0])
    reranker = QwenReranker(None, session=session, tokenizer=FakeTokenizer())
    scores = reranker.score_within("question", ["a", "b", "c"], deadline=1.2, clock=lambda: clock.now)
    assert scores[:2] == pytest.approx([1 / (1 + np.exp(-2.0))] * 2)
    assert scores[2] is None
    assert len(session.feeds) == 2


def test_no_pair_runs_when_the_deadline_has_passed():
    clock = Clock()
    session = TimedSession(clock, [2.0])
    reranker = QwenReranker(None, session=session, tokenizer=FakeTokenizer())
    assert reranker.score_within("question", ["a"], deadline=0.0, clock=lambda: clock.now) == [None]
    assert session.feeds == []


def test_missing_reranker_loads_as_none(tmp_path):
    assert load_reranker(tmp_path) is None


def test_reranker_install_and_verify_round_trip(tmp_path):
    source = tmp_path / "source"
    names = ("onnx/model_quantized.onnx", "tokenizer.json")
    for name in names:
        (source / name).parent.mkdir(parents=True, exist_ok=True)
        (source / name).write_bytes(name.encode())
    digests = {name: hashlib.sha256(name.encode()).hexdigest() for name in names}
    spec = dataclasses.replace(model_setup.reranker_spec(), files=digests)
    home = tmp_path / "home"
    manifest = model_setup.install_model(home, source, spec)
    assert model_setup.verify_model(home, spec) == manifest
    assert model_setup.model_folder(home, spec.model).exists()
    assert not model_setup.model_folder(home).exists()
