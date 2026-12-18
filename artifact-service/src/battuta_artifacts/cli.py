"""Local-only management interface. JSON is output, never registration input."""

import hashlib
import json
import sqlite3
import sys
from pathlib import Path

import click
from cloudflare import Cloudflare, CloudflareError
from pydantic import ValidationError

from .cloudflare_sync import host_taken, settings_from_env, sync_public
from .config import database_path, private_base_url, public_artifact_base_url, public_domain
from .deploy import (
    access_settings_from_env,
    activate_version,
    cloudflare_credentials_from_env,
    collect_backend_sources,
    deploy_version,
    teardown,
    verify_build,
)
from .gateways import load_gateways
from .maps import fetch_map, insert_map, renderer_js
from .models import Metadata, assemble_files, media_type
from .preview import launch
from .public import check_publishable, public_url
from .registry import (
    ArtifactError,
    CloudCleanupFailed,
    Conflict,
    DeployFailed,
    PublicSyncFailed,
    Registry,
    migrate,
    validate_subdomain,
)
from .vendors import load_vendors


class ArtifactGroup(click.Group):
    def main(self, args=None, **kwargs):
        args = list(sys.argv[1:] if args is None else args)
        try:
            # Own the outer error boundary, including parsing before invoke().
            kwargs["standalone_mode"] = False
            return super().main(args, **kwargs)
        except (ArtifactError, ValidationError, OSError, sqlite3.Error, ValueError, click.ClickException) as exc:
            if isinstance(exc, ArtifactError):
                code, status = exc.code, exc.exit_code
            elif isinstance(exc, (OSError, sqlite3.Error)):
                code, status = "STORAGE_ERROR", 5
            else:
                code, status = "INVALID_INPUT", 2
            message = exc.format_message() if isinstance(exc, click.ClickException) else str(exc)
            if "--json" in args:
                click.echo(json.dumps({"ok": False, "error": {"code": code, "message": message}}))
            else:
                click.echo(f"Error: {message}", err=True)
            raise SystemExit(status) from exc


@click.group(cls=ArtifactGroup)
@click.option("--json", "json_output", is_flag=True, help="Return machine-readable output.")
@click.pass_context
def main(ctx, json_output):
    """Manage original host files exposed by the artifact service."""
    ctx.ensure_object(dict)
    ctx.obj["json"] = json_output


def output(ctx, json_output, **payload):
    if json_output or ctx.obj["json"]:
        click.echo(json.dumps({"ok": True, **payload}))
    elif "directory" in payload:
        from .bundles import file_tree
        vendors = "\n".join(
            f"- {vendor['name']} ({'selected' if vendor['selected'] else 'required'}): "
            f"{vendor['purpose']} imports {', '.join(vendor['imports'])}; styles {', '.join(vendor['stylesheets'])}"
            for vendor in payload["vendors"]
        )
        click.echo(payload["guidance"] + f"\nDirectory: {payload['directory']}" +
                   "\n\nConfigured vendors:\n" + vendors + "\n\nFiles and purposes:\n" +
                   file_tree(payload["files"]))
    elif "artifact" in payload:
        item = payload["artifact"]
        click.echo(f"{item['slug']} — {item['status']} (revision {item['revision']})")
        if "url" in item:
            click.echo(f"URL: {item['url']}\nCheck locally: {item['local_url']}")
        if "public_url" in item:
            click.echo(f"Public URL: {item['public_url']}")
    elif "artifacts" in payload:
        for item in payload["artifacts"]:
            click.echo(f"{item['slug']}\t{item['status']}\t{item['title']}\t{item['description']}\t{item.get('url', '')}")
    else:
        click.echo(payload.get("message", "Done."))


def cleanup_warning(cleanup) -> str:
    """Deregistration is committed; failed copy cleanup is a warning, not a failure."""
    if not cleanup.failed:
        return ""
    lines = "\n".join(f"  {item['path']}: {item['error']}" for item in cleanup.failed)
    return f"\nWarning: some version copies were not removed (registration is already removed):\n{lines}"


