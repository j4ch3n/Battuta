"""Private, rebuildable storage for temporarily captured source documents."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from datetime import UTC, datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import threading
from urllib.parse import unquote_plus, urlsplit

import numpy as np
from retrieval import hybrid

from .embedding import MEMORY_TASK

MAX_CONTENT = 8 * 1024 * 1024
SENSITIVE = ("token", "secret", "password", "passwd", "key", "auth", "credential", "session", "signature", "sig")
SCHEMA = """
create table if not exists documents (id text primary key, title text not null, url text not null);
create table if not exists chunks (document_id text not null, ordinal integer not null, text text not null, vector blob not null,
                                   primary key (document_id, ordinal));
"""


def _sync_dir(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _url(value):
    if not isinstance(value, str) or len(value) > 8192 or any(c.isspace() or ord(c) < 32 or c == "\\" for c in value):
        raise ValueError("Invalid source URL")
    try:
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None or parts.password is not None:
            raise ValueError("Invalid source URL")
        parts.port
    except ValueError:
        raise ValueError("Invalid source URL") from None
    base = value.split("#", 1)[0]
    if "?" not in base:
        return base
    prefix, query = base.split("?", 1)
    fields = []
    for field in query.split("&"):
        key, separator, _ = field.partition("=")
        decoded = unquote_plus(key).lower()
        if separator and (decoded == "code" or any(word in decoded for word in SENSITIVE)):
            field = key + "=%5Bredacted%5D"
        fields.append(field)
    return prefix + "?" + "&".join(fields)


def _validate(document):
    if not isinstance(document, dict) or set(document) != {"kind", "source", "content", "producer"}:
        raise ValueError("Invalid document")
    source = document["source"]
    if (document["kind"] != "web" or document["producer"] not in ("cos", "spark")
            or not isinstance(source, dict) or set(source) != {"url", "title"}):
        raise ValueError("Invalid document")
    title, content = source["title"], document["content"]
    if not isinstance(title, str) or len(title) > 1024 or not isinstance(content, str) or not content.strip():
        raise ValueError("Invalid document")
    try:
        title.encode("utf-8")
        if len(content.encode("utf-8")) > MAX_CONTENT:
            raise ValueError("Document too large")
        url = _url(source["url"])
        url.encode("utf-8")
    except UnicodeError:
        raise ValueError("Invalid document encoding") from None
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
    identifier = hashlib.sha256(f"web\0{url}\0{digest}".encode()).hexdigest()
    return {"version": 1, "id": identifier, "kind": "web", "source": {"url": url, "title": title},
            "content": content, "content_sha256": digest,
            "captured_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"), "producer": document["producer"]}


class EphemeralStore:
    def __init__(self, root, embedder):
        self.root, self.embedder = Path(root), embedder
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.active = self.root / "active"
        self.documents = self.active / "documents"
        self._lock = threading.RLock()
        self._capture_locks = [threading.Lock() for _ in range(64)]
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="ephemeral-embedding")
        with self._locked():
            self._recover()
            self.documents.mkdir(parents=True, exist_ok=True, mode=0o700)
            try:
                self._repair()
            except sqlite3.DatabaseError:
                (self.active / "index.db").unlink(missing_ok=True)
                self._repair()

    @contextmanager
    def _locked(self):
        with self._lock, open(self.root / ".lock", "a+b") as lock:
            os.chmod(lock.name, 0o600)
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

    def _db(self):
        db = sqlite3.connect(self.active / "index.db")
        os.chmod(self.active / "index.db", 0o600)
        db.row_factory = sqlite3.Row
        try:
            db.executescript(SCHEMA)
        except Exception:
            db.close()
            raise
        return db

    def _prepare(self, record):
        chunks = self.embedder.chunk(record["content"])
        prepared = []
        for start in range(0, len(chunks), 4):
            batch = chunks[start:start + 4]
            vectors = self._pool.map(lambda chunk: self.embedder.embed_documents([chunk[2]])[0], batch)
            prepared.extend((chunk[2], np.asarray(vector, dtype=np.float32).tobytes()) for chunk, vector in zip(batch, vectors))
        return prepared

    def _index(self, db, record, prepared):
        db.execute("delete from chunks where document_id = ?", (record["id"],))
        db.execute("insert or replace into documents values (?, ?, ?)",
                   (record["id"], record["source"]["title"], record["source"]["url"]))
        db.executemany("insert into chunks values (?, ?, ?, ?)",
                       [(record["id"], ordinal, text, vector) for ordinal, (text, vector) in enumerate(prepared)])

    def _persist(self, record):
        path = self.documents / f"{record['id']}.json"
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8")), False
        fd, temporary = tempfile.mkstemp(dir=self.documents, prefix=".capture-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as output:
                json.dump(record, output, ensure_ascii=False)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, path)
            _sync_dir(self.documents)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        return record, True

    def put(self, document):
        record = _validate(document)
        with self._capture_locks[int(record["id"][:2], 16) % len(self._capture_locks)]:
            return self._put(record)

    def _put(self, record):
        chunks = self.embedder.chunk(record["content"])
        with self._locked():
            self._recover()
            self.documents.mkdir(parents=True, exist_ok=True, mode=0o700)
            path = self.documents / f"{record['id']}.json"
            if path.exists():
                record = json.loads(path.read_text(encoding="utf-8"))
                with closing(self._db()) as db:
                    if self._indexed(db, record, chunks):
                        return {"id": record["id"], "created": False}
        try:
            prepared = self._prepare(record)
        except Exception:
            with self._locked():
                self._recover()
                self.documents.mkdir(parents=True, exist_ok=True, mode=0o700)
                self._persist(record)
            raise
        with self._locked():
            self._recover()
            self.documents.mkdir(parents=True, exist_ok=True, mode=0o700)
            record, created = self._persist(record)
            with closing(self._db()) as db, db:
                self._index(db, record, prepared)
        return {"id": record["id"], "created": created}

    def rebuild(self):
        with self._locked():
            self._recover()
            self._rebuild()

    def prepare_dream(self):
        with self._locked():
            if self._recover() is False:
                raise RuntimeError("Ephemeral cleanup unavailable")

    def _rebuild(self):
        with closing(self._db()) as db, db:
            db.execute("delete from chunks")
            db.execute("delete from documents")
            for path in sorted(self.documents.glob("*.json")):
                record = json.loads(path.read_text(encoding="utf-8"))
                self._index(db, record, self._prepare(record))

    def _indexed(self, db, record, expected):
        indexed = db.execute("select title, url from documents where id = ?", (record["id"],)).fetchone()
        chunks = db.execute("select ordinal, text, vector from chunks where document_id = ? order by ordinal", (record["id"],)).fetchall()
        return (indexed is not None and indexed["title"] == record["source"]["title"] and indexed["url"] == record["source"]["url"]
                and [(row["ordinal"], row["text"]) for row in chunks] == [(i, chunk[2]) for i, chunk in enumerate(expected)]
                and all(isinstance(row["vector"], bytes) and row["vector"] and len(row["vector"]) % 4 == 0 for row in chunks))

    def _repair(self):
        with closing(self._db()) as db, db:
            paths = sorted(self.documents.glob("*.json"))
            ids = {path.stem for path in paths}
            for row in db.execute("select id from documents").fetchall():
                if row["id"] not in ids:
                    db.execute("delete from chunks where document_id = ?", (row["id"],))
                    db.execute("delete from documents where id = ?", (row["id"],))
            for path in paths:
                record = json.loads(path.read_text(encoding="utf-8"))
                if not self._indexed(db, record, self.embedder.chunk(record["content"])):
                    self._index(db, record, self._prepare(record))

    def _recover(self):
        marker = self.root / "cleanup.json"
        if marker.is_symlink() or self.active.is_symlink() or self.documents.is_symlink():
            raise ValueError("Invalid ephemeral generation")
        if not marker.exists():
            return
        details = json.loads(marker.read_text(encoding="utf-8"))
        detached = self.root / "detached"
        state_path = self.root.parent / "store" / ".state" / "battuta-dream.json"
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            state = {}
        succeeded = state.get("status") == "succeeded" and state.get("started_at") == details["started_at"]
        if detached.is_symlink():
            raise ValueError("Invalid ephemeral generation")
        if (detached / "documents").is_symlink():
            raise ValueError("Invalid ephemeral generation")
        if detached.exists() and not succeeded:
            self.documents.mkdir(parents=True, exist_ok=True, mode=0o700)
            for path in (detached / "documents").glob("*.json"):
                if path.is_symlink() or len(path.stem) != 64 or any(c not in "0123456789abcdef" for c in path.stem):
                    raise ValueError("Invalid ephemeral record")
                destination = self.documents / path.name
                if not destination.exists():
                    os.replace(path, destination)
            _sync_dir(self.documents)
            _sync_dir(detached / "documents")
            old_index = detached / "index.db"
            if old_index.exists():
                try:
                    with closing(self._db()) as db, db:
                        db.execute("attach database ? as old", (str(old_index),))
                        tables = {
                            table: [row["name"] for row in db.execute(f"pragma old.table_info({table})")]
                            for table in ("documents", "chunks")
                        }
                        valid_schema = tables == {"documents": ["id", "title", "url"],
                                                  "chunks": ["document_id", "ordinal", "text", "vector"]}
                        if valid_schema:
                            db.execute("insert or ignore into documents select * from old.documents")
                            db.execute("insert or ignore into chunks select * from old.chunks")
                    if not valid_schema:
                        self._repair()
                except sqlite3.DatabaseError as error:
                    if getattr(error, "sqlite_errorcode", None) not in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB):
                        raise
                    (self.active / "index.db").unlink(missing_ok=True)
                    self._repair()
        try:
            if detached.exists():
                shutil.rmtree(detached)
            marker.unlink()
            _sync_dir(self.root)
        except OSError:
            if not succeeded:
                raise
            return False
        return True

    def clear_after_dream(self, state, report):
        with self._locked():
            self._recover()
            marker = self.root / "cleanup.json"
            started_at = state._load()["started_at"]
            fd, temporary = tempfile.mkstemp(dir=self.root, prefix=".cleanup-")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as output:
                    json.dump({"started_at": started_at}, output)
                    output.flush()
                    os.fsync(output.fileno())
                os.replace(temporary, marker)
                _sync_dir(self.root)
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)
            try:
                os.replace(self.active, self.root / "detached")
                self.documents.mkdir(parents=True, mode=0o700)
                _sync_dir(self.root)
                state.finish(True, report=report)
            except Exception:
                if state._load().get("status") == "succeeded" and state._load().get("started_at") == started_at:
                    return False
                self._recover()
                raise
            if not self._recover():
                report.setdefault("warnings", []).append("Ephemeral cleanup will be retried")
                try:
                    state.finish(True, report=report)
                except OSError:
                    pass
                return False
        return True

    def search(self, query, limit):
        with self._locked():
            self._recover()
            self.documents.mkdir(parents=True, exist_ok=True, mode=0o700)
            return self._search(query, limit)

    def find(self, queries, entities=(), exclude=(), limit=2, floor=0.0):
        """Passages for several queries at once, keyword plus vector, best first. A passage qualifies when its vector
        similarity reaches `floor` or it matches an entity name; `score` is the fused rank score, `similarity` the vector one."""
        with self._locked():
            self._recover()
            self.documents.mkdir(parents=True, exist_ok=True, mode=0o700)
            with closing(self._db()) as db:
                rows = db.execute("select documents.id, documents.title, documents.url, chunks.ordinal, chunks.text, chunks.vector "
                                  "from chunks join documents on documents.id = chunks.document_id").fetchall()
        queries = [query for query in queries if query.strip()]
        excluded = set(exclude)
        rows = [row for row in rows if f"{row['id']}:{row['ordinal']}" not in excluded]
        if not rows or not queries:
            return []
        keys = [f"{row['id']}:{row['ordinal']}" for row in rows]
        vectors = np.stack([np.frombuffer(row["vector"], dtype=np.float32) for row in rows])
        query_vectors = [self.embedder.embed_query(query, task=MEMORY_TASK) for query in queries]
        by_key = dict(zip(keys, rows))
        found = []
        for item in hybrid.rank(keys, [f"{row['title']}\n{row['text']}" for row in rows], vectors, queries, query_vectors, list(entities)):
            if item.similarity < floor and not item.entity:
                continue
            row = by_key[item.key]
            found.append({"id": item.key, "document_id": row["id"], "chunk": row["ordinal"], "title": row["title"], "url": row["url"],
                          "text": row["text"][:2000], "score": item.score, "similarity": item.similarity})
            if len(found) == limit:
                break
        return found

    def _search(self, query, limit):
        with closing(self._db()) as db:
            rows = db.execute("select documents.id, documents.title, documents.url, chunks.ordinal, chunks.text, chunks.vector "
                              "from chunks join documents on documents.id = chunks.document_id").fetchall()
            if not rows or not query.strip():
                return []
            vector = np.asarray(self.embedder.embed_query(query, task=MEMORY_TASK), dtype=np.float32)
            scores = np.stack([np.frombuffer(row["vector"], dtype=np.float32) for row in rows]) @ vector
            order = sorted(range(len(rows)), key=lambda i: (-scores[i], rows[i]["id"], rows[i]["ordinal"]))[:limit]
            return [{"document_id": rows[i]["id"], "chunk": rows[i]["ordinal"], "title": rows[i]["title"],
                     "url": rows[i]["url"], "text": rows[i]["text"][:2000], "score": float(scores[i])} for i in order]
