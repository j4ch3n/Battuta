import hashlib
from pathlib import Path

from memory.layout import initialize_store
from memory.store import BattutaStore, write_catalog


class HashEmbedder:
    """Deterministic stand-in for the ONNX model: shared words give similar vectors."""

    def _vector(self, text):
        vector = [0.0] * 32
        for word in text.lower().split():
            vector[hashlib.sha256(word.encode()).digest()[0] % 32] += 1.0
        norm = sum(value * value for value in vector) ** 0.5 or 1.0
        return [value / norm for value in vector]

    def embed_documents(self, texts):
        return [self._vector(text) for text in texts]

    def embed_query(self, text):
        return self._vector(text)


def make_store(directory, projects=("battuta", "mocktest"), distill_view=False) -> BattutaStore:
    root = Path(directory).resolve() / "store"
    initialize_store(root)
    write_catalog(root, list(projects))
    store = BattutaStore(root, embedder=HashEmbedder(), distill_view=distill_view)
    store.init()
    return store


def entity(project, subject, abstract, body="", **extra):
    return {"type": "entity", "fields": {"project": project, "subject": subject}, "abstract": abstract, "body": body, **extra}


def fact(project, subject, abstract):
    return {"type": "fact", "fields": {"project": project, "subject": subject}, "abstract": abstract}


def ids(result):
    return [item["id"] for item in result["results"]]


class SnippetEmbedder:
    """Stand-in with the snippet interface: word-overlap vectors, paragraph chunks with offsets."""

    def __init__(self):
        self.tasks = []

    def _vector(self, text):
        vector = [0.0] * 512
        for word in "".join(c if c.isalnum() else " " for c in text.lower()).split():
            vector[int.from_bytes(hashlib.sha256(word.encode()).digest()[:2], "big") % 512] += 1.0
        norm = sum(value * value for value in vector) ** 0.5 or 1.0
        return [value / norm for value in vector]

    def embed_documents(self, texts):
        return [self._vector(text) for text in texts]

    def embed_query(self, text, task="memory"):
        self.tasks.append(task)
        return self._vector(text)

    def chunk(self, text, chunk_size=400, chunk_overlap=50):
        chunks, start = [], 0
        for part in text.split("\n\n"):
            if part.strip():
                chunks.append((start, start + len(part), part))
            start += len(part) + 2
        return chunks



def mounted(mount):
    """A Starlette app around one part's (routes, run) mount, as the parent service hosts it."""
    from contextlib import asynccontextmanager
    from mcp.server.transport_security import TransportSecuritySettings
    from starlette.applications import Starlette
    routes, run = mount(TransportSecuritySettings(enable_dns_rebinding_protection=True,
                                                  allowed_hosts=["127.0.0.1:*", "localhost:*", "[::1]:*"], allowed_origins=[]))

    @asynccontextmanager
    async def lifespan(_app):
        async with run():
            yield

    return Starlette(routes=routes, lifespan=lifespan)


def passage(document, text, score=0.5, title="Page"):
    return {"document_id": document, "chunk": 0, "title": title, "url": f"https://example.org/{document}", "text": text, "score": score}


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
