"""Validate skill selection metadata against the canonical catalog."""

from pathlib import Path
import posixpath
import re
import stat
import subprocess
from os.path import relpath

import click
from .manifest import load_manifest, parse_manifest


def load_selection(manifest: Path, catalog: Path) -> list[str]:
    try:
        hub = catalog.resolve(strict=True)
        names = load_manifest(manifest).skills.include
        for name in names:
            entry = hub / name / "SKILL.md"
            if not entry.resolve(strict=True).is_relative_to(hub) or not stat.S_ISREG(entry.lstat().st_mode):
                raise click.ClickException(f"Missing skill or invalid entry point: {entry}")
        return names
    except OSError as error:
        raise click.ClickException(f"Missing skill manifest or entry point: {error.filename}") from error


def check_manifests(root: Path, *, staged: bool = False) -> None:
    if not staged:
        manifests = sorted((root / "bots").glob("*/bot.toml"))
        if not manifests:
            raise click.ClickException("Missing skill manifests")
        for manifest in manifests:
            load_selection(manifest, root / "skills-hub")
        return
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=root, text=True)
    entries = {}
    for row in filter(None, git("ls-files", "--stage", "-z").split("\0")):
        header, path = row.split("\t", 1)
        mode, oid, stage = header.split()
        if stage != "0":
            raise click.ClickException(f"Unresolved conflict in skill index: {path}")
        entries[path] = (mode, oid)
    manifests = [path for path in entries if re.fullmatch(r"bots/[^/]+/bot\.toml", path)]
    if not manifests:
        raise click.ClickException("Missing skill manifests in Git index")
    def blob(path: str) -> str:
        mode, oid = entries.get(path, ("", ""))
        if mode not in {"100644", "100755"}:
            raise click.ClickException(f"Invalid skill manifest file: {path}")
        return git("cat-file", "blob", oid)

    for manifest in manifests:
        folder = posixpath.dirname(manifest)
        base = lambda relative, folder=folder: blob(posixpath.normpath(posixpath.join(folder, relative)))
        for name in parse_manifest(blob(manifest), Path(manifest), base).skills.include:
            entry = entries.get(f"skills-hub/{name}/SKILL.md")
            if not entry or entry[0] not in {"100644", "100755"}:
                raise click.ClickException(f"Missing skill entry point in Git index: {name}")


def link_selected_skills(bot_dir: Path, catalog: Path, names: list[str]) -> None:
    """Reconcile only same-name relative catalog links in a local workspace."""
    skills = bot_dir / ".pi/skills"
    if skills.is_symlink() or (skills.exists() and not skills.is_dir()):
        raise click.ClickException(f"Expected a local skills directory: {skills}")
    targets = {name: Path(relpath(catalog / name, skills)) for name in names}
    for name, target in targets.items():
        entry = skills / name
        if entry.is_symlink():
            if entry.readlink() != target:
                raise click.ClickException(f"Refusing to replace custom skill link: {entry}")
        elif entry.exists():
            raise click.ClickException(f"Refusing to replace custom skill content: {entry}")
    skills.mkdir(parents=True, exist_ok=True)
    for entry in skills.iterdir():
        if entry.name not in targets and entry.is_symlink() and entry.readlink() == Path(relpath(catalog / entry.name, skills)):
            entry.unlink()
    for name, target in targets.items():
        if not (skills / name).is_symlink():
            (skills / name).symlink_to(target, target_is_directory=True)


def prepare_worker_skill(source: Path, bot_dir: Path) -> None:
    """Create missing skill files without overwriting existing files."""
    names = ["SKILL.md", *[
        str(path.relative_to(source)) for path in sorted(source.rglob("*"))
        if path.is_file() and path != source / "SKILL.md"
    ]]
    _prepare_files(
        {name: (source / name).read_bytes() for name in names}, bot_dir / ".pi/skills" / source.name,
    )


def _prepare_files(contents: dict[str, bytes], destination: Path) -> None:
    for parent in (destination, *destination.parents):
        if parent.is_symlink() or (parent.exists() and not parent.is_dir()):
            raise click.ClickException(f"Refusing custom skill directory: {parent}")
    pending = {}
    for name, content in contents.items():
        target = destination / name
        for parent in target.parents:
            if parent == destination:
                break
            if parent.is_symlink() or (parent.exists() and not parent.is_dir()):
                raise click.ClickException(f"Refusing custom skill directory: {parent}")
        if target.is_symlink() or (target.exists() and not target.is_file()):
            raise click.ClickException(f"Refusing custom skill path: {target}")
        if not target.exists():
            pending[name] = content
    destination.mkdir(parents=True, exist_ok=True)
    for name, content in pending.items():
        (destination / name).parent.mkdir(parents=True, exist_ok=True)
        try:
            with (destination / name).open("xb") as file:
                file.write(content)
        except FileExistsError:
            pass
