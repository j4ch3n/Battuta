"""Atomic text persistence and readable filesystem failures."""

from contextlib import contextmanager
import os
from pathlib import Path
import tempfile
import stat

import click


@contextmanager
def file_errors():
    try:
        yield
    except (OSError, RuntimeError) as error:
        raise click.ClickException(str(error)) from error


def regular_file(path: Path) -> None:
    if path.is_symlink():
        raise click.ClickException(f"File must not be a symlink: {path}")
    if path.exists() and not path.is_file():
        raise click.ClickException(f"Expected a regular file: {path}")


def check_registry_root(root: Path) -> None:
    """Check the owned registry and its parent without rejecting OS/home aliases."""
    for directory in (root.parent, root):
        if directory.is_symlink():
            raise click.ClickException(f"Registry directory must not be a symlink: {directory}")
        if directory.exists() and not directory.is_dir():
            raise click.ClickException(f"Expected a registry directory: {directory}")


def _fsync_directory(directory: Path) -> None:
    """Persist a rename where the platform allows it; a refusal is not a failed write."""
    try:
        fd = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def atomic_write(path: Path, text: str) -> None:
    """Replace one owned file without exposing a partially written document."""
    with file_errors():
        regular_file(path)
        fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as output:
                output.write(text)
                output.flush()
                os.fsync(output.fileno())
            regular_file(path)
            os.replace(temporary, path)
            _fsync_directory(path.parent)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)


def read_text(path: Path) -> str:
    """Read owned UTF-8 text without following a symlink or blocking on a FIFO."""
    regular_file(path)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "r", encoding="utf-8", newline="") as source:
        if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
            raise click.ClickException(f"Expected a regular file: {path}")
        return source.read()
