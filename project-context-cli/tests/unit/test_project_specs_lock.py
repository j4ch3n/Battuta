"""The specs lock (proper-lockfile's mkdir protocol) and the atomic replace under it."""

import os
import threading
import time

import click
import pytest

from battuta_project import specs_lock
from battuta_project.specs_lock import STALE_SECONDS, UPDATE_SECONDS, specs_lock as take_lock
from battuta_project.storage import atomic_write


@pytest.fixture
def specs(tmp_path):
    root = tmp_path / "specs"
    root.mkdir()
    return root


def lock_dir(specs):
    # The directory proper-lockfile takes for the specs folder: a sibling "<folder>.lock".
    return specs.parent / "specs.lock"


def age(path, seconds):
    old = time.time() - seconds
    os.utime(path, (old, old))


def test_proper_lockfile_defaults_are_the_interop_contract():
    # proper-lockfile 4.1.2: stale 10000 ms, update = stale / 2.
    assert (STALE_SECONDS, UPDATE_SECONDS) == (10.0, 5.0)


def test_acquire_creates_the_lock_directory_and_release_removes_it(specs):
    with take_lock(specs):
        assert lock_dir(specs).is_dir()
    assert not lock_dir(specs).exists()


def test_lock_path_is_the_one_the_typescript_writer_takes(tmp_path, specs):
    # project-spec/store/transactions.ts withLock calls lockfile.lock(project.specs) on the specs folder;
    # proper-lockfile 4.1.2 takes the directory `${realpath(specs)}.lock`.
    assert str(specs_lock.lock_path(specs)) == f"{os.path.realpath(specs)}.lock"
    assert specs_lock.lock_path(specs) == tmp_path / "specs.lock"


def test_acquire_leaves_the_specs_folder_untouched(specs):
    with take_lock(specs):
        assert list(specs.iterdir()) == []


def test_lock_is_released_when_the_body_fails(specs):
    with pytest.raises(RuntimeError):
        with take_lock(specs):
            raise RuntimeError("boom")
    assert not lock_dir(specs).exists()


def test_live_holder_is_refused_after_the_bounded_wait(specs):
    with take_lock(specs):
        started = time.monotonic()
        with pytest.raises(click.ClickException, match="specs lock"):
            with take_lock(specs, wait=0.3, poll=0.05):
                pytest.fail("a held lock must not be taken")
        assert 0.25 <= time.monotonic() - started < 3
        assert lock_dir(specs).is_dir()  # the live holder's lock is untouched


def test_waiter_gets_the_lock_once_the_holder_releases(specs):
    import threading
    release = threading.Event()
    held = threading.Event()

    def hold():
        with take_lock(specs):
            held.set()
            release.wait(5)

    thread = threading.Thread(target=hold)
    thread.start()
    held.wait(5)
    threading.Timer(0.2, release.set).start()
    try:
        with take_lock(specs, wait=3, poll=0.05):
            assert lock_dir(specs).is_dir()
    finally:
        release.set()
        thread.join()


def test_stale_lock_from_a_crashed_process_is_reclaimed(specs):
    lock_dir(specs).mkdir()
    age(lock_dir(specs), STALE_SECONDS + 1)
    with take_lock(specs, wait=0.3, poll=0.05):
        assert lock_dir(specs).is_dir()
        assert time.time() - lock_dir(specs).stat().st_mtime < STALE_SECONDS
    assert not lock_dir(specs).exists()


def test_waiter_paused_after_seeing_a_stale_lock_cannot_remove_the_lock_taken_meanwhile(specs, monkeypatch):
    # Waiter A sees the stale lock and is held back before it removes it; waiter B takes the lock over and
    # holds it. When A resumes it must not remove B's fresh lock or enter the critical section.
    lock_dir(specs).mkdir()
    age(lock_dir(specs), STALE_SECONDS + 1)
    real_is_stale = specs_lock._is_stale
    seen_stale, resume, paused = threading.Event(), threading.Event(), []

    def is_stale(path, stale):
        result = real_is_stale(path, stale)
        if threading.current_thread().name == "waiter-a" and not paused:
            paused.append(result)
            seen_stale.set()
            resume.wait(5)
        return result

    monkeypatch.setattr(specs_lock, "_is_stale", is_stale)
    outcome = []

    def waiter_a():
        try:
            with take_lock(specs, wait=1, poll=0.05):
                outcome.append("entered")
        except click.ClickException as error:
            outcome.append(error.message)

    thread = threading.Thread(target=waiter_a, name="waiter-a")
    thread.start()
    try:
        assert seen_stale.wait(5)
        with take_lock(specs, wait=1, poll=0.05):  # waiter B takes the stale lock over
            resume.set()
            thread.join(5)
            assert paused == [True]
            assert outcome and outcome[0].startswith("could not take the specs lock"), outcome
            assert lock_dir(specs).is_dir()  # B's lock survived A's resume
    finally:
        resume.set()
        thread.join(5)


