"""Small source catalogs for development setup tests."""

import json
import re
from pathlib import Path

import pytest


BOTS = Path(__file__).parents[3] / "bots"


def manifest_text(role: str, names: list[str], kind: str = "coder") -> str:
    """A profile manifest selecting `names`; a worker's extends its fixture base beside it (see write_manifest)."""
    profile = f"worker-{kind}" if role == "worker" else f"{role}-bot"
    head = (BOTS / profile / "bot.toml").read_text().split("[skills]")[0]
    head = re.sub(r'(?m)^extends = .*$', 'extends = "base.toml"', head)
    # Fixture catalogs hold only the named skills (and the research fixture), so share only those with the harnesses.
    head = re.sub(r'(\[harness\]\nskills = )(\[.*?\])', lambda m: m.group(1) + json.dumps([n for n in json.loads(m.group(2)) if n in names or n == "research"]), head, flags=re.S)
    return head + "[skills]\ninclude = " + json.dumps(names)


def worker_base_text() -> str:
    """The real worker base with no skills, so fixture catalogs need only the profile's own selection."""
    return (BOTS / "worker-base/base.toml").read_text().split("[skills]")[0] + "[skills]\ninclude = []\n"


def write_manifest(profile: Path, role: str, names: list[str], kind: str = "coder") -> Path:
    """Write a profile's bot.toml, with the worker base beside it as in a release bundle."""
    profile.mkdir(parents=True, exist_ok=True)
    if role == "worker":
        (profile / "base.toml").write_text(worker_base_text())
    (profile / "bot.toml").write_text(manifest_text(role, names, kind))
    return profile / "bot.toml"


def write_delegate_templates(profile: Path) -> None:
    """Fixture copies of the worker templates the real manifest ships into the private .pi."""
    directory = profile / ".pi/delegate/templates"
    directory.mkdir(parents=True, exist_ok=True)
    for name in ("implement", "research", "review", "plan"):
        (directory / f"{name}.md").write_text(f"---\nname: {name}\n---\nfixture")


def copy_telegram_template(bot: Path) -> None:
    (bot / ".pi").mkdir(exist_ok=True)
    (bot / ".pi/telegram.json").write_bytes((Path(__file__).parents[3] / "bots/cos-bot/.pi/telegram.json").read_bytes())


def skill_catalog(root: Path, role: str, names=None) -> list[str]:
    (root / "skills-hub").mkdir(parents=True, exist_ok=True)
    names = names if names is not None else ["project-management", "todo", "note-taking", "research", *(["draft-writing"] if role == "cos" else [])]
    for name in names:
        source = root / "skills-hub" / name
        (source / "references").mkdir(parents=True, exist_ok=True)
        (source / "SKILL.md").write_text(f"---\nname: {name}\n---\n")
        (source / "references/tools.md").write_text(f"{name} tools")
    bot = root / f"bots/{role}-bot"
    bot.mkdir(parents=True, exist_ok=True)
    (bot / "bot.toml").write_text(manifest_text(role, names))
    for source in ("agent-mail/index.ts", "project-spec/index.ts", "memory-client/index.ts", "memory-client/dream-extension.ts", "memory-client/cos-stance.ts", "memory-client/sources-extension.ts", "memory-client/snippet-extension.ts", "usage-report/index.ts", "location-client/index.ts", "spark-client/index.ts", "assignment-watch/index.ts", "assignment-worker/index.ts"):
        path = root / source
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("export default () => {}")
    return names


def manifest_catalog(tmp_path: Path):
    """A two-skill catalog with one bot manifest selecting `research`; returns (hub, manifest)."""
    hub = tmp_path / "skills-hub"
    for name in ("research", "note-taking"):
        source = hub / name
        source.mkdir(parents=True)
        (source / "SKILL.md").write_text(f"---\nname: {name}\n---\n")
    manifest = tmp_path / "bots/example/bot.toml"
    manifest.parent.mkdir(parents=True)
    manifest.write_text('[skills]\ninclude = ["research"]\n')
    return hub, manifest


def unselected_worker_checkout(tmp_path: Path, selection: str):
    """A source checkout whose .env selects workers per `selection`; returns (root, env_file)."""
    root = tmp_path / "source"
    cli = root / "assignment-worker/node_modules/@earendil-works/pi-coding-agent/dist/bundle/cli.js"
    cli.parent.mkdir(parents=True)
    cli.touch()
    write_manifest(root / "bots/worker-coder", "worker", [])
    env_file = root / ".env"
    env_file.write_text("SUPABASE_URL=https://example.com\nSUPABASE_SECRET_KEY=fixture\n" + selection + "\n")
    return root, env_file


UNSELECTED = [
    pytest.param("", "worker-1", id="no-selection"),
    pytest.param("BATTUTA_WORKER_0_TYPE=coder", "worker-1", id="index-zero"),
    pytest.param("BATTUTA_WORKER_1_TYPE=", "worker-1", id="empty-type"),
    pytest.param("BATTUTA_WORKER_1_TYPE=coder", "worker-2", id="other-worker-selected"),
]