def registry():
    result = Registry(database_path())
    result.check_schema()
    return result


def cloudflare_client(settings):
    return Cloudflare(api_token=settings.api_token)


def private_app_settings():
    """Everything a private-app deploy needs; read before anything is deployed or changed."""
    return private_base_url(), access_settings_from_env(), cloudflare_credentials_from_env()


def teardown_private_apps(apps):
    """Tear down every app before any registry record is removed; a failed teardown raises and keeps them all."""
    if not apps:
        return
    base = private_base_url()
    try:
        credentials = cloudflare_credentials_from_env()
    except DeployFailed as exc:
        raise CloudCleanupFailed(f"Private app cleanup failed: {exc}") from None
    client = cloudflare_client(credentials)
    for app in apps:
        teardown(app, private_base_url=base, credentials=credentials, client=client)


def public_client():
    """Only public operations call this: it reads the Cloudflare credentials and builds the SDK client."""
    settings = settings_from_env()
    return settings, cloudflare_client(settings)


def resync(store):
    settings, client = public_client()
    return sync_public(store, settings, client)


def resync_after_withdraw(store, cleanup, settings, client):
    """Registration is already removed; a failed sync still reports which version copies were left behind."""
    try:
        return sync_public(store, settings, client)
    except PublicSyncFailed as exc:
        raise PublicSyncFailed(f"{exc}{cleanup_warning(cleanup)}") from exc


def target_slug(store, project, artifact, slug) -> str:
    """Artifacts are named by project and artifact, or by slug for those without a project such as Markdown copies."""
    if slug is None:
        if project is None or artifact is None:
            raise ArtifactError("Provide --slug, or --project and --artifact.")
        slug = store.project_artifact(project, artifact)["slug"]
    return slug


def check_host(settings, client, subdomain):
    """A DNS record this Worker does not own would be overwritten by attaching the host, so refuse it."""
    try:
        taken = host_taken(client, settings, f"{subdomain}.{settings.domain}")
    except (CloudflareError, OSError) as exc:
        raise PublicSyncFailed(f"Public sync failed: custom domain check failed ({type(exc).__name__}).") from None
    if taken:
        raise Conflict(f"Subdomain already taken: {subdomain}")


def presented(item):
    if item["status"] != "published":
        return item
    public_path = f"/a/{item['slug']}/"
    local_path = f"/artifacts{public_path}"
    result = {**item, "url": f"{private_base_url()}{public_path}", "local_url": f"http://127.0.0.1:8000{local_path}"}
    if item["is_public"]:
        result["public_url"] = public_url(item, public_domain())
    return result


def json_option(fn):
    return click.option("--json", "json_output", is_flag=True)(fn)


def file_options(fn):
    for option in [click.option("--file", "files", multiple=True, help="Additional relative file; repeat for each file."),
                   click.option("--entry", required=True), click.option("--root", type=click.Path(path_type=Path, file_okay=False))]:
        fn = option(fn)
    return fn


@main.command()
@json_option
@click.pass_context
def setup(ctx, json_output):
    """Explicitly create or upgrade the SQLite schema using Alembic."""
    private_base_url()
    public_artifact_base_url()  # Both base URLs are required before any schema change.
    migrate(database_path())
    output(ctx, json_output, message="Registry setup complete.")


@main.command()
@click.argument("name")
@click.option("--project", required=True)
@click.option("--slug")
@click.option("--vendor", "vendors", multiple=True, required=True,
              type=click.Choice([vendor.name for vendor in load_vendors()]))
@click.option("--title", required=True)
@click.option("--description", required=True)
@click.option("--kind", type=click.Choice(["static", "private-app"]), default="static", show_default=True,
              help="static is a published page; private-app adds a gateway-bound Worker API.")
