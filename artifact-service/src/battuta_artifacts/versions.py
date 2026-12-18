"""Immutable version snapshots: each version copies its files into its own directory."""

import hashlib
import os
from pathlib import Path

from .files import open_source


def snapshot(directory: Path, source_root: str, copies: dict[str, str], *, link_root: Path | None,
             previous: dict[str, tuple[str, Path]] | None = None) -> dict[str, str]:
    """Copy source files (source path -> public path) into a fresh directory; return public path -> sha256.

    `previous` maps public paths of the prior version to (sha256, file). An unchanged file is hard-linked
    from there; otherwise, or if linking fails, the bytes read from the source are written. Files are read-only after.
    """
    if directory.exists():
        raise FileExistsError(str(directory))
    directory.mkdir(parents=True)
    hashes: dict[str, str] = {}
    for source_path, public_path in copies.items():
        target = directory / public_path
        target.parent.mkdir(parents=True, exist_ok=True)
        with open_source(source_root, source_path, link_root=link_root) as source:
            data = source.read()
        digest = hashlib.sha256(data).hexdigest()
        hashes[public_path] = digest
        if previous and public_path in previous and previous[public_path][0] == digest:
            try:
                os.link(previous[public_path][1], target)
                continue
            except OSError:
                pass  # different filesystem or permissions: copy the bytes already read
        target.write_bytes(data)
    for public_path in hashes:
        os.chmod(directory / public_path, 0o444)  # files only; directories stay writable for cleanup
    return hashes
