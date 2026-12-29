"""Generated app config, builds of artifact apps, and Cloudflare deploy, rollback and teardown."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from cloudflare import CloudflareError, NotFoundError

from battuta_redact import Redactor

from . import runner
from .config import private_base_url, public_domain
from .gateways import load_gateways
from .models import media_type
from .public import HTML_SUFFIXES, app_rum_token, with_beacon
from .registry import ArtifactError, CloudCleanupFailed, DeployFailed

CLOUDFLARE_CREDENTIAL_VARS = ("CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID")


@dataclass(frozen=True)
class Binding:
    """A gateway binding. `export_name` selects the gateway's entrypoint; with one, the props are role-based
    (`auth`), otherwise they carry only the app id (`app_id`)."""
    binding: str
    service: str
    export_name: str | None = None
    props: str = "app_id"


def gateway_bindings(names) -> list[Binding]:
    catalog = load_gateways()
    return [Binding(catalog[name].binding, catalog[name].service, catalog[name].export_name,
                    "auth" if catalog[name].export_name else "app_id") for name in names]


def _build_env() -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if key not in CLOUDFLARE_CREDENTIAL_VARS}
    env["WRANGLER_SEND_METRICS"] = "false"
    return env


@dataclass(frozen=True)
class CloudflareCredentials:
    account_id: str
    api_token: str = field(repr=False)


def cloudflare_credentials_from_env() -> CloudflareCredentials:
    values = {name: os.environ.get(name, "").strip() for name in CLOUDFLARE_CREDENTIAL_VARS}
    missing = [name for name, value in values.items() if not value]
    if missing:
        raise DeployFailed(f"missing required environment variable(s): {', '.join(missing)}")
    return CloudflareCredentials(account_id=values["CLOUDFLARE_ACCOUNT_ID"], api_token=values["CLOUDFLARE_API_TOKEN"])


def _redact(text: str, credentials: CloudflareCredentials) -> str:
    return Redactor([credentials.api_token]).redact(text)


def _cloud_env(credentials: CloudflareCredentials) -> dict[str, str]:
    env = _build_env()
    env["CLOUDFLARE_ACCOUNT_ID"] = credentials.account_id
    env["CLOUDFLARE_API_TOKEN"] = credentials.api_token
    return env


def _zone_for_host(client, host: str):
    """The zone whose name is the longest suffix of the host."""
    matches = [zone for zone in client.zones.list()
               if host == zone.name or host.endswith("." + zone.name)]
    if not matches:
        return None
    return max(matches, key=lambda zone: len(zone.name))


APP_CONFIG_PATH = Path(".battuta") / "cloudflare.json"
STATIC_BUDGET_BYTES = 20 * 1024 * 1024
WORKER_CONFIG = Path("v1/workers/default/worker.config.json")
ASSETS_DIR = Path("v1/workers/default/assets")


def _binding_entry(binding: Binding, *, app_id: str, origin: str | None) -> dict:
    if binding.props == "auth":
        # Sign-in needs the app's own origin; preview has none, and its fake ignores props.
        props = {"role": "app", "appId": app_id, "providers": ["google", "email-code"]}
        if origin is not None:
            props["origin"] = origin
    else:
        props = {"appId": app_id}
    entry = {"type": "worker", "worker": binding.service, "props": props}
    if binding.export_name is not None:
        entry["exportName"] = binding.export_name
    return entry


def database_binding(database_id: str | None) -> dict:
    """The app's D1 binding: local in preview, the account's database by ID for a deploy."""
    return {"type": "d1"} if database_id is None else {"type": "d1", "id": database_id}


def database_name(slug: str) -> str:
    return f"battuta-app-{slug}"


def storage_bucket_name(artifact_id: str) -> str:
    """The app's R2 bucket, named from the artifact's unique registry id (never the slug, which can be reused).

    Always 48 characters, inside R2's 3 to 63. Each app is bound to its own bucket only, as FILES. The shape of
    the binding entry is not yet checked against a live `cf` build. Opt-in: apps without `has_storage` get none.
    """
    return f"battuta-app-{artifact_id}"


OBJECT_PAGE = 1000  # Objects listed per request when emptying a bucket.
FILES_BINDING = "FILES"  # The Worker's name for the app's bucket; the storage starter reads env.FILES.
# A private app with storage gets this variable, a TextBinding ({"type": "text", "value": str} in @cloudflare/config
# 1.3.0), so the storage starter's default file rule can tell it from a public app. A public app gets none.
VISIBILITY_VAR = "BATTUTA_APP_VISIBILITY"
PRIVATE_VISIBILITY = "private"


def storage_binding(bucket_name: str | None) -> dict:
    """The app's R2 binding: nameless and local in preview (no cloud call), the account's bucket by name for a deploy."""
    return {"type": "r2"} if bucket_name is None else {"type": "r2", "name": bucket_name}


def render_app_config(*, slug: str, worker_name: str, bindings: list[Binding], mode: str,
                      private_host: str | None = None, public_host: str | None = None,
                      has_database: bool = False, database_id: str | None = None,
                      has_storage: bool = False, storage_bucket: str | None = None, private: bool = False) -> dict:
    """Camel-case Cloudflare fragment that vite.config.ts merges over the author's worker config.

    A deploy build is rendered before publish, when the database ID is not known yet; the deploy then writes
    the binding into the built config (see deploy_app_version). Only a deploy with an ID renders it here.
    The bucket name is known up front, so a deploy with `storage_bucket` renders the FILES binding here. Preview
    renders a nameless local FILES binding for an app with storage and never takes a bucket name. A `private` app
    with storage also gets the visibility marker; a public app, or one without storage, gets none.
    """
    origin = None
    database = {}
    files = {}
    if storage_bucket is not None and mode != "deploy":
        raise ValueError("storage bucket is bound by a deploy config only")
    has_storage = has_storage or storage_bucket is not None
    if mode == "deploy" and has_storage and storage_bucket is None:
        raise ValueError("deploy config needs the storage bucket name")
    if has_storage:
        files = {FILES_BINDING: storage_binding(storage_bucket)}
        if private:
            files[VISIBILITY_VAR] = {"type": "text", "value": PRIVATE_VISIBILITY}
    if mode == "preview":
        if private_host is not None or public_host is not None:
            raise ValueError("preview config takes no hosts")
        if database_id is not None:
            raise ValueError("preview config takes no database ID")
        app_id = f"{slug}-dev"
        routing: dict = {}
        if has_database:
            database = {"DB": database_binding(None)}
    elif mode == "deploy":
        if (private_host is None) == (public_host is None):
            raise ValueError("deploy config needs exactly one of private_host or public_host")
        app_id = slug
        if private_host is not None:
            if any(b.props == "auth" for b in bindings):
                raise ValueError("auth gateway needs a public app")
            # No zone: Cloudflare resolves the zone from the host (phase 0 confirms this).
            base = f"{private_host}/artifacts/a/{slug}"
            patterns = [f"{base}/_serverFn/*"]
            if has_storage:
                # The file API: the list is at files/ (a query string goes after it) and everything under files/.
                # The bare files stays routed too, because files/* may not match it. Not `files*`, which would catch /files2.
                patterns += [f"{base}/files", f"{base}/files/*"]
            routing = {"triggers": [{"type": "fetch", "pattern": p} for p in patterns]}
        else:
            routing = {"domains": [public_host]}
            origin = f"https://{public_host}"
        if database_id is not None:
            if not has_database:
                raise ValueError("database ID given for an app without a database")
            database = {"DB": database_binding(database_id)}
    else:
        raise ValueError(f"unknown mode: {mode}")
    return {
        "name": worker_name,
        "workersDev": False,
        "previewUrls": False,
        "env": {**{b.binding: _binding_entry(b, app_id=app_id, origin=origin) for b in bindings}, **database,
                **files},
        **routing,
    }


def base_path(slug: str, public: bool) -> str:
    return "/" if public else f"/artifacts/a/{slug}/"


def write_app_config(directory: Path, config: dict) -> Path:
    path = directory / APP_CONFIG_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    return path


def verify_output(output_dir: Path, expected: dict) -> None:
    """Check the built worker config carries battuta-artifact's values; extra author bindings are allowed."""
    path = output_dir / WORKER_CONFIG
    if not path.is_file():
        raise ArtifactError(f"build output is missing {WORKER_CONFIG}")
    try:
        built = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ArtifactError(f"{WORKER_CONFIG} is not valid JSON") from exc
    if built.get("name") != expected.get("name"):
        raise ArtifactError("built worker name differs from the expected name")
    if built.get("workersDev") is not False:
        raise ArtifactError("built worker enables workers.dev")
    if built.get("previewUrls") is not False:
        raise ArtifactError("built worker enables preview URLs")
    if (built.get("triggers") or None) != (expected.get("triggers") or None):
        raise ArtifactError("built worker triggers differ from the expected triggers")
    if (built.get("domains") or None) != (expected.get("domains") or None):
        raise ArtifactError("built worker domains differ from the expected domains")
    built_env = built.get("env") or {}
    expected_env = expected.get("env", {})
    if VISIBILITY_VAR in built_env and VISIBILITY_VAR not in expected_env:
        raise ArtifactError(f"built worker sets {VISIBILITY_VAR}, which is reserved for private apps with storage")
    for name, binding in built_env.items():
        # By type, not name: the only R2 binding allowed is the app's own FILES bucket (none without storage).
        if isinstance(binding, dict) and binding.get("type") == "r2" and not (
                name == FILES_BINDING and binding == expected_env.get(FILES_BINDING)):
            raise ArtifactError(f"built worker binding {name} is an R2 binding that is not the app's own file bucket")
    for name, binding in expected_env.items():
        if built_env.get(name) != binding:
            raise ArtifactError(f"built worker binding {name} is missing or differs from the expected gateway")


