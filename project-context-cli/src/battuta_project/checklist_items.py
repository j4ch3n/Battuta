"""The locked checklist's items (goal, todos, criteria), their progress, and the tick and judge commands' logic.

The checklist file is only ever read here. The list format is read from the checklist text: an item is a line
``T<n>. text`` under the "Ordered todos" heading or ``C<n>. text`` under the "Acceptance criteria" heading, ids
are unique, and when the "Ids:" design line declares ranges (``criteria C1..C8 and todos T1..T10``) the items
must match them exactly.
"""

from dataclasses import dataclass
from pathlib import Path
import re

import click

from .checklist_state import CHECKLIST_FILE, read_lock, read_progress, read_unlock, record_progress
from .git_repo import run_git
from .storage import read_text

VERDICTS = ("pass", "fail")
_ITEM = re.compile(r"(?P<id>(?P<prefix>[CT])(?P<number>[1-9][0-9]*))\.[ \t]+(?P<text>\S.*)")
_ITEM_LIKE = re.compile(r"[CT]\d")
_DECLARED_RANGES = re.compile(r"criteria\s+C(\d+)\.\.C(\d+)\s+and\s+todos\s+T(\d+)\.\.T(\d+)")
_COMMIT = re.compile(r"[0-9a-fA-F]{40}")
_SECTIONS = {"goal": "Goal", "criteria": "Acceptance criteria", "todos": "Ordered todos"}
_PREFIX = {"criteria": "C", "todos": "T"}
_NOUN = {"criteria": "criterion", "todos": "todo"}


@dataclass(frozen=True)
class Item:
    id: str
    text: str


@dataclass(frozen=True)
class Checklist:
    goal: str
    todos: list[Item]
    criteria: list[Item]

    def ids(self, kind: str) -> list[str]:
        return [item.id for item in getattr(self, kind)]


def _sections(text: str) -> dict[str, list[str]]:
    """The body lines of the Goal, Acceptance criteria and Ordered todos sections; each must occur exactly once."""
    found: dict[str, list[list[str]]] = {key: [] for key in _SECTIONS}
    current = None
    for line in text.splitlines():
        if line.startswith(("# ", "## ")):  # deeper headings stay in their section's body
            title = line.lstrip("#").strip()
            current = None
            if line.startswith("## "):
                for key, name in _SECTIONS.items():
                    if title == name or title.startswith(name + " "):
                        current = []
                        found[key].append(current)
            continue
        if current is not None:
            current.append(line)
    for key, name in _SECTIONS.items():
        if len(found[key]) != 1:
            raise click.ClickException(
                f"checklist must have exactly one '{name}' section, found {len(found[key])}")
    return {key: bodies[0] for key, bodies in found.items()}


def _items(kind: str, lines: list[str]) -> list[Item]:
    items: list[Item] = []
    seen: set[str] = set()
    for line in lines:
        if not _ITEM_LIKE.match(line):
            continue
        match = _ITEM.fullmatch(line.rstrip())
        if not match:
            raise click.ClickException(f"malformed {_NOUN[kind]} line (expected '{_PREFIX[kind]}<n>. text'): {line.strip()}")
        if match["prefix"] != _PREFIX[kind]:
            raise click.ClickException(f"{match['id']} is not a {_NOUN[kind]} id; expected {_PREFIX[kind]}<n>")
        if match["id"] in seen:
            raise click.ClickException(f"duplicate id {match['id']} in the checklist")
        seen.add(match["id"])
        items.append(Item(match["id"], match["text"].strip()))
    if not items:
        raise click.ClickException(f"checklist has no {kind} ({_PREFIX[kind]}<n>. lines)")
    return items


def parse_checklist(text: str) -> Checklist:
    sections = _sections(text)
    goal = " ".join(line.strip() for line in sections["goal"] if line.strip())
    if not goal:
        raise click.ClickException("checklist Goal section is empty")
    parsed = Checklist(goal=goal, todos=_items("todos", sections["todos"]),
                       criteria=_items("criteria", sections["criteria"]))
    declared = _DECLARED_RANGES.search(text)
    if declared:
        c_low, c_high, t_low, t_high = (int(value) for value in declared.groups())
        for kind, low, high in (("criteria", c_low, c_high), ("todos", t_low, t_high)):
            expected = [f"{_PREFIX[kind]}{n}" for n in range(low, high + 1)]
            if sorted(parsed.ids(kind)) != sorted(expected):
                raise click.ClickException(
                    f"{kind} ids {', '.join(parsed.ids(kind))} do not match the declared "
                    f"{expected[0]}..{expected[-1]}")
    return parsed


def load_checklist(spec_dir: Path) -> Checklist:
    path = spec_dir / CHECKLIST_FILE
    if not path.exists():
        raise click.ClickException(f"{CHECKLIST_FILE} not found in {spec_dir}")
    return parse_checklist(read_text(path))


def _state(kind: str, entry: dict | None) -> str:
    if entry is None:
        return "open"
    if kind == "todos":
        return "done"
    return entry.get("verdict") if entry.get("verdict") in VERDICTS else "open"


