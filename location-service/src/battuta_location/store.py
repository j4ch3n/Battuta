"""SQLite store for result sets, 7-day retention and daily upstream quotas."""

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import secrets
import sqlite3
from typing import Callable, Iterator

from .config import RETENTION_SECONDS, LocationError

SCHEMA = """
CREATE TABLE IF NOT EXISTS maps (map_id TEXT PRIMARY KEY, kind TEXT NOT NULL, payload TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS items (item_id TEXT PRIMARY KEY, map_id TEXT NOT NULL, source_id TEXT NOT NULL,
  name TEXT NOT NULL, address TEXT NOT NULL, lat REAL NOT NULL, lng REAL NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS quota (api TEXT NOT NULL, day TEXT NOT NULL, used INTEGER NOT NULL, PRIMARY KEY (api, day));
"""


@dataclass(frozen=True)
class Item:
    item_id: str
    source_id: str  # Google place_id, or relation/<n> for OSM trails
    name: str
    address: str
    lat: float
    lng: float


def new_item(source_id: str, name: str, address: str, lat: float, lng: float) -> Item:
    return Item(f"i_{secrets.token_hex(5)}", source_id, name, address, lat, lng)


class Store:
    def __init__(self, path: Path, now: Callable[[], float]):
        self.path = Path(path)
        self.now = now
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path)
        try:
            with db:
                yield db
        finally:
            db.close()

    def save_map(self, kind: str, payload: dict, items: list[Item]) -> str:
        self.purge()
        map_id = f"m_{secrets.token_hex(6)}"
        created = self.now()
        with self._db() as db:
            db.execute("INSERT INTO maps VALUES (?, ?, ?, ?)", (map_id, kind, json.dumps(payload), created))
            db.executemany(
                "INSERT INTO items VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [(i.item_id, map_id, i.source_id, i.name, i.address, i.lat, i.lng, created) for i in items],
            )
        return map_id

    def load_map(self, map_id: str) -> dict:
        with self._db() as db:
            row = db.execute("SELECT kind, payload, created FROM maps WHERE map_id = ?", (map_id,)).fetchone()
        if row is None or self.now() - row[2] > RETENTION_SECONDS:
            raise LocationError("map_not_found", "map not found or expired; run the search again")
        return {"kind": row[0], **json.loads(row[1])}

    def items(self, item_ids: list[str]) -> list[Item]:
        if not item_ids:
            return []
        marks = ",".join("?" * len(item_ids))
        with self._db() as db:
            rows = db.execute(
                f"SELECT item_id, source_id, name, address, lat, lng FROM items WHERE item_id IN ({marks})",
                item_ids,
            ).fetchall()
        found = {row[0]: Item(*row) for row in rows}
        return [found[item_id] for item_id in item_ids if item_id in found]

    def count(self, api: str, limit: int) -> None:
        day = datetime.fromtimestamp(self.now(), timezone.utc).date().isoformat()
        with self._db() as db:
            row = db.execute("SELECT used FROM quota WHERE api = ? AND day = ?", (api, day)).fetchone()
            if row and row[0] >= limit:
                raise LocationError("quota_exhausted", f"daily {api} limit reached; try again tomorrow")
            db.execute(
                "INSERT INTO quota VALUES (?, ?, 1) ON CONFLICT (api, day) DO UPDATE SET used = used + 1",
                (api, day),
            )

    def purge(self) -> None:
        cutoff = self.now() - RETENTION_SECONDS
        with self._db() as db:
            db.execute("DELETE FROM items WHERE created < ?", (cutoff,))
            db.execute("DELETE FROM maps WHERE created < ?", (cutoff,))
        exports = self.path.parent / "exports"
        if exports.is_dir():
            for export in exports.iterdir():
                if export.is_file() and export.stat().st_mtime < cutoff:
                    export.unlink(missing_ok=True)
