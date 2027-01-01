"""Generate self-describing release wheels from existing project locks."""

from email import message_from_bytes
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from urllib.parse import parse_qs, urlsplit
import urllib.request
import zipfile

import click
from packaging.markers import default_environment
from packaging.requirements import InvalidRequirement, Requirement
from packaging.specifiers import SpecifierSet
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version

REPO_URL = "https://github.com/j4ch3n/Battuta"
# A git source is reproducible only when it names a full commit.
PINNED_GIT = re.compile(r"git\+https://[^@\s]+@[0-9a-f]{40}(#subdirectory=[\w./-]+)?")

PROJECTS = {
    "battuta-redact": "toolkit/redact",
    "battuta-project": "project-context-cli",
    "battuta-bot-setup": "scripts/bot_setup",
    "battuta-artifacts": "artifact-service",
    "battuta-memory": "memory-service",
    "battuta-studio": "studio-service",
    "battuta-doc": "doc-service",
    "battuta-location": "location-service",
    "battuta-herald": "herald-service",
    "battuta-colab": "colab-service",
    "battuta-marketing": "marketing-service",
    "battuta-packaging": "scripts/packaging",
}

DRILL_ID_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_IGNORED_DRILL_PARTS = {"__pycache__", ".venv", ".pytest_cache", ".mypy_cache"}
_IGNORED_DRILL_FILES = {".DS_Store"}


