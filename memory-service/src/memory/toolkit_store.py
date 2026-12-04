from pathlib import Path

from agent_memory.core.config import Config

from .embedding import load_memory_embedder
from .store import BattutaStore


def battuta_store_factory(root, agent="battuta"):
    vectors = Config.load(Path(root)).index.vector_enabled
    return BattutaStore(root, agent=agent, embedder=load_memory_embedder(Path.home()) if vectors else None)
