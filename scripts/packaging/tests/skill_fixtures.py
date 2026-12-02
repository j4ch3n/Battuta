"""Small filesystem catalogs and bundles for packaging contract tests."""

import json
import re
import tomllib
from pathlib import Path


def write_delegate_templates(profile: Path) -> None:
    """Fixture copies of the worker templates the real manifest ships into the private .pi."""
    directory = profile / ".pi/delegate/templates/claude"
    directory.mkdir(parents=True, exist_ok=True)
    for name in ("implement", "research", "review", "plan"):
        (directory / f"{name}.md").write_text(f"---\nname: {name}\n---\nfixture")


BOTS = Path(__file__).parents[3] / "bots"


def manifest_text(role: str, names: list[str], kind: str = "coder", extends: str = "base.toml") -> str:
    """A profile manifest selecting `names`; a worker's extends the fixture base written by write_manifest."""
    profile = f"worker-{kind}" if role == "worker" else f"{role}-bot"
    head = (BOTS / profile / "bot.toml").read_text().split("[skills]")[0]
    head = re.sub(r"(?m)^extends = .*$", f'extends = "{extends}"', head)
    return head + "[skills]\ninclude = " + json.dumps(names)


def write_manifest(profile: Path, role: str, names: list[str], kind: str = "coder", *, source: bool = False) -> Path:
    """Write a profile's bot.toml. A worker's base sits beside it (release layout) or in bots/worker-base (source)."""
    profile.mkdir(parents=True, exist_ok=True)
    if role == "worker":
        base = profile.parent / "worker-base/base.toml" if source else profile / "base.toml"
        base.parent.mkdir(exist_ok=True)
        base.write_text((BOTS / "worker-base/base.toml").read_text().split("[skills]")[0] + "[skills]\ninclude = []\n")
    extends = "../worker-base/base.toml" if source else "base.toml"
    (profile / "bot.toml").write_text(manifest_text(role, names, kind, extends))
    return profile / "bot.toml"


def skill_catalog(root: Path, role: str, names=None) -> list[str]:
    (root / "skills-hub").mkdir(parents=True, exist_ok=True)
    if names is None:
        names = ["project-management", "todo", "note-taking", "research"]
        if role == "cos":
            names.append("draft-writing")
    claude = tomllib.loads(manifest_text(role, [])).get("claude", {}).get("skills", [])
    for name in [*names, *(n for n in claude if n not in names)]:
        source = root / "skills-hub" / name
        (source / "references").mkdir(parents=True, exist_ok=True)
        (source / "SKILL.md").write_text(f"---\nname: {name}\n---\n")
        (source / "references/tools.md").write_text(f"{name} tools")
    bot = root / f"bots/{role}-bot"
    bot.mkdir(parents=True, exist_ok=True)
    (bot / "bot.toml").write_text(manifest_text(role, names))
    return names