def static_size(output_dir: Path) -> int:
    root = output_dir / ASSETS_DIR
    return sum(p.stat().st_size for p in root.rglob("*") if p.is_file() and not p.is_symlink())


def size_warning(size: int) -> str | None:
    if size <= STATIC_BUDGET_BYTES:
        return None
    mb = size / (1024 * 1024)
    budget_mb = STATIC_BUDGET_BYTES / (1024 * 1024)
    return (f"static assets are {mb:.1f} MB, above the {budget_mb:.0f} MB soft budget; "
            "load large libraries with import() or use a library from the approved catalog")


BUILD_DIR = "_build"
SITE_DIR = f"{BUILD_DIR}/site"
OUTPUT_DIR = f"{BUILD_DIR}/output"
APP_DEPLOY_FILES = ("package.json", "pnpm-lock.yaml", "pnpm-workspace.yaml")
MIGRATIONS_DIR = "migrations"
SOURCE_SKIPPED_DIRS = ("node_modules", "dist", BUILD_DIR)


def _source_skipped(part: str) -> bool:
    return part.startswith(".") or part in SOURCE_SKIPPED_DIRS


def app_source_paths(source_root: Path) -> list[str]:
    """Regular files of an app's working folder as relative POSIX paths; generated, hidden and linked paths are left out."""
    paths = []
    for dirpath, dirnames, filenames in os.walk(source_root):
        base = Path(dirpath)
        dirnames[:] = [name for name in dirnames if not _source_skipped(name) and not (base / name).is_symlink()]
        for name in filenames:
            full = base / name
            if _source_skipped(name) or full.is_symlink() or not full.is_file():
                continue
            paths.append(full.relative_to(source_root).as_posix())
    return sorted(paths)


