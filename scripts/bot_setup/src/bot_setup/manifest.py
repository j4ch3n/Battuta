"""Strict, shared bot manifest parsing for checkout and Git-index consumers."""

from pathlib import Path
import tomllib
from typing import Annotated, Callable, Literal

import click
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, field_validator, model_validator

from .setup_mcp import BOT_SERVERS, HARNESS_SERVERS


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


def _unique(names: list[str], label: str) -> list[str]:
    if len(names) != len(set(names)):
        raise ValueError(f"Duplicate {label}")
    return names


def _check_servers(names: list[str], catalog: dict, label: str) -> None:
    unknown = sorted(set(names) - set(catalog))
    if unknown:
        raise ValueError(f"Unknown {label} MCP server ids: {', '.join(unknown)}")


class Harness(Section):
    """Resources shared with the delegated sub-harnesses (Claude Code and the Antigravity CLI) on the host."""

    skills: list[Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")]] = Field(default_factory=list)
    mcp: list[str] = Field(default_factory=list)

    @field_validator("skills")
    @classmethod
    def unique_skills(cls, names: list[str]) -> list[str]:
        return _unique(names, "skill names")

    @field_validator("mcp")
    @classmethod
    def known_harness_servers(cls, names: list[str]) -> list[str]:
        _check_servers(names, HARNESS_SERVERS, "harness")
        return _unique(names, "harness MCP server ids")


class Identity(Section):
    role: Literal["cos", "manager", "worker"]
    env_prefix: Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9_]*$")]
    # The Pi bot's own MCP servers, generated into its `.pi/mcp.json`.
    mcp: list[str] = Field(default_factory=list)

    @field_validator("mcp")
    @classmethod
    def known_bot_servers(cls, names: list[str]) -> list[str]:
        _check_servers(names, BOT_SERVERS, "bot")
        return _unique(names, "bot MCP server ids")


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
    steps: list[Literal["telegram", "browser", "dream", "github", "worker-profile", "android"]]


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


class BotManifest(Section):
    skills: Skills
    bot: Identity | None = None
    packages: Packages = Field(default_factory=Packages)
    files: list[FileRule] = Field(default_factory=list)
    setup: Setup | None = None
    runtime: Runtime | None = None
    defaults: Defaults | None = None
    extensions: list[Extension] = Field(default_factory=list)
    harness: Harness | None = None

    @field_validator("extensions")
    @classmethod
    def unique_extensions(cls, entries: list[Extension]) -> list[Extension]:
        if len({entry.name for entry in entries}) != len(entries):
            raise ValueError("Duplicate extension names")
        return entries


BASE_NAME = "base.toml"


def merge_manifest(base: dict, profile: dict) -> dict:
    """Profile scalars replace base values, profile lists extend base lists, and tables merge recursively."""
    merged = dict(base)
    for key, value in profile.items():
        current = merged.get(key)
        if isinstance(current, dict) and isinstance(value, dict):
            merged[key] = merge_manifest(current, value)
        elif isinstance(current, list) and isinstance(value, list):
            if any(item in current for item in value):
                raise ValueError(f"{key} repeats an entry from the base manifest")
            merged[key] = current + value
        else:
            merged[key] = value
    return merged


def parse_manifest(text: str, path: Path, read_base: Callable[[str], str] | None = None) -> BotManifest:
    """Parse a manifest; `read_base` returns the text of the `extends` base named relative to the manifest."""
    try:
        data = tomllib.loads(text)
        extends = data.pop("extends", None)
        if extends is not None:
            if not isinstance(extends, str) or Path(extends).name != BASE_NAME or read_base is None:
                raise ValueError(f"extends must name a {BASE_NAME} that can be read")
            base = tomllib.loads(read_base(extends))
            if "extends" in base:
                raise ValueError("A base manifest cannot extend another manifest")
            data = merge_manifest(base, data)
        return BotManifest.model_validate(data)
    except (ValueError, ValidationError) as error:
        raise click.ClickException(f"Invalid bot manifest: {path}") from error


def _read_regular(path: Path) -> str:
    if path.is_symlink():
        raise click.ClickException(f"Expected a regular bot manifest: {path}")
    return path.read_text()


def load_manifest(path: Path) -> BotManifest:
    try:
        return parse_manifest(_read_regular(path), path, lambda base: _read_regular(path.parent / base))
    except OSError as error:
        raise click.ClickException(f"Cannot read bot manifest: {path}") from error


def has_step(manifest: BotManifest, step: str) -> bool:
    """Whether the manifest declares a setup step, such as `browser` or `android`."""
    return manifest.setup is not None and step in manifest.setup.steps


def load_profile(path: Path, role: str) -> BotManifest:
    manifest = load_manifest(path)
    if manifest.bot is None or manifest.bot.role != role or manifest.setup is None:
        raise click.ClickException(f"Missing or conflicting bot/setup sections: {path}")
    allowed = {
        "cos": {"telegram", "browser", "dream"},
        "manager": {"github"},
        "worker": {"worker-profile", "browser", "android"},
    }[role]
    if len(set(manifest.setup.steps)) != len(manifest.setup.steps) or not set(manifest.setup.steps) <= allowed:
        raise click.ClickException(f"Invalid setup steps for {role}: {path}")
    if manifest.harness is not None and role != "worker":
        raise click.ClickException(f"Only worker bots declare [harness]: {path}")
    return manifest
