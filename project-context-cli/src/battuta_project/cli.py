"""Installed battuta-project command."""

import click
import json
import shlex

from . import memory, obsidian as vault, worktrees
from .explain import explain_project
from .linear import LinearClient, require_linear_token
from .models import LinearConfig, LinearResult, ObsidianResult, ProjectContext, ProjectList
from .presentation import render
from .registry import ProjectRegistry


class _TokenGroup(click.Group):
    def make_context(self, info_name, args, parent=None, **extra):
        # Check before parsing: Click's eager help option bypasses callbacks.
        token = require_linear_token()
        context = super().make_context(info_name, args, parent=parent, **extra)
        context.obj = token
        return context


def _trimmed(ctx, param, value):
    if value is None:
        return None
    value = value.strip()
    if not value:
        raise click.BadParameter("must not be blank", ctx=ctx, param=param)
    return value


def _linear_pair(ctx, param, value):
    """Parse a complete Linear association for both init and link."""
    if value is None:
        return None
    parts = [part.strip() for part in value.split(",")]
    if len(parts) != 2 or not all(parts):
        raise click.BadParameter("expected <project-id>,<team-id> with two nonblank IDs", ctx=ctx, param=param)
    return LinearConfig(project_id=parts[0], team_id=parts[1])


@click.group(cls=_TokenGroup, invoke_without_command=True)
@click.pass_context
def main(ctx):
    """Manage project checkouts, context, and GitHub/Linear association."""
    if ctx.invoked_subcommand is None:
        click.echo(ctx.get_help())


@main.command()
@click.argument("project_name")
@click.option("--github", help="GitHub repository URL to clone into the workspace.")
@click.option("--linear", callback=_linear_pair, metavar="<project-id>,<team-id>", help="Existing Linear IDs to record locally.")
@click.option("--obsidian", "obsidian_folder", callback=_trimmed, metavar="<folder>",
              help="Vault folder (relative to OBSIDIAN_FOLDER) to bind; created if missing.")
def init(project_name: str, github: str | None, linear: LinearConfig | None, obsidian_folder: str | None):
    """Create a named project and optionally clone GitHub or bind an Obsidian folder."""
    project = ProjectRegistry().init(project_name, github=github, linear=linear, obsidian=obsidian_folder)
    click.echo(render("init.md.j2", project))
    if obsidian_folder is not None:
        click.echo(_obsidian_status(project))


def _obsidian_status(project: ProjectContext) -> str:
    path = vault.project_folder(project)
    missing = len(vault.unsummarised(vault.notes(path)))
    return render("obsidian.md.j2", ObsidianResult(project=project.name, path=path, unsummarised=missing))


@main.command("list")
@click.option("--json", "as_json", is_flag=True, help="Return a JSON project catalog.")
def list_projects(as_json: bool):
    """List registered projects and their managed root and checkout paths."""
    registry = ProjectRegistry()
    projects = registry.list_projects()
    if as_json:
        click.echo(json.dumps({"projects": sorted(p.name for p in projects)}, ensure_ascii=False))
        return
    if not projects:
        click.echo(registry.discovery.unavailable_message())
        return
    try:
        listing = ProjectList(projects=projects, descriptions=memory.descriptions([p.name for p in projects]))
    except memory.MemoryUnavailable as error:
        listing = ProjectList(projects=projects, descriptions_error=str(error))
    click.echo(render("list.md.j2", listing))


@main.command()
@click.argument("project_name")
def remove(project_name: str):
    """Withdraw project artifacts and move the project to Trash."""
    ProjectRegistry().remove(project_name)
    click.echo(f"Removed project: {project_name}")


@main.command()
@click.argument("project_name")
@click.pass_obj
def explain(token: str, project_name: str):
    """Show the memory overview, artifact paths, URLs, guidance, and checkout tree."""
    project = ProjectRegistry().load(project_name)
    explanation = explain_project(project)
    if project.config.linear.project_id:
        remote = LinearClient(token).get_project(project.config.linear.project_id)
        explanation = explanation.model_copy(update={"linear_project_url": remote.url})
    click.echo(render("explain.md.j2", explanation))


@main.group()
def worktree():
    """Create, list, and delete git worktrees under a project's managed folder."""


@worktree.command("create")
@click.argument("project_name")
@click.argument("name")
@click.option("--branch", help="New branch for the worktree (default: agent/<name>).")
@click.option("--base", help="Commit or branch to start from (default: the checkout's HEAD).")
def worktree_create(project_name: str, name: str, branch: str | None, base: str | None):
    """Create <name> as a new-branch worktree of the project's checkout."""
    path, branch = worktrees.create(ProjectRegistry().load(project_name), name, branch=branch, base=base)
    click.echo(f"Created worktree: {path}\nBranch: {branch}")


@worktree.command("list")
@click.argument("project_name")
@click.option("--json", "as_json", is_flag=True, help="Return the worktrees as JSON.")
def worktree_list(project_name: str, as_json: bool):
    """List the project's worktrees with branch and uncommitted-change state."""
    found = worktrees.listing(ProjectRegistry().load(project_name))
    if as_json:
        click.echo(json.dumps({"worktrees": found}, ensure_ascii=False))
        return
    for entry in found:
        click.echo("\t".join([entry["name"], entry["path"], entry["branch"], *(["dirty"] if entry["dirty"] else [])]))
    if not found:
        click.echo(f"No worktrees for project: {project_name}")


