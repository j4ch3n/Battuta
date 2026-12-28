"""Checklist state files in a spec folder: lock.json and progress.json.

Every write holds the specs lock, re-reads the file inside it, and replaces it atomically. The ``by`` value is a
role string the caller declares (all bots share one host account), so it is a record, not authentication.
"""

from datetime import datetime, timezone
import json
from pathlib import Path
import re

import click

from .models import project_name
from .specs_lock import WAIT_SECONDS, specs_lock
from .storage import atomic_write, read_text

LOCK_FILE = "lock.json"
PROGRESS_FILE = "progress.json"
HISTORY_DIR = "history"
UNLOCK_FILE = "unlock.json"
REOPENED = "reopened"
CHECKLIST_FILE = "checklist.md"
PROGRESS_KINDS = ("todos", "criteria")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_VERSION = re.compile(r"v([1-9][0-9]*)")
_ARCHIVE = re.compile(rf"{HISTORY_DIR}/(?!\.\.?$)[A-Za-z0-9._-]+")


def spec_folder(specs_root: Path, spec: str) -> Path:
    """The existing spec folder named ``spec`` directly under ``specs_root``."""
    try:
        project_name(spec)
    except ValueError as error:
        raise click.ClickException(f"invalid spec folder name: {error}") from error
    folder = specs_root / spec
    if folder.is_symlink() or not folder.is_dir():
        raise click.ClickException(f"spec folder does not exist: {folder}")
    return folder


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read_json(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        data = json.loads(read_text(path))
    except (OSError, ValueError) as error:
        raise click.ClickException(f"{path} is not readable JSON: {error}") from error
    if not isinstance(data, dict):
        raise click.ClickException(f"{path} must hold a JSON object")
    return data


def _write_json(path: Path, data: dict) -> None:
    atomic_write(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def _text(name: str, value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise click.ClickException(f"{name} must not be blank")
    return value.strip()


def read_lock(spec_dir: Path) -> dict | None:
    return _read_json(spec_dir / LOCK_FILE)


def version_number(version) -> int:
    """The number in a ``v<number>`` spec version."""
    match = _VERSION.fullmatch(version) if isinstance(version, str) else None
    if not match:
        raise click.ClickException(f"spec version must look like v<number> (for example v3), got: {version!r}")
    return int(match[1])


def read_unlock(spec_dir: Path) -> dict | None:
    """The pending unlock record, or nothing; a malformed record is an error, not silently ignored."""
    path = spec_dir / UNLOCK_FILE
    data = _read_json(path)
    if data is None:
        return None
    for field in ("target_version", "archived_to", "unlocked_by", "unlocked_at"):
        if not isinstance(data.get(field), str) or not data[field].strip():
            raise click.ClickException(f"{path} has no valid {field}")
    version_number(data["target_version"])
    if not _ARCHIVE.fullmatch(data["archived_to"]):
        raise click.ClickException(f"{path} names an archive outside {HISTORY_DIR}/: {data['archived_to']}")
    return data


def lock_record(*, spec_version: str, spec_sha256: str, checklist_sha256: str, by: str) -> dict:
    """The validated lock.json content for a lock being taken now."""
    record = {"spec_version": _text("spec version", spec_version)}
    for name, value in (("spec_sha256", spec_sha256), ("checklist_sha256", checklist_sha256)):
        if not isinstance(value, str) or not _SHA256.fullmatch(value):
            raise click.ClickException(f"{name} must be 64 lowercase hex characters")
        record[name] = value
    record["locked_by"] = _text("locked by", by)
    record["locked_at"] = utc_now()
    return record


def write_lock(spec_dir: Path, *, spec_version: str, spec_sha256: str, checklist_sha256: str, by: str,
               wait: float = WAIT_SECONDS) -> dict:
    """Record the first lock once; an existing lock.json is never overwritten here.

    A spec with a pending unlock.json is re-locked through ``checklist_unlock.lock_spec`` instead.
    """
    record = lock_record(spec_version=spec_version, spec_sha256=spec_sha256, checklist_sha256=checklist_sha256, by=by)
    with specs_lock(spec_dir.parent, wait=wait):
        if (spec_dir / LOCK_FILE).exists():
            raise click.ClickException(f"{spec_dir.name} is already locked; re-lock goes through unlock")
        if (spec_dir / UNLOCK_FILE).exists():
            raise click.ClickException(f"{spec_dir.name} has a pending unlock; lock it through the unlock route")
        _write_json(spec_dir / LOCK_FILE, record)
    return record


def read_progress(spec_dir: Path) -> dict:
    data = _read_json(spec_dir / PROGRESS_FILE) or {}
    return _validated_progress(data, spec_dir / PROGRESS_FILE)


def _validated_progress(data: dict, path: Path) -> dict:
    progress = {kind: data.get(kind, {}) for kind in PROGRESS_KINDS}
    for kind, entries in progress.items():
        if not isinstance(entries, dict):
            raise click.ClickException(f"{path}: '{kind}' must be an object keyed by id")
    return progress


def record_progress(spec_dir: Path, kind: str, item_id: str, fields: dict, *, by: str,
                    wait: float = WAIT_SECONDS, require_lock: bool = False) -> dict:
    """Set one todo or criterion entry, stamped with who and when, keeping every other entry.

    With ``require_lock`` the checklist lock is checked while the specs lock is held, so a concurrent unlock
    cannot slip between the check and the write.
    """
    if kind not in PROGRESS_KINDS:
        raise click.ClickException(f"progress kind must be one of {', '.join(PROGRESS_KINDS)}")
    entry = {**fields, "by": _text("by", by), "at": utc_now()}
    path = spec_dir / PROGRESS_FILE
    with specs_lock(spec_dir.parent, wait=wait):
        if require_lock and not (spec_dir / LOCK_FILE).exists():
            raise click.ClickException(f"{spec_dir.name} is not locked; lock the checklist before ticking or judging")
        progress = _validated_progress(_read_json(path) or {}, path)
        previous = progress[kind].get(item_id)
        if isinstance(previous, dict) and previous.get("history"):
            entry["history"] = previous["history"]  # reopened records stay append-only
        progress[kind][item_id] = entry
        _write_json(path, progress)
    return entry


def _require_locked(spec_dir: Path, action: str) -> dict:
    lock = read_lock(spec_dir)
    if lock is None:
        raise click.ClickException(f"{spec_dir.name} is not locked; lock the checklist before {action}")
    return lock


def reopen_criteria(spec_dir: Path, criteria: list[str], *, by: str, reason: str | None = None,
                    wait: float = WAIT_SECONDS) -> dict:
    """Set the named criteria to ``reopened``, moving each one's earlier record into its ``history`` list.

    All named criteria are checked first; if any cannot be reopened nothing is written. Only progress.json changes.
    """
    by = _text("by", by)
    reason = reason.strip() if isinstance(reason, str) and reason.strip() else None
    path = spec_dir / PROGRESS_FILE
    with specs_lock(spec_dir.parent, wait=wait):
        _require_locked(spec_dir, "reopening criteria")
        progress = _validated_progress(_read_json(path) or {}, path)
        entries = progress["criteria"]
        for criterion in criteria:
            entry = entries.get(criterion)
            if not isinstance(entry, dict) or entry.get("verdict") not in ("pass", "fail"):
                state = REOPENED if isinstance(entry, dict) and entry.get("verdict") == REOPENED else "no verdict"
                raise click.ClickException(
                    f"{criterion} cannot be reopened: it has {'already been reopened' if state == REOPENED else 'no verdict yet'}")
        at = utc_now()
        for criterion in criteria:
            previous = dict(entries[criterion])
            history = list(previous.pop("history", []) or [])
            history.append({**previous, "reopened_by": by, "reopened_at": at})
            entries[criterion] = {"verdict": REOPENED, "by": by, "at": at,
                                  **({"reason": reason} if reason else {}), "history": history}
        _write_json(path, progress)
    return {criterion: entries[criterion] for criterion in criteria}
