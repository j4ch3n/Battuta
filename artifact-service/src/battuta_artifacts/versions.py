"""Immutable version snapshots: each version copies its files into its own directory."""

from pathlib import Path

from .files import open_source


def snapshot(directory: Path, source_root: str, copies: dict[str, str], *, link_root: Path | None) -> None:
    """Copy source files (source path -> public path) into a fresh directory. Reads go through open_source."""
    if directory.exists():
        raise FileExistsError(str(directory))
    directory.mkdir(parents=True)
    for source_path, public_path in copies.items():
        target = directory / public_path
        target.parent.mkdir(parents=True, exist_ok=True)
        with open_source(source_root, source_path, link_root=link_root) as source:
            target.write_bytes(source.read())
