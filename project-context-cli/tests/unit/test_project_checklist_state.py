"""lock.json and progress.json: written under the specs lock by atomic replace, with who and when."""

import json
import re

import click
import pytest

from battuta_project import checklist_state as state
from battuta_project.cli import main
from battuta_project.specs_lock import specs_lock

SPEC_SHA = "5" * 64
CHECKLIST_SHA = "0" * 64
UTC_ISO = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")


@pytest.fixture
def spec_dir(tmp_path):
    folder = tmp_path / "specs" / "staged-delivery"
    folder.mkdir(parents=True)
    return folder


def lock_args(**overrides):
    values = {"spec_version": "v2", "spec_sha256": SPEC_SHA, "checklist_sha256": CHECKLIST_SHA, "by": "cos"}
    return {**values, **overrides}


def test_lock_record_holds_version_fingerprints_locker_and_time(spec_dir):
    state.write_lock(spec_dir, **lock_args())
    record = json.loads((spec_dir / "lock.json").read_text(encoding="utf-8"))
    assert record == {
        "spec_version": "v2", "spec_sha256": SPEC_SHA, "checklist_sha256": CHECKLIST_SHA,
        "locked_by": "cos", "locked_at": record["locked_at"],
    }
    assert UTC_ISO.match(record["locked_at"])
    assert state.read_lock(spec_dir) == record


def test_read_lock_is_none_before_the_lock(spec_dir):
    assert state.read_lock(spec_dir) is None


def test_lock_refuses_to_overwrite_an_existing_lock_record(spec_dir):
    state.write_lock(spec_dir, **lock_args())
    before = (spec_dir / "lock.json").read_text(encoding="utf-8")
    with pytest.raises(click.ClickException, match="already locked"):
        state.write_lock(spec_dir, **lock_args(by="manager", spec_version="v3"))
    assert (spec_dir / "lock.json").read_text(encoding="utf-8") == before


@pytest.mark.parametrize("field,value", [
    ("spec_sha256", "abc"), ("spec_sha256", "G" * 64), ("spec_sha256", "A" * 64),
    ("checklist_sha256", ""), ("checklist_sha256", "0" * 63),
    ("spec_version", " "), ("by", "  "),
])
def test_lock_rejects_malformed_inputs_and_writes_nothing(spec_dir, field, value):
    with pytest.raises(click.ClickException):
        state.write_lock(spec_dir, **lock_args(**{field: value}))
    assert not (spec_dir / "lock.json").exists()


def test_lock_is_refused_while_another_writer_holds_the_specs_lock(spec_dir):
    with specs_lock(spec_dir.parent):
        with pytest.raises(click.ClickException, match="specs lock"):
            state.write_lock(spec_dir, **lock_args(), wait=0.2)
    assert not (spec_dir / "lock.json").exists()


def test_lock_takes_and_releases_the_specs_lock(spec_dir):
    state.write_lock(spec_dir, **lock_args())
    assert not (spec_dir.parent.parent / "specs.lock").exists()


def test_failed_lock_write_keeps_no_partial_record(spec_dir, monkeypatch):
    monkeypatch.setattr(state, "atomic_write", lambda path, text: (_ for _ in ()).throw(click.ClickException("disk full")))
    with pytest.raises(click.ClickException, match="disk full"):
        state.write_lock(spec_dir, **lock_args())
    assert list(spec_dir.iterdir()) == []
    assert not (spec_dir.parent.parent / "specs.lock").exists()


def test_progress_is_empty_before_the_first_change(spec_dir):
    assert state.read_progress(spec_dir) == {"todos": {}, "criteria": {}}


@pytest.mark.parametrize("kind", ["todos", "criteria"])
def test_progress_entries_are_keyed_by_id_with_who_and_when(spec_dir, kind):
    state.record_progress(spec_dir, kind, "X1", {"state": "done"}, by="worker")
    entry = state.read_progress(spec_dir)[kind]["X1"]
    assert entry["state"] == "done"
    assert entry["by"] == "worker"
    assert UTC_ISO.match(entry["at"])


def test_progress_change_replaces_the_entry_and_keeps_other_entries(spec_dir):
    state.record_progress(spec_dir, "todos", "T1", {"state": "done"}, by="worker")
    state.record_progress(spec_dir, "criteria", "C1", {"verdict": "fail"}, by="manager")
    state.record_progress(spec_dir, "criteria", "C1", {"verdict": "pass"}, by="cos")
    progress = state.read_progress(spec_dir)
    assert progress["todos"]["T1"]["by"] == "worker"
    assert progress["criteria"]["C1"]["verdict"] == "pass"
    assert progress["criteria"]["C1"]["by"] == "cos"


