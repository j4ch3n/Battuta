"""`checklist check` and `reopen`: the read-only completion check and the recorded reopening of criteria.

``check`` never writes. It compares the spec version named in the lock only, so a later draft spec file does not
make it fail. Reasons are listed in a fixed order: lock, spec file, checklist file, ids, criteria, todos, stale ids.
"""

import hashlib
from pathlib import Path
import re

import click

from .checklist_items import _commit_exists, _known_id, load_checklist, Checklist
from .checklist_state import (CHECKLIST_FILE, PROGRESS_FILE, REOPENED, read_lock, read_progress, read_unlock,
                              reopen_criteria)
from .storage import read_text

_SHA256 = re.compile(r"[0-9a-f]{64}")
_VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_LOCK_FIELDS = ("spec_version", "spec_sha256", "checklist_sha256")


def _sha256(path: Path) -> str:
    return hashlib.sha256(read_text(path).encode("utf-8")).hexdigest()


def _failure(action) -> str | None:
    try:
        action()
    except click.ClickException as error:
        return error.format_message()
    return None


def _lock_reasons(spec_dir: Path, lock: dict | None) -> tuple[list[str], dict]:
    if lock is None:
        return ["not locked: lock.json does not exist"], {}
    reasons = []
    for field in _LOCK_FIELDS:
        value = lock.get(field)
        valid = _VERSION.fullmatch(value) if field == "spec_version" and isinstance(value, str) else \
            isinstance(value, str) and (field == "spec_version" or _SHA256.fullmatch(value))
        if not valid:
            reasons.append(f"lock.json has no valid {field}")
    if reasons:
        return reasons, {}
    spec_file = spec_dir / f"spec-{lock['spec_version']}.md"
    if not spec_file.is_file():
        reasons.append(f"spec file {spec_file.name} is missing (the lock names spec version {lock['spec_version']})")
    elif _sha256(spec_file) != lock["spec_sha256"]:
        reasons.append(f"spec file {spec_file.name} changed since the lock (SHA-256 differs)")
    checklist_file = spec_dir / CHECKLIST_FILE
    if not checklist_file.is_file():
        reasons.append(f"{CHECKLIST_FILE} is missing")
    elif _sha256(checklist_file) != lock["checklist_sha256"]:
        reasons.append(f"{CHECKLIST_FILE} changed since the lock (SHA-256 differs)")
    return reasons, {field: lock[field] for field in _LOCK_FIELDS}


def _criterion_reason(code: Path, criterion: str, entry) -> str | None:
    if not isinstance(entry, dict) or not entry.get("verdict"):
        return f"{criterion}: no verdict recorded"
    verdict = entry["verdict"]
    if verdict == REOPENED:
        return f"{criterion}: reopened, not judged again"
    if verdict != "pass":
        return f"{criterion}: verdict is {verdict}, not pass"
    evidence, commit = entry.get("evidence"), entry.get("commit")
    if not isinstance(evidence, str) or not evidence.strip():
        return f"{criterion}: pass has no evidence"
    if not isinstance(commit, str) or not commit.strip():
        return f"{criterion}: pass has no reviewed commit"
    problem = _failure(lambda: _commit_exists(code, commit.strip()))
    return f"{criterion}: pass names an unusable commit: {problem}" if problem else None


def _progress_reasons(checklist: Checklist, progress: dict, code: Path) -> list[str]:
    reasons = [reason for criterion in checklist.ids("criteria")
               if (reason := _criterion_reason(code, criterion, progress["criteria"].get(criterion)))]
    for todo in checklist.ids("todos"):
        entry = progress["todos"].get(todo)
        if not isinstance(entry, dict) or entry.get("done") is not True:
            reasons.append(f"{todo}: todo is not done")
    stale = [f"{kind} {', '.join(sorted(set(progress[kind]) - set(checklist.ids(kind))))}"
             for kind in ("criteria", "todos") if set(progress[kind]) - set(checklist.ids(kind))]
    if stale:
        reasons.append(f"{PROGRESS_FILE} holds ids that are not in the checklist: {'; '.join(stale)}")
    return reasons


UNLOCKED_REASON = "unlocked: lock to the new version to continue"


def check_report(spec_dir: Path, code: Path) -> dict:
    """Why the checklist is not complete, or nothing; never writes.

    While unlocked the progress left from the earlier lock is not current, so every item counts as open.
    """
    reasons: list[str] = []
    fingerprints: dict = {}
    unlocked = False
    try:
        lock = read_lock(spec_dir)
        unlocked = lock is None and read_unlock(spec_dir) is not None
        lock_reasons, fingerprints = _lock_reasons(spec_dir, lock)
        reasons += [UNLOCKED_REASON] if unlocked else lock_reasons
    except click.ClickException as error:
        reasons.append(error.format_message())
    try:
        checklist = load_checklist(spec_dir)
        progress = {"todos": {}, "criteria": {}} if unlocked else read_progress(spec_dir)
    except click.ClickException as error:
        if not any(CHECKLIST_FILE in reason and "is missing" in reason for reason in reasons):
            reasons.append(error.format_message())
    else:
        reasons += _progress_reasons(checklist, progress, code)
    return {"ok": not reasons, "reasons": reasons, "spec_version": fingerprints.get("spec_version"),
            "spec_sha256": fingerprints.get("spec_sha256"), "checklist_sha256": fingerprints.get("checklist_sha256")}


def render_check(report: dict) -> str:
    if report["ok"]:
        return (f"Check passed: spec {report['spec_version']} and the checklist match the lock, "
                "every criterion has passed and every todo is done.")
    return "Check failed:\n" + "\n".join(f"  - {reason}" for reason in report["reasons"])


def reopen(spec_dir: Path, criteria: list[str], *, by: str, reason: str | None = None) -> dict:
    checklist = load_checklist(spec_dir)
    unique = list(dict.fromkeys(criteria))
    for criterion in unique:
        _known_id(checklist, "criteria", criterion)
    if read_lock(spec_dir) is None:
        raise click.ClickException(f"{spec_dir.name} is not locked; lock the checklist before reopening criteria")
    return reopen_criteria(spec_dir, unique, by=by, reason=reason)

