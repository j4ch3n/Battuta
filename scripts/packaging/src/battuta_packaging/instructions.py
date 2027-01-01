"""Render platform install instructions with exact release asset links and digests."""

from pathlib import Path
import hashlib

import click
from jinja2 import Environment, FileSystemLoader, StrictUndefined

from .wheel_metadata import REPO_URL

BUNDLES = {
    "oracle-ampere": ("main", ("battuta-project", "battuta-artifacts", "battuta-memory", "battuta-studio", "battuta-doc", "battuta-location", "battuta-herald", "battuta-colab", "battuta-marketing", "battuta-bot-setup", "battuta-packaging")),
    "raspberry-pi": ("influencer", ("battuta-project", "battuta-bot-setup", "battuta-packaging")),
}


def _herald_drills_digest(wheels_dir: Path) -> str:
    checksum_file = wheels_dir / "herald-drills.zip.sha256"
    if not checksum_file.is_file():
        raise click.ClickException(f"Missing Herald drills checksum: {checksum_file.name}")
    parts = checksum_file.read_text().strip().split()
    if len(parts) != 2 or parts[1] != "herald-drills.zip":
        raise click.ClickException(f"Invalid Herald drills checksum: {checksum_file.name}")
    return parts[0]


def render_instructions(source: Path, platform: str, *, tag: str, tool_version: str, archive: Path, wheels_dir: Path) -> str:
    deployment, packages = BUNDLES[platform]
    digests = {name: digest for digest, name in (line.split() for line in (wheels_dir / "python-tools-SHA256SUMS").read_text().splitlines())}
    release_url = f"{REPO_URL}/releases/download/{tag}"
    herald_drills_sha256 = _herald_drills_digest(wheels_dir) if deployment == "main" else None
    wheels = []
    for package in packages:
        filename = f"{package.replace('-', '_')}-{tool_version}-py3-none-any.whl"
        if filename not in digests:
            raise click.ClickException(f"Missing wheel digest: {filename}")
        # The artifacts wheel exposes the singular battuta-artifact command.
        command = "battuta-artifact" if package == "battuta-artifacts" else package
        wheels.append({"package": package, "command": command, "filename": filename, "url": f"{release_url}/{filename}", "sha256": digests[filename]})
    environment = Environment(loader=FileSystemLoader(source / "scripts/packaging/templates"), undefined=StrictUndefined, keep_trailing_newline=True, autoescape=False)
    return environment.get_template("release-instructions.txt.j2").render(
        tag=tag,
        tool_version=tool_version,
        platform=platform,
        deployment=deployment,
        repo_url=REPO_URL,
        release_url=release_url,
        archive_name=archive.name,
        archive_sha256=hashlib.sha256(archive.read_bytes()).hexdigest(),
        herald_drills_sha256=herald_drills_sha256,
        wheels=wheels,
    )