@click.option("--gateway", "gateways", multiple=True, type=click.Choice(list(load_gateways())),
              help="Shared gateway the private app binds; repeat for each gateway. Requires --kind private-app.")
@json_option
@click.pass_context
def init(ctx, name, project, slug, vendors, title, description, kind, gateways, json_output):
    """Initialize a vendor-selected HTML starter as a private draft."""
    from .bundles import initialize
    if kind == "static" and gateways:
        raise click.UsageError("--gateway requires --kind private-app.")
    if kind == "private-app" and "gdrive" not in gateways:
        raise click.UsageError("--kind private-app requires --gateway gdrive.")
    output(ctx, json_output, **initialize(registry(), project=project, name=name, slug=slug or name,
                                          vendors=vendors, title=title, description=description, kind=kind,
                                          gateways=gateways))


@main.command()
@click.option("--project", required=True)
@click.option("--artifact", required=True, help="Artifact name within the owning project.")
@click.option("--file", "files", multiple=True, help="Explicit additional relative asset; repeat for each file.")
@click.option("--expected-revision", type=click.IntRange(min=1))
@json_option
@click.pass_context
def build(ctx, project, artifact, files, expected_revision, json_output):
    """Snapshot the working files as the next draft version. Nothing is served until publish."""
    store = registry()
    current = store.project_artifact(project, artifact)
    store._expect(current, expected_revision)
    paths = [path for path in current["files"] if path != current["entry_path"]]
    requested = tuple(dict.fromkeys([*paths, *files]))
    private_app = current["kind"] == "private-app"
    if private_app and any(path.startswith("api/") for path in requested):
        raise ArtifactError("api/ files are the backend and are collected automatically; do not pass them as --file.")
    mapping = assemble_files(Path(current["source_root"]), current["entry_path"], requested, project=project)
    source_files = collect_backend_sources(Path(current["source_root"])) if private_app else None
    item = store.add_version(current["slug"], source_root=mapping["source_root"], entry_path=mapping["entry_path"],
                             format=mapping["format"], files=mapping["files"], status="draft",
                             source_files=source_files, expected_revision=current["revision"])
    if private_app:
        version = item["latest_version"]
        try:
            verify_build(item, Path(store.version(current["slug"], version)["root"]))
        except BaseException:
            store.discard_version(current["slug"], version)
            raise
    # A build changes no served page, so it neither needs the public base URL nor reports a link.
    output(ctx, json_output, artifact=item)


@main.command()
@click.option("--project", help="Project that owns the artifact; use with --artifact.")
@click.option("--artifact", help="Artifact name within the owning project.")
@click.option("--slug", help="Public slug, for artifacts without a project such as Markdown copies.")
@click.option("--public", "make_public", is_flag=True, help="Serve at a public URL.")
@click.option("--private", "make_private", is_flag=True, help="Withdraw the public URL.")
@click.option("--subdomain", help="Public host label, kept by later publishes; requires --public.")
@click.option("--expected-revision", type=click.IntRange(min=1))
@json_option
@click.pass_context
def publish(ctx, project, artifact, slug, make_public, make_private, subdomain, expected_revision, json_output):
    """Publish the newest draft version. A newest version that is already published changes nothing.

    Public artifacts stay public: later publishes and rollbacks update the public Worker.
    """
    private_base_url()  # Validate output configuration before making anything public.
    if make_public and make_private:
        raise click.UsageError("--public and --private are mutually exclusive.")
    if subdomain is not None and not make_public:
        raise click.UsageError("--subdomain requires --public.")
    store = registry()
    slug = target_slug(store, project, artifact, slug)
    current = store.get(slug)
    if current["kind"] == "private-app":
        return publish_private_app(ctx, store, current, make_public=make_public or subdomain is not None,
                                   expected_revision=expected_revision, json_output=json_output)
    store._expect(current, expected_revision)
    public = make_public or (not make_private and bool(current["is_public"]))
    if public and subdomain is None and not current["subdomain"]:
        raise click.UsageError("Public artifacts need --subdomain.")
    if public:
        check_publishable(store.version(slug, current["latest_version"]))
    new_subdomain = subdomain is not None and subdomain != current["subdomain"]
    if new_subdomain:
        validate_subdomain(subdomain)
    settings = client = None
    if public or current["is_public"]:
        settings, client = public_client()
    if new_subdomain:
        check_host(settings, client, subdomain)
    # One commit: a refused subdomain or a concurrent build rolls the publish back too.
    visibility = make_public if (make_public or make_private) else None
    item = store.publish(slug, expected_revision=current["revision"], public=visibility, subdomain=subdomain)
    if settings is not None:
        sync_public(store, settings, client)
    output(ctx, json_output, artifact=presented(item))


