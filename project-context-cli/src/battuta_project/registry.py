"""Filesystem-owned project discovery, initialization, and associations."""

from pathlib import Path
import json
import shutil
import subprocess
import tempfile

import click
from pydantic import ValidationError
import yaml

from . import obsidian as vault
from .git_repo import ensure_git_repo, set_origin_remote
from .models import AdsConfig, GithubConfig, LinearConfig, ObsidianConfig, ProjectConfig, ProjectContext, Repository, project_name
from .discovery import ProjectDiscovery
from .storage import atomic_write, check_registry_root, file_errors, regular_file


class ProjectRegistry:
    def __init__(self):
        self.root = (Path.home() / ".battuta" / "projects").absolute()
        self.discovery = ProjectDiscovery(self.root)

    def _directory(self, name: str) -> Path:
        check_registry_root(self.root)
        try:
            project_name(name)
        except ValueError as error:
            raise click.ClickException(str(error)) from error
        directory = self.root / name
        if directory.is_symlink():
            raise click.ClickException(f"Project directory must not be a symlink: {directory}")
        return directory

    def load(self, name: str) -> ProjectContext:
        with file_errors():
            directory = self._directory(name)
            self.discovery.require_project(directory, name)
            path = directory / "project.yaml"
            regular_file(path)
            try:
                config = ProjectConfig.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
            except (ValidationError, yaml.YAMLError, UnicodeError) as error:
                raise click.ClickException(f"{path}: {error}") from error
            code = directory / "code"
            if code.is_symlink() or not code.is_dir():
                raise click.ClickException(f"Checkout must be a real directory at {code}")
            return ProjectContext(name=name, root=directory, code=code, config=config)

    def names(self) -> list[str]:
        return self.discovery.names()

    def list_projects(self) -> list[ProjectContext]:
        return [self.load(name) for name in self.names()]

    def remove(self, name: str) -> None:
        project = self.load(name)
        try:
            result = subprocess.run(
                ["battuta-artifact", "--json", "deregister-project", "--", name],
                capture_output=True, text=True,
            )
        except OSError as error:
            raise click.ClickException(f"Artifact withdrawal failed; project remains at {project.root}: {error}") from error
        try:
            response = json.loads(result.stdout)
            if result.returncode or response.get("ok") is not True:
                raise ValueError(response.get("error", {}).get("message", result.stderr or "unknown error"))
            removed = response["artifacts_removed"]
            if not isinstance(removed, list) or not all(isinstance(slug, str) for slug in removed):
                raise ValueError("invalid artifact withdrawal response")
        except (ValueError, KeyError, AttributeError) as error:
            raise click.ClickException(
                f"Artifact withdrawal failed or its result is unknown; project remains at {project.root}: "
                f"{error}; process stderr: {result.stderr.strip() or '(empty)'}"
            ) from error
        destination = None
        try:
            trash = Path.home() / ".Trash"
            trash.mkdir(mode=0o700, exist_ok=True)
            if trash.is_symlink() or not trash.is_dir():
                raise OSError(f"Trash must be a real directory: {trash}")
            destination = Path(tempfile.mkdtemp(prefix=f"{name}-", dir=trash))
            project.root.rename(destination / name)
        except OSError as error:
            if destination is not None:
                try:
                    destination.rmdir()
                except OSError:
                    pass
            raise click.ClickException(
                f"Project move failed: {error}; project remains at {project.root}; "
                f"artifacts deregistered: {', '.join(removed) or 'none'}"
            ) from error

    @staticmethod
    def _write_project(directory: Path, config: ProjectConfig) -> None:
        # Keep project files unchanged: no ads section without ads, and no landing_slug key until one is set.
        if config.ads is None:
            exclude = {"ads"}
        elif config.ads.landing_slug is None:
            exclude = {"ads": {"landing_slug"}}
        else:
            exclude = None
        atomic_write(directory / "project.yaml", yaml.safe_dump(config.model_dump(mode="json", exclude=exclude), sort_keys=False))

    def link_linear(self, project: ProjectContext, linear: LinearConfig) -> ProjectContext:
        with file_errors():
            project = self.load(project.name)
            config = project.config.model_copy(update={"linear": linear})
            self._write_project(project.root, config)
            return project.model_copy(update={"config": config})

    def link_ads(self, project: ProjectContext, ads: AdsConfig) -> ProjectContext:
        with file_errors():
            project = self.load(project.name)
            if project.config.ads is not None and project.config.ads.landing_slug is not None:
                ads = ads.model_copy(update={"landing_slug": project.config.ads.landing_slug})
            config = project.config.model_copy(update={"ads": ads})
            self._write_project(project.root, config)
            return project.model_copy(update={"config": config})

    def link_landing(self, project: ProjectContext, slug: str) -> ProjectContext:
        with file_errors():
            project = self.load(project.name)
            current = project.config.ads
            ads = AdsConfig(
                customer_id=current.customer_id if current else None,
                login_customer_id=current.login_customer_id if current else None,
                landing_slug=slug,
            )
            config = project.config.model_copy(update={"ads": ads})
            self._write_project(project.root, config)
            return project.model_copy(update={"config": config})

    def link_github(self, project: ProjectContext, url: str) -> ProjectContext:
        try:
            repository = Repository.from_url(url)
        except ValueError as error:
            raise click.ClickException(str(error)) from error
        with file_errors():
            project = self.load(project.name)
            previous = project.config
            config = project.config.model_copy(update={
                "github": GithubConfig(repository=f"{repository.owner}/{repository.name}"),
            })
            self._write_project(project.root, config)
            try:
                set_origin_remote(project.code, repository.url)
            except click.ClickException:
                self._write_project(project.root, previous)
                raise
            return project.model_copy(update={"config": config})

    def _obsidian_folder(self, name: str, folder: str) -> tuple[str, Path]:
        """Validate a vault folder that no other project's folder contains or is contained by."""
        root = vault.vault_root()
        relative = vault.relative_folder(root, folder)
        for other in self.list_projects():
            bound = other.config.obsidian.folder
            if other.name != name and bound is not None and vault.overlaps(bound, relative):
                raise click.ClickException(f"Obsidian folder {relative} overlaps {bound}, bound to project {other.name}")
        path = root / relative
        if path.exists() and not path.is_dir():
            raise click.ClickException(f"Expected an Obsidian folder, not a file: {path}")
        return relative, path

    def bind_obsidian(self, project: ProjectContext, folder: str) -> ProjectContext:
        with file_errors():
            project = self.load(project.name)
            relative, path = self._obsidian_folder(project.name, folder)
            path.mkdir(parents=True, exist_ok=True)
            config = project.config.model_copy(update={"obsidian": ObsidianConfig(folder=relative)})
            self._write_project(project.root, config)
            return project.model_copy(update={"config": config})

    def init(self, name: str, *, github: str | None = None, linear: LinearConfig | None = None,
             obsidian: str | None = None) -> ProjectContext:
        try:
            repository = Repository.from_url(github) if github is not None else None
        except ValueError as error:
            raise click.ClickException(str(error)) from error
        with file_errors():
            directory = self._directory(name)
            if directory.exists():
                raise click.ClickException(f"Project directory already exists: {directory}")
            relative, folder = self._obsidian_folder(name, obsidian) if obsidian is not None else (None, None)
            self.root.mkdir(parents=True, exist_ok=True)
            directory.mkdir()
            code = directory / "code"
            try:
                if repository is not None:
                    subprocess.run(["gh", "repo", "clone", repository.url, str(code)], check=True)
                else:
                    code.mkdir()
                    ensure_git_repo(code)
                config = ProjectConfig(
                    github=GithubConfig(repository=f"{repository.owner}/{repository.name}" if repository else None),
                    linear=linear or LinearConfig(),
                    obsidian=ObsidianConfig(folder=relative),
                )
                if folder is not None:
                    folder.mkdir(parents=True, exist_ok=True)
                self._write_project(directory, config)
                return self.load(name)
            except (OSError, subprocess.CalledProcessError, click.ClickException) as error:
                shutil.rmtree(directory)
                if isinstance(error, FileNotFoundError):
                    raise click.ClickException("GitHub CLI 'gh' was not found; install it and run gh auth login.") from error
                if isinstance(error, subprocess.CalledProcessError):
                    raise click.ClickException(f"gh repo clone failed (exit {error.returncode}); new project was removed.") from error
                raise