def _view(kind: str, item: Item, entry: dict | None) -> dict:
    view = {"id": item.id, "text": item.text, "state": _state(kind, entry)}
    if view["state"] != "open":
        view.update({key: entry[key] for key in ("commit", "evidence", "by", "at") if key in entry})
    return view


def show_report(spec_dir: Path, *, open_only: bool = False) -> dict:
    """The goal, lock, and every todo and criterion with its state; ``left`` always lists all unfinished ids.

    A todo is left until it is done; a criterion is left until it has passed (so a failed one is left for re-review).
    While unlocked the progress left from the earlier lock is not current, so every item shows as open.
    """
    checklist = load_checklist(spec_dir)
    lock = read_lock(spec_dir)
    unlock = read_unlock(spec_dir) if lock is None else None
    progress = {"todos": {}, "criteria": {}} if unlock else read_progress(spec_dir)
    views = {kind: [_view(kind, item, progress[kind].get(item.id)) for item in getattr(checklist, kind)]
             for kind in ("todos", "criteria")}
    left = {"todos": [v["id"] for v in views["todos"] if v["state"] != "done"],
            "criteria": [v["id"] for v in views["criteria"] if v["state"] != "pass"]}
    if open_only:
        views = {kind: [v for v in items if v["id"] in left[kind]] for kind, items in views.items()}
    return {"spec": spec_dir.name, "locked": lock is not None, "lock": lock, "unlock": unlock,
            "goal": checklist.goal, **views, "left": left}


def _line(view: dict) -> str:
    out = f"  {view['id']} [{view['state']}] {view['text']}"
    if "by" in view:
        out += f" ({view['by']} at {view['at']})"
    for key in ("commit", "evidence"):
        if key in view:
            out += f"\n      {key}: {view[key]}"
    return out


def render_report(report: dict) -> str:
    lock, unlock = report["lock"], report["unlock"]
    if lock:
        lock_line = f"Lock: locked, spec {lock['spec_version']} by {lock['locked_by']} at {lock['locked_at']}"
    elif unlock:
        lock_line = (f"Lock: unlocked since {unlock['target_version']} (by {unlock['unlocked_by']} at "
                     f"{unlock['unlocked_at']}); every item is open until it is locked at "
                     f"{unlock['target_version']} or newer")
    else:
        lock_line = "Lock: not locked (tick and judge are refused until it is locked)"
    lines = [f"Spec: {report['spec']}", lock_line,
             f"Goal: {report['goal']}", "", "Todos:"]
    lines += [_line(view) for view in report["todos"]] or ["  (none open)"]
    lines += ["", "Criteria:"]
    lines += [_line(view) for view in report["criteria"]] or ["  (none open)"]
    left = report["left"]
    lines += ["", "Left: " + "; ".join(f"{kind} {', '.join(ids) if ids else 'none'}" for kind, ids in left.items())]
    return "\n".join(lines)


def _require_lock(spec_dir: Path) -> None:
    if read_lock(spec_dir) is None:
        raise click.ClickException(f"{spec_dir.name} is not locked; lock the checklist before ticking or judging")


def _known_id(checklist: Checklist, kind: str, item_id: str) -> None:
    if item_id not in checklist.ids(kind):
        raise click.ClickException(
            f"unknown {_NOUN[kind]} id {item_id}; the checklist has {', '.join(checklist.ids(kind))}")


def tick(spec_dir: Path, todo: str, *, by: str) -> dict:
    checklist = load_checklist(spec_dir)
    _known_id(checklist, "todos", todo)
    _require_lock(spec_dir)
    return record_progress(spec_dir, "todos", todo, {"done": True}, by=by, require_lock=True)


def _commit_exists(code: Path, commit: str) -> None:
    if not _COMMIT.fullmatch(commit):
        raise click.ClickException(f"commit must be a full 40-hex commit id, got: {commit}")
    if run_git(code, "cat-file", "-e", f"{commit}^{{commit}}", check=False).returncode == 0:
        return
    if run_git(code, "rev-parse", "--git-dir", check=False).returncode != 0:
        raise click.ClickException(f"cannot check the commit: {code} is not a Git repository")
    raise click.ClickException(f"commit {commit} does not exist in the project's Git repository ({code})")


def judge(spec_dir: Path, code: Path, criterion: str, *, verdict: str, evidence: str, commit: str, by: str) -> dict:
    """Record a verdict; pass and fail both need evidence and a real commit of the project's repository."""
    if verdict not in VERDICTS:
        raise click.ClickException(f"verdict must be pass or fail, got: {verdict}")
    evidence = (evidence or "").strip()
    if not evidence:
        raise click.ClickException("evidence must not be blank")
    commit = (commit or "").strip()
    if not commit:
        raise click.ClickException("commit must not be blank")
    checklist = load_checklist(spec_dir)
    _known_id(checklist, "criteria", criterion)
    _require_lock(spec_dir)
    _commit_exists(code, commit)
    fields = {"verdict": verdict, "evidence": evidence, "commit": commit.lower()}
    return record_progress(spec_dir, "criteria", criterion, fields, by=by, require_lock=True)
