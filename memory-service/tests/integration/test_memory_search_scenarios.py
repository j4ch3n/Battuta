"""memory_search end to end over the real /mcp/read HTTP endpoint, with designed fakes for the models only.

The service is built by create_app with the real stores, orchestrator and reranking path. The embedder and reranker are
designed fakes: similarity and reranker scores are explicit numbers in the feature file, so a reader can see which
items are positive and which are negative. Assertions check order and membership, never float values.
"""
import asyncio
import json
import math
import random
import socket
import threading
import time
from urllib.request import Request, urlopen

import pytest
import uvicorn
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from pytest_bdd import given, parsers, scenarios, then, when

from helpers import entity
from memory import reads, server
from memory.config import MemoryConfig
from memory.ephemeral import EphemeralStore
from memory.server import open_memory_store
from memory.store import write_catalog
from service.app import create_app
from snippet.store import SnippetStore

pytestmark = pytest.mark.integration
scenarios("features/memory-search.feature")

QUERY_VECTOR = [1.0, 0.0]
UNMATCHED_SIMILARITY = 0.0


class DesignedEmbedder:
    """Designed similarity: a text gets the similarity of the first marker it contains, and the query is (1, 0).

    A document with similarity s gets the unit vector (s, sqrt(1 - s*s)), so its cosine with the query is s. Texts with
    no marker get UNMATCHED_SIMILARITY. `barrier`, when set, is waited on by every query so that sources only finish
    if they run at the same time.
    """

    def __init__(self):
        self.similarities, self.barrier = {}, None

    def design(self, marker, similarity):
        self.similarities[marker] = similarity

    def _vector(self, text):
        similarity = next((value for marker, value in self.similarities.items() if marker in text), UNMATCHED_SIMILARITY)
        return [similarity, math.sqrt(1 - similarity * similarity)]

    def embed_documents(self, texts):
        return [self._vector(text) for text in texts]

    def embed_query(self, text, task=None):
        if self.barrier is not None:
            self.barrier.wait()
        return list(QUERY_VECTOR)

    def chunk(self, text, chunk_size=400, chunk_overlap=50):
        chunks, start = [], 0
        for part in text.split("\n\n"):
            if part.strip():
                chunks.append((start, start + len(part), part))
            start += len(part) + 2
        return chunks


class DesignedReranker:
    """Designed reranker scores keyed by a marker in the document; unknown documents score 0.0.

    Like the real reranker, a document not scored before the deadline gets None. `delay` simulates a slow model.
    """

    def __init__(self):
        self.scores, self.delay = {}, 0.0

    def score_within(self, query, documents, deadline):
        if self.delay:
            time.sleep(self.delay)
        return [None if time.monotonic() > deadline else next((value for marker, value in self.scores.items() if marker in document), 0.0)
                for document in documents]


class Service:
    """The memory service on a loopback 9xxx port, built with create_app and the designed fakes."""

    def __init__(self, tmp_path, monkeypatch):
        monkeypatch.setattr(server, "catalog_from_cli", lambda: None)
        self.config = MemoryConfig(data_dir=tmp_path / "memory")
        self.embedder, self.reranker = DesignedEmbedder(), DesignedReranker()
        self.store = open_memory_store(self.config, self.embedder)
        write_catalog(self.config.store_dir, ["mocktest", "linth"])
        self.snippets = SnippetStore(tmp_path / "snippet", tmp_path / "vault", self.embedder)
        self.app = create_app(self.config, lambda: self.embedder, open_memory=lambda config, embedder: self.store,
                              open_snippets=lambda embedder: self.snippets, load_reranker=lambda: self.reranker)
        self.http, self.thread, self.base, self.counter = None, None, None, 0
        self.sock = None

    def _start(self):
        self.sock = socket.socket()
        ports = list(range(9000, 10000))
        random.shuffle(ports)
        for port in ports:
            try:
                self.sock.bind(("127.0.0.1", port))
                break
            except OSError:
                continue
        else:
            self.sock.close()
            pytest.fail("No free loopback port in the 9xxx range")
        self.sock.listen()
        self.base = f"http://127.0.0.1:{port}"
        self.http = uvicorn.Server(uvicorn.Config(self.app, log_level="error"))
        self.thread = threading.Thread(target=self.http.run, kwargs={"sockets": [self.sock]})
        self.thread.start()
        deadline = time.monotonic() + 10
        while not self.http.started and self.thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert self.http.started, "Memory service did not start"

    def close(self):
        if self.http is not None:
            self.http.should_exit = True
            self.thread.join(timeout=10)
            self.sock.close()
            assert not self.thread.is_alive(), "Memory service did not stop"

    def _ensure_started(self):
        if self.http is None:
            self._start()

    def record(self, project, abstract, similarity):
        self.embedder.design(abstract, similarity)
        self.counter += 1
        self.store.record(**entity(project, f"note-{self.counter}", abstract))

    def capture(self, title, text, similarity):
        self.embedder.design(text, similarity)
        self._ensure_started()
        self.counter += 1
        document = {"kind": "web", "source": {"url": f"https://example.org/page-{self.counter}", "title": title},
                    "content": text, "producer": "cos"}
        request = Request(f"{self.base}/ephemeral/documents", json.dumps(document).encode(), {"Content-Type": "application/json"})
        assert json.load(urlopen(request, timeout=10))["ok"]

    def add_snippet(self, text, similarity):
        self.embedder.design(text, similarity)
        self.counter += 1
        self.snippets.add(title=text, summary=text, useful_when=[text], origin=f"https://example.org/snippet-{self.counter}",
                          doc_id=None, markdown=text)

    def search(self, arguments):
        self._ensure_started()

        async def run():
            async with streamable_http_client(f"{self.base}/mcp/read") as (read, write, _), ClientSession(read, write) as session:
                await session.initialize()
                return (await session.call_tool("memory_search", arguments)).structuredContent

        payload = asyncio.run(run())
        assert payload["ok"], payload
        return payload["data"]