def publish_private_app(ctx, store, current, *, make_public, expected_revision, json_output):
    """Deploy the newest version as a tagged Worker version, then publish it. A failed deploy changes nothing."""
    if make_public:
        raise click.UsageError("Private apps cannot be public yet.")
    store._expect(current, expected_revision)
    if current["served_version"] != current["latest_version"]:
        base, access, credentials = private_app_settings()
        number = current["latest_version"]
        deploy_version(current, number, Path(store.version(current["slug"], number)["root"]),
                       private_base_url=base, access=access, credentials=credentials)
    item = store.publish(current["slug"], expected_revision=current["revision"])
    output(ctx, json_output, artifact=presented(item))


@main.command()
@click.option("--project", help="Project that owns the artifact; use with --artifact.")
@click.option("--artifact", help="Artifact name within the owning project.")
@click.option("--slug", help="Public slug, for artifacts without a project such as Markdown copies.")
@click.option("--to", "target", required=True, type=click.IntRange(min=1), help="Version to serve again.")
@click.option("--expected-revision", type=click.IntRange(min=1))
@json_option
@click.pass_context
def rollback(ctx, project, artifact, slug, target, expected_revision, json_output):
    """Serve an earlier version: publish it if it is a draft, and set newer published versions back to draft."""
    private_base_url()
    store = registry()
    slug = target_slug(store, project, artifact, slug)
    current = store.get(slug)
    if current["kind"] == "private-app":
        store._expect(current, expected_revision)
        _base, _access, credentials = private_app_settings()
        version_directory = Path(store.version(slug, target)["root"])
        activate_version(current, target, version_directory, credentials=credentials)  # Registry unchanged on failure.
        item = store.rollback(slug, to=target, expected_revision=expected_revision)
        output(ctx, json_output, artifact=presented(item))
        return
    settings = client = None
    if current["is_public"]:
        check_publishable(store.version(slug, target))
        settings, client = public_client()
    item = store.rollback(slug, to=target, expected_revision=expected_revision)
    if settings is not None:
        sync_public(store, settings, client)
    output(ctx, json_output, artifact=presented(item))


@main.command("add-map")
@click.option("--project", required=True)
@click.option("--artifact", required=True, help="Artifact name within the owning project.")
@click.option("--map-id", "map_id", required=True, help="Map returned by a battuta-location tool.")
@click.option("--slot", default="main", show_default=True, help="Map position on the page; repeat for more maps.")
@json_option
@click.pass_context
def add_map(ctx, project, artifact, map_id, slot, json_output):
    """Inline a location map into a draft's entry page. Writes nothing if anything fails."""
    current = registry().project_artifact(project, artifact)
    data = fetch_map(map_id)
    entry = Path(current["source_root"]) / current["entry_path"]
    updated = insert_map(entry.read_text(encoding="utf-8"), slot, data, renderer_js())
    temporary = entry.with_name(entry.name + ".battuta-map.tmp")
    temporary.write_text(updated, encoding="utf-8")
    temporary.replace(entry)
    result = {"ok": True, "artifact": current["slug"], "entry": current["entry_path"], "slot": slot, "map_id": map_id}
    click.echo(json.dumps(result) if json_output or ctx.obj["json"] else f"Added map {map_id} to slot {slot} in {entry.name}.")