def _files_under(directory: Path) -> list[str]:
    return sorted(path.relative_to(directory).as_posix() for path in directory.rglob("*")
                  if path.is_file() and not path.is_symlink())


@dataclass(frozen=True)
class AppBuild:
    """A finished build in a temporary directory: `served` is what a private app serves, `stored` is what
    the version keeps unserved (source, build output, and for public apps the site too)."""
    root: Path
    served: dict[str, str]
    stored: dict[str, str]
    warnings: list[str]


def _add_beacon(site: Path, token: str) -> None:
    """Add the public-app analytics beacon to every built HTML page, before deploy and snapshot both copy it."""
    for rel in _files_under(site):
        if rel.lower().endswith(HTML_SUFFIXES):
            page = site / rel
            try:
                text = page.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                raise ArtifactError(f"Public HTML file is not UTF-8: {rel}") from None
            page.write_text(with_beacon(text, token, rel), encoding="utf-8")


@contextmanager
def app_build(item: dict, source_root: Path) -> Iterator[AppBuild]:
    """Copy the working folder to a temporary directory, check it, build it and dry-run the deploy there.

    The temporary directory exists only inside the block: the caller snapshots `root` before it is removed.
    Raises ArtifactError at the first failing step, naming it.
    """
    if os.path.lexists(source_root / BUILD_DIR):
        raise ArtifactError(f"{BUILD_DIR}/ is reserved for battuta-artifact build output; remove it from the app folder")
    public = bool(item["is_public"])
    if public:
        rum_token = app_rum_token()
        host = {"public_host": f"{item['subdomain']}.{public_domain()}"}
    else:
        host = {"private_host": urlsplit(private_base_url()).hostname or ""}
    bindings = gateway_bindings(item["gateways"])
    storage_bucket = storage_bucket_name(item["id"]) if item["has_storage"] else None
    expected = render_app_config(slug=item["slug"], worker_name=item["worker_name"], bindings=bindings,
                                 mode="deploy", has_database=item["has_database"], has_storage=item["has_storage"],
                                 storage_bucket=storage_bucket, private=not item["is_public"], **host)
    paths = app_source_paths(source_root)
    with tempfile.TemporaryDirectory(prefix="battuta-build-") as tmp:
        root = Path(tmp)
        for rel in paths:
            target = root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source_root / rel, target)
        config_path = write_app_config(root, expected)
        env = _build_env()
        env.update({"BATTUTA_CLOUDFLARE_CONFIG": str(config_path.absolute()),
                    "BATTUTA_BASE_PATH": base_path(item["slug"], public), "CI": "true"})
        runner.run(["pnpm", "install", "--frozen-lockfile"], cwd=root, env=env, step="pnpm install")
        runner.run(["pnpm", "run", "typecheck"], cwd=root, env=env, step="typecheck")
        runner.run(["pnpm", "run", "test"], cwd=root, env=env, step="app tests")
        runner.run(["pnpm", "run", "build"], cwd=root, env=env, step="vite build")
        output = root / ".cloudflare" / "output"
        if public:
            _add_beacon(output / ASSETS_DIR, rum_token)
        verify_output(output, expected)
        warnings = [warning] if (warning := size_warning(static_size(output))) else []
        runner.run(["pnpm", "exec", "cf", "deploy", "--prebuilt", "--dry-run", "--provision=false"], cwd=root,
                   env=env, step="cf dry run")
        site = output / ASSETS_DIR
        if not (site / "index.html").is_file():
            raise ArtifactError("vite build did not produce the app shell index.html")
        shutil.copytree(site, root / SITE_DIR)
        shutil.copytree(output, root / OUTPUT_DIR)
        site_files = {f"{SITE_DIR}/{rel}": media_type(rel) for rel in _files_under(root / SITE_DIR)}
        output_files = {f"{OUTPUT_DIR}/{rel}": media_type(rel) for rel in _files_under(root / OUTPUT_DIR)}
        served = {} if public else site_files
        stored_paths = [*paths, *output_files, *(site_files if public else ())]
        stored = {path: path for path in stored_paths}
        yield AppBuild(root=root, served=served, stored=stored, warnings=warnings)