@worktree.command("delete")
@click.argument("project_name")
@click.argument("name")
@click.option("--force", is_flag=True, help="Discard uncommitted changes.")
def worktree_delete(project_name: str, name: str, force: bool):
    """Remove the worktree folder; its branch is kept."""
    path = worktrees.delete(ProjectRegistry().load(project_name), name, force=force)
    click.echo(f"Deleted worktree: {path}")


@worktree.command("merge")
@click.argument("project_name")
@click.argument("name")
@click.option("--match-head-commit", required=True, callback=_trimmed, metavar="<sha>",
              help="Require the worktree HEAD (and PR head when remote) to match this commit SHA.")
@click.option("--method", type=click.Choice(worktrees.MERGE_METHODS), default="squash", show_default=True,
              help="Merge strategy (squash, merge, or rebase).")
def worktree_merge(project_name: str, name: str, match_head_commit: str, method: str):
    """Merge a verified worktree into the project (via PR when linked to a remote, or locally) and remove it."""
    result = worktrees.merge(
        ProjectRegistry().load(project_name),
        name,
        match_head_commit=match_head_commit,
        method=method,
    )
    if result["mode"] == "pr":
        click.echo(f"Merged PR #{result['pr']} ({result['url']}) via {result['method']} at {result['head']}\nDeleted worktree: {result['worktree']}")
    else:
        click.echo(f"Merged {result['branch']} into {result['target']} locally via {result['method']} at {result['head']}\nDeleted worktree: {result['worktree']}")


@main.group()
def github():
    """Associate a GitHub repository with an explicit project."""


@github.command("link")
@click.argument("project_name")
@click.argument("repo_url")
def github_link(project_name: str, repo_url: str):
    """Record a repository URL and set git remote 'origin' in the checkout."""
    registry = ProjectRegistry()
    project = registry.link_github(registry.load(project_name), repo_url)
    click.echo(render("github.md.j2", project))


@main.group()
def linear():
    """Link a Linear project or create and link one."""


@linear.command()
@click.argument("project_name")
@click.argument("association", callback=_linear_pair, metavar="<project-id>,<team-id>")
def link(project_name: str, association: LinearConfig):
    """Record Linear IDs in an explicit project without an API request."""
    registry = ProjectRegistry()
    project = registry.link_linear(registry.load(project_name), association)
    click.echo(render("linear.md.j2", LinearResult(operation="link", project=project)))


@linear.command()
@click.argument("project_name")
@click.argument("name", callback=_trimmed)
@click.option("--team-id", required=True, callback=_trimmed, help="Team to associate with the new project.")
@click.pass_obj
def create(token: str, project_name: str, name: str, team_id: str):
    """Create a Linear project and link it to an explicit local project."""
    registry = ProjectRegistry()
    project = registry.load(project_name)
    remote = LinearClient(token).create_project(name, team_id)
    try:
        linked = registry.link_linear(project, LinearConfig(project_id=remote.id, team_id=team_id))
    except click.ClickException as error:
        recovery = shlex.join(["battuta-project", "linear", "link", "--", project.name, f"{remote.id},{team_id}"])
        raise click.ClickException(
            f"Linear project was created: {remote.id} ({remote.url}), but its local link could not be saved: {error}.\n"
            f"After fixing the local error, recover with:\n{recovery}"
        ) from error
    click.echo(render("linear.md.j2", LinearResult(operation="create", project=linked, remote=remote)))


@main.group()
def obsidian():
    """Bind a project to one Obsidian vault folder and index its notes."""


@obsidian.command("bind")
@click.argument("project_name")
@click.argument("folder", callback=_trimmed)
def obsidian_bind(project_name: str, folder: str):
    """Bind (or rebind) the project's vault folder, creating it if missing; files are never moved."""
    registry = ProjectRegistry()
    click.echo(_obsidian_status(registry.bind_obsidian(registry.load(project_name), folder)))


@obsidian.command("path")
@click.argument("project_name")
def obsidian_path(project_name: str):
    """Print the absolute path of the project's bound vault folder."""
    click.echo(vault.project_folder(ProjectRegistry().load(project_name)))


@obsidian.command("notes")
@click.argument("project_name")
@click.option("--missing", is_flag=True, help="Only Markdown notes without a frontmatter summary.")
@click.option("--json", "as_json", is_flag=True, help="Return the index as JSON.")
def obsidian_notes(project_name: str, missing: bool, as_json: bool):
    """List files in the bound folder with each note's type, updated date, and summary."""
    folder = vault.project_folder(ProjectRegistry().load(project_name))
    entries = vault.notes(folder)
    if missing:
        entries = vault.unsummarised(entries)
    if as_json:
        click.echo(json.dumps({"folder": str(folder), "notes": [entry.model_dump() for entry in entries]}, ensure_ascii=False))
        return
    for entry in entries:
        note = entry.path.lower().endswith(".md")
        summary = entry.summary or ("(no summary)" if note else "(attachment)")
        click.echo("\t".join([entry.path, entry.type or "-", entry.updated or "-", summary]))
    if not entries:
        click.echo(f"No {'unsummarised notes' if missing else 'files'} in {folder}")