def test_progress_changes_never_touch_the_lock_record(spec_dir):
    state.write_lock(spec_dir, **lock_args())
    before = (spec_dir / "lock.json").read_bytes()
    state.record_progress(spec_dir, "todos", "T1", {"state": "done"}, by="worker")
    assert (spec_dir / "lock.json").read_bytes() == before


def test_progress_is_refused_while_another_writer_holds_the_specs_lock(spec_dir):
    with specs_lock(spec_dir.parent):
        with pytest.raises(click.ClickException, match="specs lock"):
            state.record_progress(spec_dir, "todos", "T1", {"state": "done"}, by="worker", wait=0.2)
    assert not (spec_dir / "progress.json").exists()


def test_progress_read_inside_the_lock_sees_the_latest_write(spec_dir):
    state.record_progress(spec_dir, "todos", "T1", {"state": "done"}, by="worker")
    state.record_progress(spec_dir, "todos", "T2", {"state": "done"}, by="worker")
    assert set(state.read_progress(spec_dir)["todos"]) == {"T1", "T2"}


@pytest.mark.parametrize("kind", ["todo", "", "Todos"])
def test_progress_rejects_an_unknown_kind(spec_dir, kind):
    with pytest.raises(click.ClickException, match="kind"):
        state.record_progress(spec_dir, kind, "T1", {}, by="worker")


@pytest.mark.parametrize("text", ["not json", "[]", '{"todos": []}'])
def test_corrupt_progress_is_reported_not_overwritten(spec_dir, text):
    (spec_dir / "progress.json").write_text(text, encoding="utf-8")
    with pytest.raises(click.ClickException, match="progress.json"):
        state.record_progress(spec_dir, "todos", "T1", {"state": "done"}, by="worker")
    assert (spec_dir / "progress.json").read_text(encoding="utf-8") == text


def test_corrupt_lock_record_is_reported(spec_dir):
    (spec_dir / "lock.json").write_text("{", encoding="utf-8")
    with pytest.raises(click.ClickException, match="lock.json"):
        state.read_lock(spec_dir)


# --- the `checklist lock` command ---------------------------------------------------------------

@pytest.fixture
def no_token(runner, monkeypatch):
    monkeypatch.delenv("LINEAR_API_TOKEN")
    return runner


@pytest.fixture
def cli_spec(project, root):
    folder = root / "atlas-api" / "specs" / "staged-delivery"
    folder.mkdir(parents=True)
    return folder


def lock_command(*extra, spec="staged-delivery"):
    return ["checklist", "lock", "--project", "atlas-api", "--spec", spec,
            "--spec-version", "v2", "--spec-sha256", SPEC_SHA, "--checklist-sha256", CHECKLIST_SHA,
            "--by", "cos", *extra]


def test_lock_command_writes_the_record_without_the_token(no_token, cli_spec):
    result = no_token.invoke(main, lock_command())
    assert result.exit_code == 0, result.output
    assert "LINEAR_API_TOKEN" not in result.output
    record = json.loads((cli_spec / "lock.json").read_text(encoding="utf-8"))
    assert (record["spec_version"], record["spec_sha256"], record["checklist_sha256"], record["locked_by"]) == \
        ("v2", SPEC_SHA, CHECKLIST_SHA, "cos")
    assert "v2" in result.output


def test_lock_command_refuses_a_second_lock(no_token, cli_spec):
    assert no_token.invoke(main, lock_command()).exit_code == 0
    again = no_token.invoke(main, lock_command())
    assert again.exit_code == 1
    assert "already locked" in again.output


def test_lock_command_refuses_an_unknown_spec_folder(no_token, cli_spec):
    result = no_token.invoke(main, lock_command(spec="absent"))
    assert result.exit_code == 1
    assert "spec folder" in result.output
    assert not (cli_spec / "lock.json").exists()


@pytest.mark.parametrize("spec", ["../other", "a/b", ".hidden"])
def test_lock_command_refuses_a_spec_name_that_leaves_the_specs_folder(no_token, cli_spec, spec):
    result = no_token.invoke(main, lock_command(spec=spec))
    assert result.exit_code == 1
    assert not (cli_spec.parent.parent / "other").exists()


@pytest.mark.parametrize("option", ["--spec-version", "--spec-sha256", "--checklist-sha256", "--by"])
def test_lock_command_requires_each_input(no_token, cli_spec, option):
    args = lock_command()
    index = args.index(option)
    del args[index:index + 2]
    result = no_token.invoke(main, args)
    assert result.exit_code == 2
    assert option in result.output


def test_lock_command_refuses_malformed_fingerprints(no_token, cli_spec):
    args = lock_command()
    args[args.index("--spec-sha256") + 1] = "nothex"
    result = no_token.invoke(main, args)
    assert result.exit_code != 0
    assert not (cli_spec / "lock.json").exists()