def ensure_app_database(client, credentials: CloudflareCredentials, slug: str) -> str:
    """The app's D1 database: the account's database with the exact name, else a new one. Returns its ID."""
    name = database_name(slug)
    try:
        matches = [database for database in client.d1.database.list(account_id=credentials.account_id, name=name)
                   if database.name == name]
        if matches:
            return matches[0].uuid
        return client.d1.database.create(account_id=credentials.account_id, name=name).uuid
    except (CloudflareError, OSError) as exc:
        raise DeployFailed(
            f"App database could not be ensured ({type(exc).__name__}): {_redact(str(exc), credentials)}") from None


def delete_app_database(client, credentials: CloudflareCredentials, database_id: str) -> None:
    """Delete an app's database; one already gone is not an error."""
    try:
        client.d1.database.delete(database_id, account_id=credentials.account_id)
    except NotFoundError:
        pass
    except (CloudflareError, OSError) as exc:
        raise CloudCleanupFailed(
            f"App cleanup failed ({type(exc).__name__}): {_redact(str(exc), credentials)}") from None


def ensure_app_bucket(client, credentials: CloudflareCredentials, bucket_name: str) -> None:
    """The app's R2 bucket: left alone if it exists, else created (default location, no jurisdiction).

    `cf deploy` runs with --provision=false and never creates it, so a storage app must not deploy before this.
    """
    try:
        try:
            client.r2.buckets.get(bucket_name, account_id=credentials.account_id)
        except NotFoundError:
            client.r2.buckets.create(account_id=credentials.account_id, name=bucket_name)
    except (CloudflareError, OSError) as exc:
        raise DeployFailed(
            f"App file bucket could not be ensured ({type(exc).__name__}): {_redact(str(exc), credentials)}") from None


