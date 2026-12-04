"""Snippet notes: YAML frontmatter plus Markdown, the durable record the index is rebuilt from."""

import re

import yaml

CONTENT = "\n## Content\n\n"


def render(fields: dict, markdown: str) -> str:
    return f"---\n{yaml.safe_dump(fields, sort_keys=False, allow_unicode=True)}---\n\n{markdown}"


def parse(text: str) -> tuple[dict, str]:
    if not text.startswith("---\n") or (end := text.find("\n---\n", 3)) == -1:
        raise ValueError("note has no frontmatter")
    fields = yaml.safe_load(text[4:end + 1]) or {}
    if not isinstance(fields, dict):
        raise ValueError("note frontmatter is not a mapping")
    body = text[end + 5:]
    return fields, body[1:] if body.startswith("\n") else body


def body(title: str, summary: str, origin: str, markdown: str) -> str:
    return f"# {title}\n\n## Summary\n\n{summary}\n\n## Source\n\n<{origin}>\n{CONTENT}{markdown}"


def content(note_body: str) -> str:
    at = note_body.find(CONTENT)
    return note_body[at + len(CONTENT):] if at != -1 else note_body


def slug(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:60].strip("-") or "snippet"