def build_herald_drills(source: Path, output: Path) -> Path:
    """Pack `herald-service/drills/*` into a deterministic `herald-drills.zip` and `.sha256`."""
    drills_root = source / "herald-service/drills"
    if drills_root.is_symlink() or not drills_root.is_dir():
        raise click.ClickException(f"Missing Herald drills directory: {drills_root}")
    drill_dirs = sorted(
        (entry for entry in drills_root.iterdir() if entry.name not in _IGNORED_DRILL_FILES),
        key=lambda p: p.name,
    )
    if not drill_dirs:
        raise click.ClickException(f"No drills found under {drills_root}")
    files: list[tuple[Path, str]] = []
    for drill_dir in drill_dirs:
        if drill_dir.is_symlink() or not drill_dir.is_dir() or not DRILL_ID_PATTERN.fullmatch(drill_dir.name):
            raise click.ClickException(f"Invalid Herald drill directory: {drill_dir}")
        if not (drill_dir / "manifest.toml").is_file():
            raise click.ClickException(f"Missing manifest.toml in Herald drill: {drill_dir.name}")
        for item in sorted(drill_dir.rglob("*"), key=lambda p: p.relative_to(drills_root).as_posix()):
            rel = item.relative_to(drills_root)
            if any(part in _IGNORED_DRILL_PARTS for part in rel.parts) or item.name in _IGNORED_DRILL_FILES:
                continue
            if item.suffix in {".pyc", ".pyo"}:
                continue
            if item.is_symlink():
                raise click.ClickException(f"Herald drill resources must not be symlinks: {rel}")
            if item.is_file():
                files.append((item, rel.as_posix()))
    output.mkdir(parents=True, exist_ok=True)
    archive = output / "herald-drills.zip"
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path, arcname in files:
            info = zipfile.ZipInfo(arcname, date_time=(2025, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            zf.writestr(info, path.read_bytes())
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    (output / "herald-drills.zip.sha256").write_text(f"{digest}  herald-drills.zip\n")
    return archive


def release_requirements(export: str, *, release_url: str, tool_version: str) -> list[str]:
    result = []
    for line in export.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            requirement = Requirement(line)
            name = canonicalize_name(requirement.name)
            if name in PROJECTS:
                requirement = Requirement(f"{name} @ {release_url}/{name.replace('-', '_')}-{tool_version}-py3-none-any.whl" + (f" ; {requirement.marker}" if requirement.marker else ""))
            else:
                specs = list(requirement.specifier)
                if requirement.url and PINNED_GIT.fullmatch(requirement.url):
                    result.append(str(requirement))
                    continue
                if requirement.url or len(specs) != 1 or specs[0].operator != "==":
                    raise ValueError("unpinned runtime dependency")
                Version(specs[0].version)
            result.append(str(requirement))
        except (InvalidRequirement, InvalidVersion, ValueError) as error:
            raise click.ClickException("Release dependencies must be exact versions, commit-pinned git sources, or same-release Battuta wheels") from error
    return sorted(set(result))


def source_only_packages(project: Path) -> dict[str, dict]:
    """Locked third-party packages without a published wheel, which `uv tool install --no-build` rejects."""
    lock = tomllib.loads((project / "uv.lock").read_text())
    return {canonicalize_name(package["name"]): package for package in lock["package"]
            if "wheels" not in package and canonicalize_name(package["name"]) not in PROJECTS and {"git", "registry"} & package["source"].keys()}


def build_dependency_wheel(package: dict, work: Path, output: Path) -> Path:
    """Build a locked git commit or hash-checked sdist into a pure-Python release wheel."""
    work.mkdir(parents=True)
    source = package["source"]
    if "git" in source:
        url = urlsplit(source["git"])
        checkout = work / "checkout"
        subprocess.run(["git", "clone", "--quiet", url._replace(query="", fragment="").geturl(), str(checkout)], check=True)
        subprocess.run(["git", "-C", str(checkout), "checkout", "--quiet", url.fragment], check=True)
        target = checkout / parse_qs(url.query).get("subdirectory", [""])[0]
    else:
        sdist = package["sdist"]
        target = work / sdist["url"].rsplit("/", 1)[1]
        with urllib.request.urlopen(sdist["url"]) as response:
            target.write_bytes(response.read())
        if "sha256:" + hashlib.sha256(target.read_bytes()).hexdigest() != sdist["hash"]:
            raise click.ClickException(f"Downloaded source does not match the lockfile: {package['name']}")
    subprocess.run(["uv", "build", str(target), "--wheel", "--out-dir", str(work / "dist")], check=True)
    wheel, = (work / "dist").glob("*.whl")
    if not wheel.name.endswith("-py3-none-any.whl"):
        raise click.ClickException(f"Source-only dependency is not pure Python: {package['name']}")
    return Path(shutil.move(wheel, output / wheel.name))


def vendored_requirement(requirement: str, wheel: Path, release_url: str) -> str:
    req = Requirement(requirement)
    req.url = f"{release_url}/{wheel.name}#sha256={hashlib.sha256(wheel.read_bytes()).hexdigest()}"
    req.specifier = SpecifierSet()
    return str(req)


def _toml(data: dict, prefix: tuple[str, ...] = ()) -> str:
    text = "[" + ".".join(json.dumps(part) for part in prefix) + "]\n" if prefix else ""
    for key, value in data.items():
        if not isinstance(value, dict):
            text += json.dumps(key) + " = " + json.dumps(value) + "\n"
    for key, value in data.items():
        if isinstance(value, dict):
            text += "\n" + _toml(value, (*prefix, key))
    return text


def stage_wheel_project(source: Path, destination: Path, *, requirements: list[str], tool_version: str) -> None:
    original = tomllib.loads((source / "pyproject.toml").read_text())
    project = original["project"].copy()
    project.pop("dependencies", None)
    project["version"] = str(Version(tool_version))
    project["dynamic"] = [name for name in project.get("dynamic", []) if name not in {"version", "dependencies"}] + ["dependencies"]
    hatch = {"build": original["tool"]["hatch"]["build"], "metadata": {"allow-direct-references": True, "hooks": {"custom": {"path": "release-metadata-hook.py"}}}}
    destination.mkdir(parents=True)
    shutil.copytree(source / "src", destination / "src", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for name in ("LICENSE", "LICENSE.txt", "NOTICE", "README.md"):
        if (source / name).is_file():
            shutil.copy2(source / name, destination / name)
    hook = Path(__file__).resolve().parents[2] / "release-metadata-hook.py"
    shutil.copy2(hook, destination / hook.name)
    (destination / "release-requirements.json").write_text(json.dumps(requirements))
    (destination / "pyproject.toml").write_text(_toml({"project": project, "build-system": original["build-system"], "tool": {"hatch": hatch}}))


def check_internal_pins(requirements_by_project: dict[str, list[str]]) -> None:
    environment = {**default_environment(), "sys_platform": "linux", "platform_system": "Linux", "platform_machine": "aarch64", "os_name": "posix"}
    for requirements in requirements_by_project.values():
        pins = {canonicalize_name(req.name): str(req.specifier) for req in map(Requirement, requirements) if not req.url and (not req.marker or req.marker.evaluate(environment))}
        for req in map(Requirement, requirements):
            if canonicalize_name(req.name) in requirements_by_project:
                for internal in map(Requirement, requirements_by_project[canonicalize_name(req.name)]):
                    if not internal.url and (not internal.marker or internal.marker.evaluate(environment)) and pins.get(canonicalize_name(internal.name)) != str(internal.specifier):
                        raise click.ClickException("Internal wheel lockfiles disagree; align source locks before releasing")


def build_wheels(source: Path, output: Path, *, tag: str, tool_version: str) -> None:
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag) or not tool_version.startswith(tag[1:] + "+g"):
        raise click.ClickException("Release tag and tool version must match")
    if sys.version_info[:2] != (3, 12):
        raise click.ClickException("Build release wheels using managed Python 3.12")
    # Development containers point internal pins at their local assets instead of an unpublished release.
    release_url = os.environ.get("BATTUTA_RELEASE_URL") or f"{REPO_URL}/releases/download/{tag}"
    requirements_by_project = {}
    for name, relative in PROJECTS.items():
        project = source / relative
        subprocess.run(["uv", "lock", "--check", "--project", str(project)], check=True)
        command = ["uv", "export", "--project", str(project), "--locked", "--no-dev", "--no-emit-project", "--no-hashes", "--format", "requirements-txt"]
        for internal in PROJECTS:
            command.extend(["--no-emit-package", internal])
        exported = subprocess.check_output(command, text=True)
        metadata = tomllib.loads((project / "pyproject.toml").read_text())
        roots = [Requirement(value) for value in metadata["project"]["dependencies"]]
        exported += "\n" + "\n".join(str(value) for value in roots if canonicalize_name(value.name) in PROJECTS)
        pins = release_requirements(exported, release_url=release_url, tool_version=tool_version)
        extras = {canonicalize_name(req.name): req.extras for req in roots if req.extras}
        parsed = [Requirement(pin) for pin in pins]
        for req in parsed:
            req.extras |= extras.get(canonicalize_name(req.name), set())
        requirements_by_project[name] = [str(req) for req in parsed]
    check_internal_pins(requirements_by_project)
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="battuta-wheels-", dir="/tmp") as temporary:
        # Published beside the tools and pinned by digest, so installs stay `--no-build`.
        vendored = {}
        for name, relative in PROJECTS.items():
            locked = source_only_packages(source / relative)
            for index, requirement in enumerate(requirements_by_project[name]):
                dependency = canonicalize_name(Requirement(requirement).name)
                if dependency in locked:
                    if dependency not in vendored:
                        vendored[dependency] = build_dependency_wheel(locked[dependency], Path(temporary) / "dependencies" / dependency, output)
                    requirements_by_project[name][index] = vendored_requirement(requirement, vendored[dependency], release_url)
        for name, relative in PROJECTS.items():
            stage = Path(temporary) / name
            requirements = requirements_by_project[name]
            stage_wheel_project(source / relative, stage, requirements=requirements, tool_version=tool_version)
            if name == "battuta-bot-setup":
                shutil.copy2(source / ".env.example", stage / "src/bot_setup/env.example")
            subprocess.run(["uv", "build", str(stage), "--wheel", "--out-dir", str(output.resolve())], check=True)
            wheel = output / f"{name.replace('-', '_')}-{tool_version}-py3-none-any.whl"
            with zipfile.ZipFile(wheel) as contents:
                info = message_from_bytes(contents.read(next(path for path in contents.namelist() if path.endswith("/METADATA"))))
                actual = {str(Requirement(value)) for value in info.get_all("Requires-Dist", [])}
                if actual != set(requirements) or info["Version"] != tool_version:
                    raise click.ClickException(f"Built wheel metadata does not match release requirements: {name}")
    (output / "python-tools-version.txt").write_text(tool_version + "\n")
    assets = [output / f"{name.replace('-', '_')}-{tool_version}-py3-none-any.whl" for name in PROJECTS] + [output / "python-tools-version.txt"]
    (output / "python-tools-SHA256SUMS").write_text("".join(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n" for path in assets))
