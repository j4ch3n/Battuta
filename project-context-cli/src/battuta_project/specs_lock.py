"""The specs lock: a mutex on a project's specs folder shared with the TypeScript writer.

It follows proper-lockfile's protocol (v4.1.2) so both languages exclude each other on one lock:
the lock is the directory ``<realpath(specs)>.lock`` (a sibling ``specs.lock`` of the ``specs`` folder),
the one project-spec/store/transactions.ts takes by locking the specs folder itself. It is taken with an
atomic ``mkdir`` and released with ``rmdir``. A lock whose directory mtime is older than
``STALE_SECONDS`` is stale and may be removed by the next acquirer. The holder refreshes the mtime every
``UPDATE_SECONDS`` while it holds the lock.

Taking over a stale lock is guarded so two waiters that saw the same stale lock cannot both remove it: only
the holder of the guard directory ``<realpath(specs)>.lock.guard`` (taken with an atomic ``mkdir``, shared
with the TypeScript writer) may remove a stale lock, and only after checking again, under the guard, that it
is still stale. A guard left behind by a crashed process is never taken over: waiters refuse with an error
naming it, and it needs manual removal.
"""

from contextlib import contextmanager
import os
from pathlib import Path
import threading
import time

import click

STALE_SECONDS = 10.0  # proper-lockfile default stale: 10000 ms
UPDATE_SECONDS = 5.0  # proper-lockfile default update: stale / 2
WAIT_SECONDS = 15.0  # longer than STALE_SECONDS, so one call outlasts a crashed holder's lock
POLL_SECONDS = 0.1


def lock_path(specs_root: Path) -> Path:
    """The lock directory: proper-lockfile's ``<realpath(target)>.lock`` with the specs folder as target."""
    return Path(f"{os.path.realpath(specs_root)}.lock")


def guard_path(specs_root: Path) -> Path:
    """The takeover guard directory beside the lock, the same one the TypeScript writer uses."""
    return Path(f"{lock_path(specs_root)}.guard")


def _is_stale(path: Path, stale: float) -> bool:
    try:
        return path.stat().st_mtime < time.time() - stale
    except FileNotFoundError:
        return False


def _mkdir(path: Path) -> bool:
    try:
        path.mkdir()
        return True
    except FileExistsError:
        return False


def _try_acquire(path: Path, guard: Path, stale: float) -> Path | None:
    """Take the lock. Returns None when taken, else the directory that blocks it (the lock or the guard)."""
    if _mkdir(path):
        return None
    if not _is_stale(path, stale):
        return path
    if not _mkdir(guard):
        return guard  # another waiter is taking a stale lock over, or a crash left the guard behind
    try:
        if _is_stale(path, stale):  # checked again under the guard: it may have been replaced meanwhile
            try:
                path.rmdir()
            except FileNotFoundError:
                pass
            except OSError:
                return path
    finally:
        try:
            guard.rmdir()
        except FileNotFoundError:
            pass
    return None if _mkdir(path) else path


@contextmanager
def specs_lock(specs_root: Path, *, wait: float = WAIT_SECONDS, poll: float = POLL_SECONDS,
               stale: float = STALE_SECONDS, update: float = UPDATE_SECONDS):
    """Hold the specs lock for the body; fail with a clear error if it cannot be taken within ``wait`` seconds."""
    if not specs_root.is_dir():
        raise click.ClickException(f"specs folder does not exist: {specs_root}")
    try:
        path = lock_path(specs_root)
        guard = guard_path(specs_root)
        deadline = time.monotonic() + wait
        while (blocker := _try_acquire(path, guard, stale)) is not None:
            if time.monotonic() >= deadline:
                if blocker == guard:
                    raise click.ClickException(
                        f"could not take the specs lock within {wait:g}s: the takeover guard {guard} is held; "
                        "if no command is running, a crashed command left it behind and it needs manual removal")
                raise click.ClickException(
                    f"could not take the specs lock within {wait:g}s (another command holds it): {path}")
            time.sleep(poll)
    except OSError as error:
        raise click.ClickException(f"specs lock failed: {error}") from error

    done = threading.Event()
    lost = threading.Event()

    def refresh():
        while not done.wait(update):
            try:
                os.utime(path)
            except FileNotFoundError:
                lost.set()
                return
            except OSError:
                pass  # retry on the next tick, as proper-lockfile does until the stale threshold

    refresher = threading.Thread(target=refresh, daemon=True)
    refresher.start()
    try:
        yield
    finally:
        done.set()
        refresher.join()
        try:
            path.rmdir()
        except OSError:
            lost.set()
    if lost.is_set():
        raise click.ClickException(f"specs lock was lost before the command finished: {path}")
