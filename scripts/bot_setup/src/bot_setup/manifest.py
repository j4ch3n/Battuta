"""Strict, shared bot manifest parsing for checkout and Git-index consumers."""

from pathlib import Path
import tomllib
from typing import Annotated, Literal

import click
from pydantic import BaseModel, ConfigDict, Field, StrictInt, StringConstraints, ValidationError, field_validator, model_validator


class Section(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)


class Skills(Section):
    include: list[Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")]]

    @field_validator("include")
    @classmethod
    def unique(cls, names: list[str]) -> list[str]:
        if len(names) != len(set(names)):
            raise ValueError("Duplicate skill names")
        return names


class Claude(Section):
    skills: list[Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")]]


class Identity(Section):
    role: Literal["cos", "manager", "worker"]
    env_prefix: Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9_]*$")]


class Packages(Section):
    pi: list[str] = Field(default_factory=list)
    # Installed Pi packages whose own extension Pi must not load; a Battuta extension imports them instead.
    pi_library: list[str] = Field(default_factory=list)
    node_projects: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def library_is_installed(self):
        if not set(self.pi_library) <= set(self.pi):
            raise ValueError("pi_library entries must also be listed in pi")
        return self


class FileSource(Section):
    root: Literal["repository", "profile"]
    path: str


class FileRule(Section):
    operation: Literal["copy", "concatenate"]
    sources: list[FileSource] = Field(min_length=1)
    target: str
    destination: Literal["profile", "private"]
    policy: Literal["replace", "create-only", "merge"]
    optional: bool = False

    @model_validator(mode="after")
    def merge_copies_one_json_template(self):
        if self.policy == "merge" and (self.operation != "copy" or len(self.sources) != 1 or not self.sources[0].path.endswith(".json")):
            raise ValueError("Merge rules copy exactly one JSON template")
        return self


class Setup(Section):
    steps: list[Literal["telegram", "mcp", "browser", "dream", "github", "worker-profile"]]


class Runtime(Section):
    pi_coding_agent_dir: str


class Defaults(Section):
    model: Annotated[str, StringConstraints(pattern=r"^[^/\s]+/\S+$")]
    thinking: Literal["off", "minimal", "low", "medium", "high", "xhigh"]


class Extension(Section):
    name: Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")]
    source: str

    @field_validator("source")
    @classmethod
    def relative_source(cls, source: str) -> str:
        path = Path(source)
        if path.is_absolute() or ".." in path.parts or not path.name or path.suffix not in {".ts", ".js"}:
            raise ValueError("Extension source must be a repository-relative entry point")
        return source


class WorkerType(Section):
    capabilities: list[str]


class Worker(WorkerType):
    types: dict[Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")], WorkerType]
    # Claude SDK inactivity limit, written to the generated profile settings.json (battutaClaudeInactivity).
    claude_inactivity_timeout_ms: StrictInt = Field(default=480_000, gt=0)


class BotManifest(Section):
    skills: Skills
    bot: Identity | None = None
    packages: Packages = Field(default_factory=Packages)
    files: list[FileRule] = Field(default_factory=list)
    setup: Setup | None = None
    runtime: Runtime | None = None
    defaults: Defaults | None = None
    extensions: list[Extension] = Field(default_factory=list)
    worker: Worker | None = None
    claude: Claude | None = None

    @field_validator("extensions")
    @classmethod
    def unique_extensions(cls, entries: list[Extension]) -> list[Extension]:
        if len({entry.name for entry in entries}) != len(entries):
            raise ValueError("Duplicate extension names")
        return entries


def parse_manifest(text: str, path: Path) -> BotManifest:
    try:
        return BotManifest.model_validate(tomllib.loads(text))
    except (ValueError, ValidationError) as error:
        raise click.ClickException(f"Invalid bot manifest: {path}") from error


def load_manifest(path: Path) -> BotManifest:
    try:
        if path.is_symlink():
            raise click.ClickException(f"Expected a regular bot manifest: {path}")
        return parse_manifest(path.read_text(), path)
    except OSError as error:
        raise click.ClickException(f"Cannot read bot manifest: {path}") from error


def load_profile(path: Path, role: str) -> BotManifest:
    manifest = load_manifest(path)
    if manifest.bot is None or manifest.bot.role != role or manifest.setup is None:
        raise click.ClickException(f"Missing or conflicting bot/setup sections: {path}")
    if manifest.worker is not None and role != "worker":
        raise click.ClickException(f"A [worker] section is only allowed in worker profiles, not {role}: {path}")
    allowed = {
        "cos": {"telegram", "mcp", "browser", "dream"},
        "manager": {"mcp", "github"},
        "worker": {"worker-profile"},
    }[role]
    if len(set(manifest.setup.steps)) != len(manifest.setup.steps) or not set(manifest.setup.steps) <= allowed:
        raise click.ClickException(f"Invalid setup steps for {role}: {path}")
    return manifest
