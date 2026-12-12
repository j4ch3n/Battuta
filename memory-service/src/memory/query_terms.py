"""Keyword-side query terms without stopwords; vector search still embeds the whole query."""
from agent_memory.core import search_index
from retrieval.hybrid import terms as query_terms

# shortcut: patches the pinned agent-memory's keyword query builder; move upstream into query_tokens when it gains stopwords.
search_index.query_tokens = query_terms