def delete_app_bucket(client, credentials: CloudflareCredentials, bucket_name: str) -> None:
    """Delete every object in the app's bucket (a page at a time), then the bucket; one already gone is not an error.

    Only the explicit delete-data choice calls this. A failure at either step raises CloudCleanupFailed that says
    the deletion is partial, so the caller keeps the registration and the bucket.
    """
    account = credentials.account_id
    try:
        while True:
            page = client.r2.buckets.objects.list(bucket_name, account_id=account, per_page=OBJECT_PAGE)
            objects = list(page.result)
            if not objects:
                break
            if any(not obj.key for obj in objects):
                raise OSError("bucket listing returned an object without a key")
            for obj in objects:
                try:
                    client.r2.buckets.objects.delete(obj.key, account_id=account, bucket_name=bucket_name)
                except NotFoundError:
                    pass
    except NotFoundError:
        return  # The bucket itself is gone.
    except (CloudflareError, OSError) as exc:
        raise CloudCleanupFailed(
            f"Partial deletion: the file bucket {bucket_name} could not be emptied ({type(exc).__name__}): "
            f"{_redact(str(exc), credentials)}") from None
    try:
        client.r2.buckets.delete(bucket_name, account_id=account)
    except NotFoundError:
        pass
    except (CloudflareError, OSError) as exc:
        raise CloudCleanupFailed(
            f"Partial deletion: the file bucket {bucket_name} was emptied but could not be removed "
            f"({type(exc).__name__}): {_redact(str(exc), credentials)}") from None