@pytest.fixture
def service(tmp_path, monkeypatch):
    harness = Service(tmp_path, monkeypatch)
    try:
        yield harness
    finally:
        harness.close()


def labels(names):
    return [] if not names.strip() else [name.strip() for name in names.split(",")]


def label(result):
    return result["item"].get("abstract") or result["item"]["text"]


# -- Given

@given(parsers.parse('a long-term memory "{abstract}" in project "{project}" with similarity {similarity}'))
def memory_with_similarity(service, abstract, project, similarity):
    service.record(project, abstract, float(similarity))


@given(parsers.parse('a web passage "{text}" from "{title}" with similarity {similarity}'))
def web_passage(service, text, title, similarity):
    service.capture(title, text, float(similarity))


@given(parsers.parse('a snippet "{text}" with similarity {similarity}'))
def snippet_with_similarity(service, text, similarity):
    service.add_snippet(text, float(similarity))


@given(parsers.parse('the reranker scores "{abstract}" {score}'))
def reranker_score(service, abstract, score):
    service.reranker.scores[abstract] = float(score)


@given("the memory and web sources wait for each other")
def sources_meet(service):
    # Both sources embed the question once, so a barrier of two releases only when they are both running.
    service.embedder.barrier = threading.Barrier(2, timeout=5)


@given("the web source raises an error")
def web_source_raises(service, monkeypatch):
    def fail(self, *args, **kwargs):
        raise RuntimeError("web store unavailable")

    monkeypatch.setattr(EphemeralStore, "find", fail)


@given("the reranker takes longer than the rerank budget")
def reranker_overruns(service, monkeypatch):
    # The budget is a module constant of memory.reads, where the reranking loop lives; a small value keeps the test quick.
    monkeypatch.setattr(reads, "RERANK_BUDGET_MS", 50)
    service.reranker.delay = 0.2


# -- When

@when(parsers.parse('memory_search asks "{question}"'), target_fixture="found")
def ask(service, question):
    return service.search({"intent": question, "queries": [question]})


@when(parsers.parse('memory_search asks "{question}" with snippets'), target_fixture="found")
def ask_with_snippets(service, question):
    return service.search({"intent": question, "queries": [question], "snippets": True})


@when(parsers.parse('memory_search asks "{question}" for project "{project}"'), target_fixture="found")
def ask_for_project(service, question, project):
    return service.search({"intent": question, "queries": [question], "project": project})


# -- Then

@then(parsers.parse('the results come from "{first}" and "{second}"'))
def results_come_from(found, first, second):
    assert {result["source"] for result in found["results"]} >= {first, second}


@then(parsers.parse('the sources report "{name}" as "{state}"'))
def source_state(found, name, state):
    assert found["sources"][name] == state


@then(parsers.parse('the sources do not include "{name}"'))
def source_absent(found, name):
    assert name not in found["sources"]


@then(parsers.parse('the status is "{status}"'))
def status_is(found, status):
    assert found["status"] == status


@then(parsers.parse('the status is not "{status}"'))
def status_is_not(found, status):
    assert found["status"] != status


@then(parsers.parse('the result labels are "{names}"'))
def result_labels(found, names):
    assert [label(result) for result in found["results"]] == labels(names)


@then(parsers.re(r'the held results are "(?P<held>[^"]*)" and the reranked results are "(?P<reranked>[^"]*)"'))
def held_then_reranked(found, held, reranked):
    assert [label(result) for result in found["results"] if result["via"] == "held"] == labels(held)
    assert [label(result) for result in found["results"] if result["via"] == "reranked"] == labels(reranked)
    assert [result["via"] for result in found["results"]] == ["held"] * len(labels(held)) + ["reranked"] * len(labels(reranked))


@then(parsers.parse('the response reports reranked "{value}"'))
def reranked_flag(found, value):
    assert found["reranked"] is (value == "true")


@then(parsers.parse("there are at most {count:d} results"))
def at_most(found, count):
    assert len(found["results"]) <= count


@then(parsers.parse('the result "{name}" has scope "{scope}" in project "{project}"'))
def result_scope(found, name, scope, project):
    [result] = [result for result in found["results"] if label(result) == name]
    assert (result["item"]["scope"], result["item"]["project"]) == (scope, project)


@then(parsers.parse('the snippets are "{names}"'))
def snippet_labels(found, names):
    assert [snippet["title"] for snippet in found["snippets"]] == labels(names)


@then("the snippets are empty")
def snippets_empty(found):
    assert found["snippets"] == []
