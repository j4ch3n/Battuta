"""Remove the legacy Battuta-shipped Claude delegate templates from a private home on upgrade.

Before FIS-223 a worker's private `.pi/delegate/templates/claude/` held copies of four templates
that Battuta shipped (commits 796bd2b..51ead21~1). Setup never replaces an existing private file, so
those stale copies kept overriding the shared `.pi/delegate/templates/*.md` for the claude harness.

Only a file whose name and exact bytes match a known legacy release is removed. Anything else in
that directory (customised or unknown files, symlinks, non-regular entries) is preserved and reported.
The directory itself is removed only once it is empty.
"""

import hashlib
from dataclasses import dataclass, field
from pathlib import Path

import click

from .files import safe_path

LEGACY_CLAUDE_DIR = ".pi/delegate/templates/claude"

# SHA-256 of each legacy file exactly as committed; the git blob id is in the comment.
LEGACY_TEMPLATES: dict[str, frozenset[str]] = {
    # implement bdec1a11b9a8606dd9d0e80ee0e9f1b27d8e9055 (identical in every release)
    "implement.md": frozenset({"7fe5c09253a0bd64b5d62b8d7c985184aaa8c1f4aad2a76a97947a9b7fdd8be8"}),
    # plan ce24e116fbff3bcfa8fc6b9b045e1a7be031da1c (identical in every release)
    "plan.md": frozenset({"f3327a4930b3ec5377811dcd6b1cd744802a3250cd629bcada6c8dc916678d57"}),
    # research 54a25759425884fb0032470652de925259c551c7 (identical in every release)
    "research.md": frozenset({"d84c73bf546d4f67c90607cc2996616fb7ef73e24d7ea7ed6dd8e70e9d5682ad"}),
    "review.md": frozenset({
        # 4c60cc3b2a8af507e7db031838e0042e68efcb36  (796bd2b, FIS-171)
        "25f059b41421df211a91a9055385bfa699eaed769c82ee756bd770949b91e1e8",
        # 942dcb211ebc7c797193c081aa68e083cecd8c67  (fb7fa4b, FIS-182)
        "2a94d752463ed1d96cc1e499ead785ab9e0cf0dacf6a060d587f33c058a6abee",
        # 1a20218a7b37f376de4c4b1c633a057b3626647f  (3504ccb, ponytail-review fold)
        "2c3cd5d8af37dae0a1f9714af9b57fa2ea1b210a8fe7f38c11e560317f5e0a91",
        # 5dc84db4532981d96daddd1e26791c0d16d1ed1d  (9c876ec, a970797, 51ead21~1)
        "a8bf030cb35db528ddd0d11a4b048f9041360cbe30454aa1cf03eb73b8ef4e25",
    }),
}


@dataclass
class LegacyCleanup:
    removed: list[Path] = field(default_factory=list)
    preserved: list[str] = field(default_factory=list)
    directory_removed: bool = False


def _warn(message: str, result: LegacyCleanup) -> None:
    result.preserved.append(message)
    click.echo(f"warning: {message}", err=True)


def remove_legacy_claude_templates(private: Path) -> LegacyCleanup:
    """Delete exact legacy Battuta templates under `private`; preserve and warn about everything else.

    Idempotent: a clean or fresh home returns an empty result. Refuses a symlinked
    `.pi/delegate/templates/claude` path with the same check the setup writers use.
    """
    result = LegacyCleanup()
    directory = safe_path(private, LEGACY_CLAUDE_DIR)
    if not directory.exists():
        return result
    if not directory.is_dir():
        _warn(f"{directory} is not a directory; left in place for review", result)
        return result
    for entry in sorted(directory.iterdir()):
        if entry.is_symlink():
            _warn(f"{entry} is a symlink; preserved and not followed", result)
            continue
        if not entry.is_file():
            _warn(f"{entry} is not a regular file; preserved", result)
            continue
        digests = LEGACY_TEMPLATES.get(entry.name)
        if digests is None:
            _warn(f"{entry} is not a known Battuta template; preserved for review", result)
            continue
        if hashlib.sha256(entry.read_bytes()).hexdigest() not in digests:
            _warn(f"{entry} differs from every shipped legacy template; preserved for review", result)
            continue
        entry.unlink()
        result.removed.append(entry)
    if directory.is_dir() and not any(directory.iterdir()):
        directory.rmdir()
        result.directory_removed = True
    return result
