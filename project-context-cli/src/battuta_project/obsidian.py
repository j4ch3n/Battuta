"""Obsidian vault folder binding and frontmatter note index."""

import os
from pathlib import Path, PurePosixPath

import click
import yaml

from .models import ObsidianNote, ProjectContext


def vault_root() -> Path:
    value = os.environ.get("OBSIDIAN_FOLDER", "").strip()
    if not value:
        raise click.ClickException("OBSIDIAN_FOLDER is not set; set it to the synced Obsidian vault's absolute path.")
    root = Path(value).expanduser()
    if not root.is_absolute() or not root.is_dir():
        raise click.ClickException(f"OBSIDIAN_FOLDER must be an existing absolute directory: {root}")
    return root


def relative_folder(root: Path, value: str) -> str:
    """Normalize a vault-relative (or in-vault absolute) folder to a POSIX relative path."""
    path = Path(value.strip()).expanduser()
    if path.is_absolute():
        try:
            path = path.resolve().relative_to(root.resolve())
        except ValueError as error:
            raise click.ClickException(f"Folder must be inside the vault {root}: {value}") from error
    parts = PurePosixPath(path.as_posix()).parts
    if not parts or any(part in {"", ".", ".."} or part.startswith(".") for part in parts):
        raise click.ClickException(f"Folder must be a nonhidden subfolder of the vault without '..': {value}")
    try:
        (root / path).resolve().relative_to(root.resolve())
    except ValueError as error:
        raise click.ClickException(f"Folder resolves outside the vault: {value}") from error
    return PurePosixPath(*parts).as_posix()


def overlaps(first: str, second: str) -> bool:
    a, b = PurePosixPath(first).parts, PurePosixPath(second).parts
    return a[: len(b)] == b or b[: len(a)] == a


def project_folder(project: ProjectContext) -> Path:
    folder = project.config.obsidian.folder
    if folder is None:
        raise click.ClickException(
            f"Project {project.name} has no Obsidian folder; bind one with: battuta-project obsidian bind -- {project.name} <folder>"
        )
    path = vault_root() / folder
    if not path.is_dir():
        raise click.ClickException(f"Bound Obsidian folder is missing: {path}; restore it or bind another folder.")
    return path


def frontmatter(text: str) -> dict:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    for index, line in enumerate(lines[1:], 1):
        if line.strip() == "---":
            try:
                data = yaml.safe_load("\n".join(lines[1:index]))
            except yaml.YAMLError:
                return {}
            return data if isinstance(data, dict) else {}
    return {}


def _text(value) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def notes(folder: Path) -> list[ObsidianNote]:
    """Every nonhidden file under the folder; Markdown notes carry their frontmatter index fields."""
    found = []
    for directory, subdirectories, files in os.walk(folder):
        subdirectories[:] = sorted(name for name in subdirectories if not name.startswith("."))
        for name in sorted(files):
            if name.startswith("."):
                continue
            path = Path(directory) / name
            relative = path.relative_to(folder).as_posix()
            if path.suffix.lower() != ".md":
                found.append(ObsidianNote(path=relative))
                continue
            try:
                data = frontmatter(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeError):
                data = {}
            updated = data.get("updated")
            found.append(ObsidianNote(
                path=relative,
                type=_text(data.get("type")),
                updated=None if updated is None else str(updated),
                summary=_text(data.get("summary")),
            ))
    return found


def unsummarised(entries: list[ObsidianNote]) -> list[ObsidianNote]:
    return [entry for entry in entries if entry.path.lower().endswith(".md") and entry.summary is None]
