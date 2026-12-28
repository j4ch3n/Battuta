"""The change route's two halves: `unlock` names a new spec version, and the next `lock` carries progress over.

``unlock`` archives the lock, the progress and the checklist under ``history/``, records ``unlock.json`` and removes
``lock.json`` last, so any earlier failure leaves the spec locked as it was. While unlocked the checklist can be
rewritten; ``lock`` then accepts the target version or a newer one, rebuilds ``progress.json`` from the archive, and
removes ``unlock.json`` last. A pass is carried only for an item whose id and text are unchanged.
"""

import os
from pathlib import Path
import re
import shutil

import click

from .checklist_items import parse_checklist
from .checklist_state import (CHECKLIST_FILE, HISTORY_DIR, LOCK_FILE, PROGRESS_FILE, PROGRESS_KINDS, UNLOCK_FILE,
                              _read_json, _require_locked, _text, _validated_progress, _write_json, lock_record,
                              read_unlock, utc_now, version_number)
from .specs_lock import WAIT_SECONDS, specs_lock
from .storage import atomic_write, file_errors, read_text


def _remove(path: Path) -> None:
    os.unlink(path)


def _archive_dir(spec_dir: Path, version: str) -> Path:
    stamp = utc_now().replace("-", "").replace(":", "")
    name = f"{stamp}-{re.sub(r'[^A-Za-z0-9._]', '_', version)}"
    archive = spec_dir / HISTORY_DIR / name
    counter = 1
    while archive.exists():
        counter += 1
        archive = spec_dir / HISTORY_DIR / f"{name}-{counter}"
    return archive


def _roll_back_unlock(spec_dir: Path, archive: Path, previous_unlock: str | None) -> None:
    """Remove the partial archive and restore unlock.json as it was; lock.json and progress.json are never touched."""
    shutil.rmtree(archive, ignore_errors=True)
    try:
        (spec_dir / HISTORY_DIR).rmdir()  # only succeeds when this attempt created it
    except OSError:
        pass
    path = spec_dir / UNLOCK_FILE
    try:
        if previous_unlock is None:
            path.unlink(missing_ok=True)
        else:
            atomic_write(path, previous_unlock)
    except (OSError, click.ClickException):
        pass


def unlock(spec_dir: Path, *, spec_version: str, by: str, wait: float = WAIT_SECONDS) -> dict:
    """Archive the locked state, record who unlocked it for which version and when, then remove lock.json."""
    target = _text("spec version", spec_version)
    version_number(target)
    by = _text("by", by)
    with specs_lock(spec_dir.parent, wait=wait):
        old = _require_locked(spec_dir, "unlocking")
        old_version = old.get("spec_version")
        if not isinstance(old_version, str) or not old_version.strip():
            raise click.ClickException(f"{spec_dir.name} lock.json has no spec_version; cannot archive it")
        if old_version == target:
            raise click.ClickException(
                f"{spec_dir.name} is already locked at spec version {old_version}; unlock names a new version")
        pending = read_unlock(spec_dir)
        if pending and pending["target_version"] != target:
            raise click.ClickException(
                f"{spec_dir.name} already has a pending unlock to {pending['target_version']}; "
                f"lock that version first, or unlock to the same version again")
        if not (spec_dir / CHECKLIST_FILE).is_file():
            raise click.ClickException(f"{CHECKLIST_FILE} is missing in {spec_dir}; cannot archive it")
        unlock_path = spec_dir / UNLOCK_FILE
        previous_unlock = read_text(unlock_path) if pending else None
        archive = _archive_dir(spec_dir, old_version)
        record = {"target_version": target, "archived_to": f"{HISTORY_DIR}/{archive.name}",
                  "unlocked_by": by, "unlocked_at": utc_now()}
        try:
            with file_errors():
                archive.mkdir(parents=True)
            for name in (LOCK_FILE, PROGRESS_FILE, CHECKLIST_FILE):
                if (spec_dir / name).exists():
                    atomic_write(archive / name, read_text(spec_dir / name))
            _write_json(unlock_path, record)
            _remove(spec_dir / LOCK_FILE)
        except (OSError, click.ClickException) as error:
            _roll_back_unlock(spec_dir, archive, previous_unlock)
            message = error.format_message() if isinstance(error, click.ClickException) else str(error)
            raise click.ClickException(f"unlock failed, the spec is still locked: {message}") from error
    return record


def _archive_of(spec_dir: Path, pending: dict) -> Path:
    archive = spec_dir / pending["archived_to"]
    if archive.is_symlink() or not archive.is_dir():
        raise click.ClickException(f"cannot carry progress over: archive {pending['archived_to']} is missing")
    return archive


def carry_over(spec_dir: Path, pending: dict) -> dict:
    """The progress to start the new lock with: archived entries for items whose id and text are unchanged."""
    archive = _archive_of(spec_dir, pending)
    try:
        old_checklist = parse_checklist(read_text(archive / CHECKLIST_FILE))
        archived_path = archive / PROGRESS_FILE
        old_progress = _validated_progress(_read_json(archived_path) or {}, archived_path)
        new_checklist = parse_checklist(read_text(spec_dir / CHECKLIST_FILE))
    except (OSError, click.ClickException) as error:
        message = error.format_message() if isinstance(error, click.ClickException) else str(error)
        raise click.ClickException(f"cannot carry progress over from {pending['archived_to']}: {message}") from error
    carried: dict = {kind: {} for kind in PROGRESS_KINDS}
    for kind in PROGRESS_KINDS:
        before = {item.id: item.text for item in getattr(old_checklist, kind)}
        for item in getattr(new_checklist, kind):
            entry = old_progress[kind].get(item.id)
            if isinstance(entry, dict) and before.get(item.id) == item.text:
                carried[kind][item.id] = {**entry, "carried_from": pending["archived_to"]}
    return carried


def lock_spec(spec_dir: Path, *, spec_version: str, spec_sha256: str, checklist_sha256: str, by: str,
              wait: float = WAIT_SECONDS) -> dict:
    """Lock a spec: a first lock, or after an unlock the target version or a newer one with progress carried over."""
    record = lock_record(spec_version=spec_version, spec_sha256=spec_sha256, checklist_sha256=checklist_sha256, by=by)
    lock_path, progress_path, unlock_path = (spec_dir / name for name in (LOCK_FILE, PROGRESS_FILE, UNLOCK_FILE))
    with specs_lock(spec_dir.parent, wait=wait):
        if lock_path.exists():
            raise click.ClickException(f"{spec_dir.name} is already locked; re-lock goes through unlock")
        pending = read_unlock(spec_dir)
        if pending is None:
            _write_json(lock_path, record)
            return record
        if version_number(record["spec_version"]) < version_number(pending["target_version"]):
            raise click.ClickException(
                f"{spec_dir.name} was unlocked for {pending['target_version']}; lock {pending['target_version']} "
                f"or a newer version, not {record['spec_version']}")
        carried = carry_over(spec_dir, pending)
        previous_progress = read_text(progress_path) if progress_path.exists() else None
        _write_json(progress_path, carried)
        try:
            _write_json(lock_path, record)
        except (OSError, click.ClickException):
            try:
                progress_path.unlink(missing_ok=True) if previous_progress is None else \
                    atomic_write(progress_path, previous_progress)
            except (OSError, click.ClickException):
                pass
            raise
        try:
            _remove(unlock_path)
        except OSError as error:
            raise click.ClickException(
                f"{spec_dir.name} is locked at {record['spec_version']}, but {UNLOCK_FILE} could not be removed: "
                f"{error}") from error
    return record
