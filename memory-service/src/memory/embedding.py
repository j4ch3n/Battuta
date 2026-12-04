"""Memory's view of the shared embedder: agent-memory calls embed_query(text), so the memory task is bound here."""
from pathlib import Path

MEMORY_TASK = "Given a question, retrieve memories that answer it"


class TaskEmbedder:
    def __init__(self, embedder, task: str = MEMORY_TASK):
        self.embedder, self.task = embedder, task

    def embed_documents(self, texts):
        return self.embedder.embed_documents(texts)

    def embed_query(self, text):
        return self.embedder.embed_query(text, task=self.task)


def load_memory_embedder(home: Path) -> TaskEmbedder:
    """For commands that run without the service (dream, toolkit, doctor)."""
    from embedding.embedder import load_embedder
    return TaskEmbedder(load_embedder(home))