def test_guard_is_the_sibling_both_languages_use_and_a_takeover_leaves_none_behind(specs):
    assert specs_lock.guard_path(specs) == specs.parent / "specs.lock.guard"
    lock_dir(specs).mkdir()
    age(lock_dir(specs), STALE_SECONDS + 1)
    with take_lock(specs, wait=0.3, poll=0.05):
        assert not specs_lock.guard_path(specs).exists()
    assert not specs_lock.guard_path(specs).exists()


def test_leftover_guard_refuses_naming_it_and_removes_nothing(specs):
    guard = specs_lock.guard_path(specs)
    lock_dir(specs).mkdir()
    age(lock_dir(specs), STALE_SECONDS + 1)
    guard.mkdir()  # a crashed takeover left it behind
    with pytest.raises(click.ClickException) as refused:
        with take_lock(specs, wait=0.3, poll=0.05):
            pytest.fail("a stale lock must not be taken while the guard exists")
    assert str(guard) in refused.value.message
    assert guard.is_dir() and lock_dir(specs).is_dir()  # neither was removed


def test_guard_without_a_lock_does_not_block_a_normal_acquire(specs):
    specs_lock.guard_path(specs).mkdir()
    with take_lock(specs, wait=0.3, poll=0.05):
        assert lock_dir(specs).is_dir()
    assert specs_lock.guard_path(specs).is_dir()


def test_lock_just_inside_the_stale_threshold_is_still_held(specs):
    lock_dir(specs).mkdir()
    age(lock_dir(specs), STALE_SECONDS - 3)
    with pytest.raises(click.ClickException):
        with take_lock(specs, wait=0.2, poll=0.05):
            pytest.fail("a fresh lock must not be taken")


def test_holder_refreshes_the_lock_mtime_while_it_holds_the_lock(specs):
    with take_lock(specs, update=0.05):
        age(lock_dir(specs), STALE_SECONDS - 1)
        deadline = time.monotonic() + 3
        while time.time() - lock_dir(specs).stat().st_mtime > 2 and time.monotonic() < deadline:
            time.sleep(0.02)
        assert time.time() - lock_dir(specs).stat().st_mtime <= 2


def test_lost_lock_is_reported_when_the_holder_finishes(specs):
    with pytest.raises(click.ClickException, match="lost"):
        with take_lock(specs, update=0.05):
            lock_dir(specs).rmdir()
            time.sleep(0.4)


def test_missing_specs_folder_is_a_clear_error(tmp_path):
    with pytest.raises(click.ClickException, match="specs folder"):
        with take_lock(tmp_path / "absent"):
            pytest.fail("no lock without a specs folder")


def test_lock_follows_a_symlinked_specs_folder_like_proper_lockfile_realpath(tmp_path, specs):
    link = tmp_path / "link"
    link.symlink_to(specs)
    with take_lock(link):
        assert lock_dir(specs).is_dir()


def test_atomic_replace_keeps_the_old_file_when_the_write_fails(tmp_path, monkeypatch):
    target = tmp_path / "lock.json"
    target.write_text("old", encoding="utf-8")

    def fail(fd):
        raise OSError("disk full")

    monkeypatch.setattr(os, "fsync", fail)
    with pytest.raises(click.ClickException, match="disk full"):
        atomic_write(target, "new")
    assert target.read_text(encoding="utf-8") == "old"
    assert [p.name for p in tmp_path.iterdir()] == ["lock.json"]


def test_atomic_replace_fsyncs_the_file_and_then_its_directory(tmp_path, monkeypatch):
    synced = []
    real = os.fsync
    monkeypatch.setattr(os, "fsync", lambda fd: (synced.append(os.fstat(fd).st_mode), real(fd)))
    atomic_write(tmp_path / "progress.json", "{}")
    import stat
    assert [stat.S_ISREG(m) for m in synced] == [True, False]
    assert (tmp_path / "progress.json").read_text(encoding="utf-8") == "{}"


def test_directory_fsync_failure_does_not_fail_the_write(tmp_path, monkeypatch):
    real = os.fsync

    def fsync(fd):
        import stat
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            raise OSError("unsupported")
        real(fd)

    monkeypatch.setattr(os, "fsync", fsync)
    atomic_write(tmp_path / "x.json", "ok")
    assert (tmp_path / "x.json").read_text(encoding="utf-8") == "ok"


def test_module_exposes_no_other_lock_path(specs):
    assert specs_lock.lock_path(specs) == lock_dir(specs).resolve()
    assert not hasattr(specs_lock, "LOCK_TARGET")