def markdown_digest(source: Path) -> str:
    """Read the origin once; the bytes must be UTF-8 Markdown and the digest identifies the version."""
    from .files import open_source
    with open_source(str(source.parent), source.name) as stream:
        data = stream.read()
    data.decode("utf-8")
    return hashlib.sha256(data).hexdigest()


@main.command("add-file")
@click.option("--type", "file_type", type=click.Choice(["markdown"]), required=True)
@click.option("--file", "source", type=click.Path(path_type=Path), help="Absolute origin Markdown file, for a new artifact.")
@click.option("--slug", required=True)
@click.option("--title")
@click.option("--description")
@click.option("--replace-latest", is_flag=True, help="Publish a new version from the recorded origin if it changed.")
@json_option
@click.pass_context
def add_file(ctx, file_type, source, slug, title, description, replace_latest, json_output):
    """Copy an origin Markdown file into a published version; --replace-latest refreshes it from the origin."""
    private_base_url()
    store = registry()
    if replace_latest:
        if source is not None or title is not None or description is not None:
            raise ArtifactError("--replace-latest reads the recorded origin; omit --file, --title and --description.")
        current = store.get(slug)
        if current["latest_origin_sha256"] is None:
            raise ArtifactError(f"Artifact {slug} has no recorded Markdown origin.")
        origin = Path(current["source_root"]) / current["entry_path"]
        digest = markdown_digest(origin)
        if digest == current["latest_origin_sha256"]:
            output(ctx, json_output, artifact=presented(current), unchanged=True)
            return
        entry = current["entry_path"]
        name = f"{slug}-v{current['latest_version'] + 1}.md"
        item = store.add_version(slug, source_root=current["source_root"], entry_path=entry, format="markdown",
                                 files={entry: media_type(entry)}, status="published", version_paths={entry: name},
                                 origin_sha256=digest, expected_revision=current["revision"])
        output(ctx, json_output, artifact=presented(item), unchanged=False)
        return
    if source is None or title is None or description is None:
        raise ArtifactError("Provide --file, --title and --description, or --replace-latest.")
    metadata = Metadata(slug=slug, title=title, description=description)
    if not source.is_absolute() or source.suffix.lower() not in (".md", ".markdown"):
        raise ArtifactError("Provide an absolute Markdown file path (.md or .markdown).")
    digest = markdown_digest(source)
    mapping = assemble_files(None, str(source), ())
    item = store.register(**metadata.model_dump(), **mapping, status="published",
                          version_paths={mapping["entry_path"]: f"{slug}-v1.md"}, origin_sha256=digest)
    output(ctx, json_output, artifact=presented(item))


@main.command()
@click.argument("slug")
@click.option("--title")
@click.option("--description")
@click.option("--expected-revision", type=click.IntRange(min=1))
@json_option
@click.pass_context
def update(ctx, slug, title, description, expected_revision, json_output):
    """Update supplied metadata without changing files."""
    if title is None and description is None:
        raise ArtifactError("Provide --title or --description.")
    store = registry()
    current = store.get(slug)
    presented(current)
    Metadata(slug=slug, title=title if title is not None else current["title"],
             description=description if description is not None else current["description"])
    output(ctx, json_output, artifact=presented(store.update_metadata(slug, title=title, description=description,
                                                                     expected_revision=expected_revision)))


@main.command("replace-files")
@click.argument("slug")
@file_options
@click.option("--expected-revision", type=click.IntRange(min=1))
@json_option
@click.pass_context
def replace_files(ctx, slug, root, entry, files, expected_revision, json_output):
    """Replace the complete file configuration; omitted files lose access."""
    store = registry()
    current = store.get(slug)
    presented(current)
    mapping = assemble_files(root, entry, files, project=current["project"])
    if current["project"] is not None and (mapping["source_root"] != current["source_root"] or mapping["entry_path"] != "index.html"):
        raise ArtifactError("Project presentations retain their managed directory and index.html entry.")
    store._expect(current, expected_revision)
    item = store.replace_files(slug, **mapping, expected_revision=current["revision"])
    output(ctx, json_output, artifact=presented(item))


