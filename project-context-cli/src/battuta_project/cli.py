"""Installed battuta-project command."""

import click
import json
from pathlib import Path
import shlex

from pydantic import ValidationError

from . import learnings, memory, obsidian as vault, worktrees
from . import checklist_items, checklist_review, checklist_unlock
from .checklist_state import spec_folder
from .explain import explain_project
from .linear import LinearClient, require_linear_token
from .models import AdsConfig, AdsResult, LinearConfig, LinearResult, ObsidianResult, ProjectContext, ProjectList
from .presentation import render
from .registry import ProjectRegistry


TOKEN_EXEMPT_GROUPS = ("checklist",)


class _TokenGroup(click.Group):
    def make_context(self, info_name, args, parent=None, **extra):
        # Check before parsing: Click's eager help option bypasses callbacks.
        # The checklist group (including its help) never talks to Linear, so it runs without the token.
        token = None if args[:1] and args[0] in TOKEN_EXEMPT_GROUPS else require_linear_token()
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
def ads():
    """Link a Google Ads customer account to a project; no Google API requests are made."""


@ads.command("link")
@click.argument("project_name")
@click.argument("customer_id", callback=_trimmed)
@click.option("--login-customer-id", callback=_trimmed, metavar="<id>", help="Manager (login) customer ID, if any.")
def ads_link(project_name: str, customer_id: str, login_customer_id: str | None):
    """Record the Google Ads customer ID (and optional login customer ID) in an explicit project."""
    registry = ProjectRegistry()
    try:
        ads = AdsConfig(customer_id=customer_id, login_customer_id=login_customer_id)
    except ValidationError as error:
        raise click.ClickException("; ".join(item["msg"].removeprefix("Value error, ") for item in error.errors())) from error
    project = registry.link_ads(registry.load(project_name), ads)
    click.echo(render("ads.md.j2", AdsResult(project=project.name, ads=project.config.ads)))


@ads.command("landing")
@click.argument("project_name")
@click.argument("slug", callback=_trimmed)
def ads_landing(project_name: str, slug: str):
    """Record the project's landing page artifact slug; no Google Ads account is needed."""
    registry = ProjectRegistry()
    project = registry.link_landing(registry.load(project_name), slug)
    click.echo(render("ads.md.j2", AdsResult(project=project.name, ads=project.config.ads)))


@ads.command("show")
@click.argument("project_name")
@click.option("--json", "as_json", is_flag=True, help="Return the link as JSON.")
def ads_show(project_name: str, as_json: bool):
    """Print the project's Google Ads link from local configuration."""
    project = ProjectRegistry().load(project_name)
    result = AdsResult(project=project.name, ads=project.config.ads)
    if as_json:
        # Projects without a landing page keep the pre-landing JSON shape: no landing_slug key until one is set.
        exclude = {"ads": {"landing_slug"}} if result.ads is not None and result.ads.landing_slug is None else None
        click.echo(json.dumps(result.model_dump(mode="json", exclude=exclude), ensure_ascii=False))
        return
    click.echo(render("ads.md.j2", result))


@ads.group("learning")
def ads_learning():
    """Create and list dated Google Ads learning files in the project's Obsidian folder; no Google calls."""


@ads_learning.command("new")
@click.argument("project_name")
@click.option("--start", required=True, callback=_trimmed, metavar="<date>", help="First day of the test, YYYY-MM-DD.")
@click.option("--end", required=True, callback=_trimmed, metavar="<date>", help="Last day of the test, YYYY-MM-DD.")
def ads_learning_new(project_name: str, start: str, end: str):
    """Create the learning file from the template, or return the existing path unchanged."""
    path, created = learnings.create(ProjectRegistry().load(project_name), start, end)
    if not created:
        click.echo(f"Learning file already exists (unchanged): {path}")
        return
    click.echo(f"Created learning file: {path}\n"
               "Fill in each section from the figures read for this test and from the research. "
               'Write a figure that cannot be read as "missing: <reason>"; never guess a figure. '
               "Leave the owner's decision empty.")


@ads_learning.command("list")
@click.argument("project_name")
@click.option("--json", "as_json", is_flag=True, help="Return the paths as JSON.")
def ads_learning_list(project_name: str, as_json: bool):
    """List the project's learning file paths, newest test first."""
    paths = learnings.listing(ProjectRegistry().load(project_name))
    if as_json:
        click.echo(json.dumps({"learnings": [str(path) for path in paths]}, ensure_ascii=False))
        return
    if not paths:
        click.echo(f"No learnings for project: {project_name}")
        return
    for path in paths:
        click.echo(str(path))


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


def _checklist_options(*, json_output: bool = False):
    def decorate(command):
        if json_output:
            command = click.option("--json", "as_json", is_flag=True, help="Return the result as JSON.")(command)
        command = click.option("--spec", required=True, callback=_trimmed, metavar="<spec>",
                               help="Spec folder name under the project's specs folder.")(command)
        return click.option("--project", required=True, callback=_trimmed, metavar="<project>",
                            help="Project name.")(command)
    return decorate


_by_option = click.option("--by", required=True, callback=_trimmed, metavar="<role>",
                          help="Your role (for example cos); self-declared and recorded, not verified.")


def _spec_folder(project: str, spec: str) -> Path:
    return spec_folder(ProjectRegistry().load(project).root / "specs", spec)


@main.group()
def checklist():
    """Lock, tick, and judge a spec's checklist; runs without LINEAR_API_TOKEN."""


