"""Validated persistent contracts and internal command data."""

from pathlib import Path
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator


Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


def project_name(value: str) -> str:
    if not value.strip() or value.startswith(".") or any(char in value for char in ("/", "\\", "\x00")):
        raise ValueError("project name must be a nonblank, nonhidden direct folder name (no '/', '\\', or NUL)")
    return value


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, validate_default=True)


class LinearProject(Model):
    id: Text
    name: Text
    url: Text


class LinearConfig(Model):
    project_id: Text | None = None
    team_id: Text | None = None


class GithubConfig(Model):
    repository: Text | None = None


class ObsidianConfig(Model):
    folder: Text | None = None  # POSIX path relative to OBSIDIAN_FOLDER


class AdsConfig(Model):
    customer_id: Text | None = None
    login_customer_id: Text | None = None
    landing_slug: Text | None = None  # artifact slug of the project's landing page

    @model_validator(mode="after")
    def account_or_landing(self):
        if self.customer_id is None and self.landing_slug is None:
            raise ValueError("ads section needs a customer_id, a landing_slug, or both")
        return self

    @field_validator("customer_id", "login_customer_id", mode="before")
    @classmethod
    def ads_customer_id(cls, value):
        if not isinstance(value, str):
            return value  # None (unset login ID) or a non-string left to strict validation
        stripped = value.strip()
        if re.fullmatch(r"[0-9]{3}-[0-9]{3}-[0-9]{4}", stripped):
            return stripped.replace("-", "")
        if re.fullmatch(r"[0-9]{10}", stripped):
            return stripped
        raise ValueError(
            f"Google Ads customer ID must be 10 digits, optionally written as 123-456-7890 (got {value!r})"
        )


class ProjectConfig(Model):
    version: Literal[1] = 1
    linear: LinearConfig = Field(default_factory=LinearConfig)
    github: GithubConfig = Field(default_factory=GithubConfig)
    obsidian: ObsidianConfig = Field(default_factory=ObsidianConfig)
    ads: AdsConfig | None = None

    @field_validator("version", mode="before")
    @classmethod
    def integer_version(cls, value):
        if type(value) is not int:
            raise ValueError("version must be the integer 1")
        return value


class Repository(Model):
    url: str
    owner: str
    name: str

    @field_validator("name")
    @classmethod
    def repository_name(cls, value: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", value):
            raise ValueError("repository name must start with a letter or number and contain only letters, numbers, '.', '_' or '-'")
        return value

    @classmethod
    def from_url(cls, url: str) -> "Repository":
        match = re.fullmatch(
            r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)"
            r"(?P<owner>[A-Za-z0-9][A-Za-z0-9-]*)/(?P<repo>[A-Za-z0-9][A-Za-z0-9_.-]*)/?",
            url,
        )
        if not match:
            raise ValueError("Expected a GitHub HTTPS or SSH repository URL (not a branch or file URL)")
        name = match["repo"].removesuffix(".git")
        return cls(url=url, owner=match["owner"], name=name)


class ProjectContext(Model):
    name: str
    root: Path
    code: Path
    config: ProjectConfig


class ProjectList(Model):
    projects: list[ProjectContext]
    descriptions: dict[str, str | None] = {}
    descriptions_error: str | None = None


class LinearResult(Model):
    operation: Literal["link", "create"]
    project: ProjectContext
    remote: LinearProject | None = None


class AdsResult(Model):
    project: str
    ads: AdsConfig | None = None


class AdsLearning(Model):
    """Values rendered into a learning file's template."""
    project: str
    start: str
    end: str


class ObsidianNote(Model):
    path: str
    type: str | None = None
    updated: str | None = None
    summary: str | None = None


class ObsidianResult(Model):
    project: str
    path: Path
    unsummarised: int


class CheckoutEntry(Model):
    path: str
    is_directory: bool


class ArtifactSummary(Model):
    slug: str
    name: str
    kind: str
    status: str
    url: str | None = None
    public_url: str | None = None


class Explanation(Model):
    project: str
    root: Path
    managed_root: Path
    overview: str
    repository_url: str | None = None
    linear_project_url: str | None = None
    ads_customer_id: str | None = None
    ads_login_customer_id: str | None = None
    readme: str | None
    agents: str | None
    sub_readmes: list[str]
    sub_agents: list[str]
    artifacts: list[ArtifactSummary] | None = None  # None means the artifact registry was unavailable.
    tree: list[str]