@main.command("list")
@json_option
@click.pass_context
def list_artifacts(ctx, json_output):
    """List registered artifacts."""
    output(ctx, json_output, artifacts=[presented(item) for item in registry().list()])


@main.command()
@click.argument("slug")
@json_option
@click.pass_context
def show(ctx, slug, json_output):
    """Show local source mapping, metadata, and exact allowlist."""
    item = presented(registry().get(slug))
    if not json_output and not ctx.obj["json"]:
        click.echo(json.dumps(item, indent=2))
    else:
        output(ctx, json_output, artifact=item)


@main.command()
@click.argument("slug")
@click.option("--expected-revision", type=click.IntRange(min=1))
@json_option
@click.pass_context
def deregister(ctx, slug, expected_revision, json_output):
    """Remove registration only; never delete source files."""
    store = registry()
    item = store.get(slug)
    if item["kind"] == "private-app":
        store._expect(item, expected_revision)
        teardown_private_apps([item])  # Torn down first: a failure keeps the registration.
    settings = client = None
    if item["is_public"]:
        settings, client = public_client()  # Refused before removal when credentials are missing.
    cleanup = store.deregister(slug, expected_revision=expected_revision)
    if settings is not None:
        resync_after_withdraw(store, cleanup, settings, client)
    output(ctx, json_output, message=f"Deregistered {slug}; source files unchanged." + cleanup_warning(cleanup),
           version_cleanup=cleanup.as_dict())


@main.command("deregister-project")
@click.argument("project")
@json_option
@click.pass_context
def deregister_project(ctx, project, json_output):
    """Withdraw all artifacts owned by a registered project."""
    from battuta_project.registry import ProjectRegistry

    root = ProjectRegistry().load(project).root
    store = registry()
    teardown_private_apps(store.project_private_apps(project, root))  # Before any record is removed.
    settings = client = None
    if store.project_has_public(project, root):
        settings, client = public_client()  # Refused before removal when credentials are missing.
    slugs, cleanup = store.deregister_project(project, root)
    if settings is not None:
        resync_after_withdraw(store, cleanup, settings, client)
    output(ctx, json_output, artifacts_removed=slugs, version_cleanup=cleanup.as_dict(),
           message=f"Deregistered {len(slugs)} artifact(s); source files unchanged." + cleanup_warning(cleanup))


@main.command("sync-public")
@json_option
@click.pass_context
def sync_public_command(ctx, json_output):
    """Reconcile the public Worker and its custom domains with every public artifact."""
    hosts = resync(registry())
    output(ctx, json_output, hosts=hosts, message="Synced public hosts: " + (", ".join(hosts) or "none") + ".")


@main.command()
@click.option("--project", required=True)
@click.option("--artifact", required=True, help="Artifact name within the owning project.")
@click.option("--port", default=0, type=click.IntRange(min=0, max=65535), help="Localhost port; 0 picks a free one.")
@json_option
@click.pass_context
def preview(ctx, project, artifact, port, json_output):
    """Serve the working files on localhost for checks before build; returns at once and exits after 30 idle minutes."""
    started = launch(project, artifact, port=port)
    if json_output or ctx.obj["json"]:
        click.echo(json.dumps({"ok": True, **started}))
    else:
        click.echo(f"Preview: {started['url']} (pid {started['pid']})")


@main.command()
@click.option("--port", default=8000, type=click.IntRange(min=0, max=65535), show_default=True)
def serve(port):
    """Run the read-only service on 127.0.0.1 (never migrate schema)."""
    import uvicorn
    from .app import create_app

    registry()
    uvicorn.run(create_app(), host="127.0.0.1", port=port)