@checklist.command("show")
@_checklist_options(json_output=True)
@click.option("--open", "open_only", is_flag=True, help="Only the todos not done and the criteria not passed.")
def checklist_show(project: str, spec: str, as_json: bool, open_only: bool):
    """Show the goal, the lock, and each todo's and criterion's state and what is left (read only)."""
    report = checklist_items.show_report(_spec_folder(project, spec), open_only=open_only)
    click.echo(json.dumps(report, ensure_ascii=False) if as_json else checklist_items.render_report(report))


@checklist.command("lock")
@_checklist_options()
@click.option("--spec-version", required=True, callback=_trimmed, metavar="<version>",
              help="Spec version being locked, for example v2.")
@click.option("--spec-sha256", required=True, callback=_trimmed, metavar="<sha256>",
              help="SHA-256 of the spec file, computed from the file on disk.")
@click.option("--checklist-sha256", required=True, callback=_trimmed, metavar="<sha256>",
              help="SHA-256 of the checklist file, computed from the file on disk.")
@_by_option
def checklist_lock(project: str, spec: str, spec_version: str, spec_sha256: str, checklist_sha256: str, by: str):
    """Record the spec and checklist fingerprints so neither can change unnoticed.

    After an unlock, lock the version it named or a newer one; unchanged items keep their progress."""
    record = checklist_unlock.lock_spec(_spec_folder(project, spec), spec_version=spec_version,
                                        spec_sha256=spec_sha256, checklist_sha256=checklist_sha256, by=by)
    click.echo(f"Locked {spec} at spec version {record['spec_version']} by {record['locked_by']} at {record['locked_at']}")


@checklist.command("tick")
@_checklist_options()
@click.option("--todo", required=True, callback=_trimmed, metavar="<id>", help="Todo id from the checklist, for example T1.")
@_by_option
def checklist_tick(project: str, spec: str, todo: str, by: str):
    """Mark a todo of a locked checklist done; only progress.json changes."""
    entry = checklist_items.tick(_spec_folder(project, spec), todo, by=by)
    click.echo(f"Ticked {todo} by {entry['by']} at {entry['at']}")


@checklist.command("judge")
@_checklist_options()
@click.option("--criterion", required=True, callback=_trimmed, metavar="<id>",
              help="Criterion id from the checklist, for example C1.")
@click.option("--verdict", required=True, type=click.Choice(checklist_items.VERDICTS), help="pass or fail.")
@click.option("--evidence", required=True, callback=_trimmed, metavar="<text>",
              help="What was checked and found; required for pass and fail.")
@click.option("--commit", required=True, callback=_trimmed, metavar="<sha>",
              help="Full 40-hex commit id reviewed; it must exist in the project's Git repository.")
@_by_option
def checklist_judge(project: str, spec: str, criterion: str, verdict: str, evidence: str, commit: str, by: str):
    """Record a pass or fail verdict for a criterion of a locked checklist; only progress.json changes."""
    loaded = ProjectRegistry().load(project)
    entry = checklist_items.judge(spec_folder(loaded.root / "specs", spec), loaded.code, criterion,
                                  verdict=verdict, evidence=evidence, commit=commit, by=by)
    click.echo(f"Judged {criterion} {verdict} by {entry['by']} at {entry['at']}")


@checklist.command("check")
@_checklist_options(json_output=True)
def checklist_check(project: str, spec: str, as_json: bool):
    """Report success only when the lock, both fingerprints, every criterion and every todo hold (read only)."""
    loaded = ProjectRegistry().load(project)
    report = checklist_review.check_report(spec_folder(loaded.root / "specs", spec), loaded.code)
    click.echo(json.dumps(report, ensure_ascii=False) if as_json else checklist_review.render_check(report))
    if not report["ok"]:
        raise click.exceptions.Exit(1)


@checklist.command("reopen")
@_checklist_options()
@click.option("--criterion", "criteria", required=True, multiple=True, callback=lambda c, p, v: [_trimmed(c, p, x) for x in v],
              metavar="<id>", help="Criterion id to reopen, for example C1; repeat for several.")
@click.option("--reason", callback=_trimmed, metavar="<text>", help="Why, for example the commit that changed it.")
@_by_option
def checklist_reopen(project: str, spec: str, criteria: list[str], reason: str | None, by: str):
    """Reopen only the named criteria that a later commit changed; the earlier verdicts are kept in history."""
    entries = checklist_review.reopen(_spec_folder(project, spec), criteria, by=by, reason=reason)
    first = next(iter(entries.values()))
    click.echo(f"Reopened {', '.join(entries)} by {first['by']} at {first['at']}; judge them again to close them")


@checklist.command("unlock")
@_checklist_options()
@click.option("--spec-version", required=True, callback=_trimmed, metavar="<version>",
              help="The new spec version (v<number>) the checklist will be locked at next; it must differ from the locked one.")
@_by_option
def checklist_unlock_command(project: str, spec: str, spec_version: str, by: str):
    """Unlock a locked checklist for a new spec version (change route only); the old state is kept in history/."""
    record = checklist_unlock.unlock(_spec_folder(project, spec), spec_version=spec_version, by=by)
    click.echo(f"Unlocked {spec} for spec version {record['target_version']} by {record['unlocked_by']} at "
               f"{record['unlocked_at']}; earlier lock, progress and checklist kept in {record['archived_to']}")