def deploy_app_version(item: dict, number: int, version_directory: Path, *, credentials: CloudflareCredentials,
                       database_id: str | None = None) -> None:
    """Upload the version's built Worker as v<N> from its snapshot; no rebuild.

    An app with a database first applies the version's migrations to it, and only then deploys; a failure of
    either stops the deploy with the version still a draft.
    """
    env = _cloud_env(credentials)
    env["CI"] = "true"
    try:
        with tempfile.TemporaryDirectory(prefix="battuta-deploy-") as tmp:
            root = Path(tmp)
            # Snapshot files are read-only; copyfile does not copy modes, so the copy is writable.
            shutil.copytree(version_directory / OUTPUT_DIR, root / ".cloudflare" / "output",
                            copy_function=shutil.copyfile)
            for name in APP_DEPLOY_FILES:
                shutil.copyfile(version_directory / name, root / name)
            if item["has_database"]:
                if database_id is None:
                    raise ArtifactError("app database ID is unknown")
                _bind_database(root, database_id)
                migrations = root / MIGRATIONS_DIR
                if (version_directory / MIGRATIONS_DIR).is_dir():
                    shutil.copytree(version_directory / MIGRATIONS_DIR, migrations, copy_function=shutil.copyfile)
                else:
                    migrations.mkdir()
            runner.run(["pnpm", "install", "--frozen-lockfile"], cwd=root, env=env, step="pnpm install")
            if item["has_database"]:
                runner.run(["pnpm", "exec", "cf", "d1", "migrations", "apply", database_id, "--dir", MIGRATIONS_DIR],
                           cwd=root, env=env, step="d1 migrations")
            runner.run(["pnpm", "exec", "cf", "deploy", "--prebuilt", "--tag", f"v{number}",
                        "--message", f"{item['slug']} v{number}", "--provision=false"],
                       cwd=root, env=env, step="cf deploy")
    except (ArtifactError, OSError, ValueError) as exc:
        raise DeployFailed(f"App deploy failed: {_redact(str(exc), credentials)}") from None


def _bind_database(root: Path, database_id: str) -> None:
    """Add the D1 binding to the built worker config; the build ran before the database ID was known."""
    path = root / ".cloudflare" / "output" / WORKER_CONFIG
    config = json.loads(path.read_text(encoding="utf-8"))
    config.setdefault("env", {})["DB"] = database_binding(database_id)
    path.write_text(json.dumps(config), encoding="utf-8")


def _annotations(version) -> dict:
    annotations = getattr(version, "annotations", None)
    if annotations is None:
        return {}
    if hasattr(annotations, "model_dump"):
        return annotations.model_dump(by_alias=True)
    return dict(annotations)


def activate_tag(client, credentials: CloudflareCredentials, worker_name: str, number: int) -> None:
    """Send 100% of the Worker's traffic to the version tagged v<N> by an earlier deploy."""
    tag = f"v{number}"
    try:
        versions = client.workers.scripts.versions.list(worker_name, account_id=credentials.account_id)
        match = next((version for version in versions if _annotations(version).get("workers/tag") == tag), None)
        if match is None:
            raise DeployFailed(f"App version {tag} not found; rebuild and publish instead.")
        client.workers.scripts.deployments.create(
            worker_name, account_id=credentials.account_id, strategy="percentage",
            versions=[{"version_id": match.id, "percentage": 100}])
    except (CloudflareError, OSError) as exc:
        raise DeployFailed(
            f"App version {tag} could not be activated ({type(exc).__name__}): "
            f"{_redact(str(exc), credentials)}") from None


def teardown_app(item: dict, *, private_host: str, public_domain: str, credentials: CloudflareCredentials,
                 client) -> None:
    """Remove the app's route (private) or custom domain (public), then its Worker; a missing Worker is already gone."""
    worker = item["worker_name"]
    try:
        if item["is_public"]:
            hostname = f"{item['subdomain']}.{public_domain}"
            for domain in client.workers.domains.list(account_id=credentials.account_id, hostname=hostname):
                if domain.service == worker:
                    client.workers.domains.delete(domain.id, account_id=credentials.account_id)
        else:
            zone = _zone_for_host(client, private_host)
            if zone is None:
                raise CloudCleanupFailed(f"App cleanup failed: no Cloudflare zone for {private_host}")
            for route in list(client.workers.routes.list(zone_id=zone.id)):
                if route.script == worker:
                    client.workers.routes.delete(route.id, zone_id=zone.id)
        try:
            client.workers.scripts.delete(worker, account_id=credentials.account_id)
        except NotFoundError:
            pass
    except (CloudflareError, OSError) as exc:
        raise CloudCleanupFailed(
            f"App cleanup failed ({type(exc).__name__}): {_redact(str(exc), credentials)}") from None
