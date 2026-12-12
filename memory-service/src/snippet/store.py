"""SQLite index of snippet notes: one vector per useful-when line, the summary, and each chunk."""

from contextlib import closing
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3

import numpy as np
from retrieval import hybrid

from . import notes

SNIPPET_TASK = "Reference notes useful in the given conversation situation"
KINDS = ("useful_when", "summary", "chunk")
SCHEMA = """
create table if not exists snippets (id text primary key, title text, origin text, doc_id text, note_path text,
                                     summary text, useful_when text, saved text);
create table if not exists entries (snippet_id text, kind text, text text, start integer, end integer, vector blob);
create index if not exists entries_snippet on entries (snippet_id);
"""


def _text(value, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} is required")
    return value.strip()


class SnippetStore:
    def __init__(self, root: Path, vault: Path | None, embedder):
        self.root, self.vault, self.embedder = Path(root), Path(vault) if vault else None, embedder

    def _db(self) -> sqlite3.Connection:
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        db = sqlite3.connect(self.root / "index.db")
        db.row_factory = sqlite3.Row
        db.executescript(SCHEMA)
        return db

    # -- writes
    def add(self, title, summary, useful_when, origin, doc_id, markdown) -> dict:
        title, summary, markdown = _text(title, "title"), _text(summary, "summary"), _text(markdown, "markdown")
        if not re.match(r"https?://\S+$", origin or "") and not os.path.isabs(origin or ""):
            raise ValueError("origin must be an http(s) URL or an absolute path")
        lines = [line.strip() for line in useful_when or [] if isinstance(line, str) and line.strip()]
        if not lines:
            raise ValueError("useful_when needs at least one line")
        if self.vault is None:
            raise ValueError("OBSIDIAN_FOLDER is not set; snippets are saved in the Obsidian vault")
        snippet_id = hashlib.sha256(origin.encode()).hexdigest()[:12]
        fields = {"id": snippet_id, "title": title, "origin": origin, "doc_id": doc_id or None, "saved": date.today().isoformat(),
                  "summary": summary, "useful_when": lines, "tags": ["snippet"]}
        path = self._note_path(snippet_id, title)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f".{path.name}.tmp")
        temporary.write_text(notes.render(fields, notes.body(title, summary, origin, markdown)), encoding="utf-8")
        os.replace(temporary, path)
        self._index(fields, markdown, path)
        return {"id": snippet_id, "title": title, "note_path": str(path)}

    def _note_path(self, snippet_id: str, title: str) -> Path:
        with closing(self._db()) as db:
            row = db.execute("select note_path from snippets where id = ?", (snippet_id,)).fetchone()
        if row:
            return Path(row["note_path"])
        path = self.vault / f"{notes.slug(title)}.md"
        if path.exists():
            try:
                same = notes.parse(path.read_text(encoding="utf-8"))[0].get("id") == snippet_id
            except ValueError:
                same = False
            if not same:
                path = self.vault / f"{notes.slug(title)}-{snippet_id[:6]}.md"
        return path

    def _index(self, fields: dict, markdown: str, path: Path) -> None:
        entries = [("useful_when", line, None, None) for line in fields["useful_when"]]
        entries.append(("summary", fields["summary"], None, None))
        entries += [("chunk", text, start, end) for start, end, text in self.embedder.chunk(markdown)]
        vectors = self.embedder.embed_documents([text for _kind, text, _start, _end in entries])
        with closing(self._db()) as db, db:
            db.execute("delete from entries where snippet_id = ?", (fields["id"],))
            db.execute("insert or replace into snippets values (?, ?, ?, ?, ?, ?, ?, ?)",
                       (fields["id"], fields["title"], fields["origin"], fields.get("doc_id"), str(path), fields["summary"],
                        json.dumps(fields["useful_when"]), str(fields.get("saved") or "")))
            db.executemany("insert into entries values (?, ?, ?, ?, ?, ?)",
                           [(fields["id"], kind, text, start, end, np.asarray(vector, dtype=np.float32).tobytes())
                            for (kind, text, start, end), vector in zip(entries, vectors)])

    def rebuild(self) -> dict:
        with closing(self._db()) as db, db:
            db.execute("delete from entries")
            db.execute("delete from snippets")
        indexed, skipped = 0, []
        for path in sorted(self.vault.glob("*.md")) if self.vault and self.vault.is_dir() else []:
            try:
                fields, note_body = notes.parse(path.read_text(encoding="utf-8"))
                if not fields.get("id") or not fields.get("origin") or not fields.get("useful_when"):
                    raise ValueError("not a snippet note")
                self._index(fields, notes.content(note_body), path)
                indexed += 1
            except (ValueError, OSError, KeyError):
                skipped.append(path.name)
        return {"indexed": indexed, "skipped": skipped}

    # -- reads
    def search(self, query: str, limit: int = 3, kinds=None, exact: str | None = None) -> list[dict]:
        limit = max(1, min(int(limit), 20))
        with closing(self._db()) as db:
            snippets = {row["id"]: row for row in db.execute("select * from snippets")}
            if exact:
                rows = db.execute("select snippet_id, kind, text from entries where kind = 'chunk' and instr(lower(text), lower(?)) > 0"
                                  " order by snippet_id, start", (exact,)).fetchall()
                best = {}
                for row in rows:
                    best.setdefault(row["snippet_id"], (1.0, row))
            else:
                wanted = [kind for kind in kinds or KINDS if kind in KINDS]
                rows = db.execute(f"select snippet_id, kind, text, vector from entries where kind in ({','.join('?' * len(wanted))})",
                                  wanted).fetchall()
                if not rows or not query.strip():
                    return []
                vector = np.asarray(self.embedder.embed_query(query, task=SNIPPET_TASK), dtype=np.float32)
                scores = np.stack([np.frombuffer(row["vector"], dtype=np.float32) for row in rows]) @ vector
                best = {}
                for score, row in zip(scores.tolist(), rows):
                    if row["snippet_id"] not in best or score > best[row["snippet_id"]][0]:
                        best[row["snippet_id"]] = (score, row)
        ranked = sorted(best.items(), key=lambda item: (-item[1][0], item[0]))[:limit]
        return [{"id": snippet_id, "title": snippets[snippet_id]["title"], "origin": snippets[snippet_id]["origin"],
                 "note_path": snippets[snippet_id]["note_path"], "summary": snippets[snippet_id]["summary"],
                 "score": round(score, 4), "matched": {"kind": row["kind"], "text": row["text"]}}
                for snippet_id, (score, row) in ranked]

    def find(self, queries, entities=(), exclude=(), limit=2, floor=0.0) -> list[dict]:
        """Snippets for several queries at once, keyword plus vector over every entry, best first, at most `limit`.
        A snippet qualifies when an entry's vector similarity reaches `floor` or it matches an entity name; `matched` is
        its entry closest to the queries."""
        queries = [query for query in queries if isinstance(query, str) and query.strip()]
        excluded = set(exclude)
        with closing(self._db()) as db:
            snippets = {row["id"]: row for row in db.execute("select * from snippets")}
            rows = [row for row in db.execute("select snippet_id, kind, text, vector from entries order by snippet_id, start")
                    if row["snippet_id"] not in excluded]
        if not rows or not queries:
            return []
        keys = [row["snippet_id"] for row in rows]
        vectors = np.stack([np.frombuffer(row["vector"], dtype=np.float32) for row in rows])
        query_vectors = [self.embedder.embed_query(query, task=SNIPPET_TASK) for query in queries]
        texts = [f"{snippets[row['snippet_id']]['title']}\n{row['text']}" for row in rows]
        closest = (vectors @ np.asarray(query_vectors, dtype=np.float32).T).max(axis=1)
        found = []
        for item in hybrid.rank(keys, texts, vectors, queries, query_vectors, list(entities)):
            if item.similarity < floor and not item.entity:
                continue
            snippet = snippets[item.key]
            best = max((index for index, key in enumerate(keys) if key == item.key), key=lambda index: closest[index])
            found.append({"id": item.key, "title": snippet["title"], "origin": snippet["origin"], "note_path": snippet["note_path"],
                          "summary": snippet["summary"], "score": round(item.score, 4), "similarity": round(item.similarity, 4),
                          "matched": {"kind": rows[best]["kind"], "text": rows[best]["text"]}})
            if len(found) == limit:
                break
        return found

    def read(self, snippet_id: str, query: str | None = None, limit: int = 2) -> dict:
        with closing(self._db()) as db:
            snippet = db.execute("select * from snippets where id = ?", (str(snippet_id),)).fetchone()
            if snippet is None:
                raise ValueError("unknown snippet id")
            chunks = db.execute("select text, vector from entries where snippet_id = ? and kind = 'chunk' order by start",
                                (snippet["id"],)).fetchall()
        limit = max(1, min(int(limit), 10))
        if query and query.strip() and chunks:
            vector = np.asarray(self.embedder.embed_query(query, task=SNIPPET_TASK), dtype=np.float32)
            scores = np.stack([np.frombuffer(row["vector"], dtype=np.float32) for row in chunks]) @ vector
            chunks = [chunks[index] for index in np.argsort(-scores, kind="stable")[:limit]]
        return {"id": snippet["id"], "title": snippet["title"], "origin": snippet["origin"], "doc_id": snippet["doc_id"],
                "note_path": snippet["note_path"], "summary": snippet["summary"], "useful_when": json.loads(snippet["useful_when"]),
                "passages": [row["text"] for row in chunks[:limit]]}
