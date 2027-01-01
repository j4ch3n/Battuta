"""Google Ads learning files in a project's Obsidian folder: created from the packaged template, never overwritten."""

import datetime
from pathlib import Path
import re

import click

from . import obsidian as vault
from .models import AdsLearning, ProjectContext
from .presentation import render
from .storage import file_errors, regular_file

FOLDER = "Ads learnings"
TEMPLATE = "ads_learning.md.j2"
DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
NAME = re.compile(r"([0-9]{4}-[0-9]{2}-[0-9]{2})_to_([0-9]{4}-[0-9]{2}-[0-9]{2})\.md")


def _date(value: str, option: str) -> str:
    if not DATE.fullmatch(value):
        raise click.ClickException(f"--{option} must be a date as YYYY-MM-DD (got {value!r})")
    try:
        datetime.date.fromisoformat(value)
    except ValueError as error:
        raise click.ClickException(f"--{option} is not a calendar date: {value!r}") from error
    return value


def folder(project: ProjectContext) -> Path:
    """The project's learning folder; a project without a bound Obsidian folder is refused by the vault."""
    return vault.project_folder(project) / FOLDER


def create(project: ProjectContext, start: str, end: str) -> tuple[Path, bool]:
    """Create the learning file from the template. An existing file is left byte-identical; returns (path, created)."""
    start, end = _date(start, "start"), _date(end, "end")
    if start > end:
        raise click.ClickException(f"--start ({start}) must not be after --end ({end})")
    directory = folder(project)
    path = directory / f"{start}_to_{end}.md"
    text = render(TEMPLATE, AdsLearning(project=project.name, start=start, end=end)) + "\n"
    with file_errors():
        directory.mkdir(exist_ok=True)
        regular_file(path)
        try:
            with path.open("x", encoding="utf-8", newline="\n") as output:
                output.write(text)
        except FileExistsError:
            return path, False
    return path, True


def listing(project: ProjectContext) -> list[Path]:
    """Learning files for the project, newest test first; other files in the folder are ignored."""
    directory = folder(project)
    if not directory.is_dir():
        return []
    found = []
    for entry in directory.iterdir():
        match = NAME.fullmatch(entry.name)
        if match and entry.is_file():
            found.append((match[1], match[2], entry))
    return [entry for _, _, entry in sorted(found, key=lambda item: (item[0], item[1]), reverse=True)]
