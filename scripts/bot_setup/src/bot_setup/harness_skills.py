"""Share the manifest's skills with every delegated harness (Claude Code and Antigravity) on the host."""

import os
from pathlib import Path

import click

from .files import write_file
from .manifest import BotManifest

# Release bundles stage harness-shared skills here, apart from the Pi skills.
HARNESS_SKILLS = ".harness-skills"


def claude_dir(home: Path) -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or home / ".claude")


def skill_dirs(home: Path) -> list[Path]:
    """User skills directories of Claude Code and the Antigravity CLI."""
    return [claude_dir(home) / "skills", home / ".gemini/antigravity-cli/skills"]


def prepared_harness_skills(catalog: Path, manifest: BotManifest) -> list[tuple[str, Path]]:
    """The manifest's harness skills with their source directories in the catalog; fails if one is missing."""
    skills = []
    for name in manifest.harness.skills if manifest.harness else []:
        source = catalog / name
        if not (source / "SKILL.md").is_file():
            raise click.ClickException(f"Harness skill {name} is missing from {catalog}")
        skills.append((name, source))
    return skills


def install_harness_skills(catalog: Path, manifest: BotManifest, home: Path) -> list[tuple[Path, bool]]:
    """Copy the skills into each harness's user skills directory; files already there are kept."""
    results = []
    for name, source in prepared_harness_skills(catalog, manifest):
        for file in sorted(path for path in source.rglob("*") if path.is_file()):
            for directory in skill_dirs(home):
                target = directory / name / file.relative_to(source)
                results.append((target, write_file(target, file.read_bytes(), policy="create-only")))
    return results
