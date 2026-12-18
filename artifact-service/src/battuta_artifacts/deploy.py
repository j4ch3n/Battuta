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

from . import runner
from .config import private_base_url, public_domain
from .gateways import load_gateways
from .models import media_type
from .registry import ArtifactError, CloudCleanupFailed, DeployFailed

FORBIDDEN_KEYS = ("name", "routes", "route", "services", "workers_dev", "preview_urls", "account_id", "custom_domain")
GENERATED_CONFIG_NAME = ".wrangler-battuta.jsonc"
CLOUDFLARE_CREDENTIAL_VARS = ("CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID")


def _strip_comments(text: str) -> str:
    out: list[str] = []
    i = 0
    n = len(text)
    in_string = False
    escaped = False
    while i < n:
        ch = text[i]
        if in_string:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            i += 1
            continue
        if ch == '"':
            in_string = True
            out.append(ch)
            i += 1
        elif text.startswith("//", i):
            end = text.find("\n", i)
            i = n if end == -1 else end
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            if end == -1:
                raise ArtifactError("unterminated block comment in JSONC")
            i = end + 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _strip_trailing_commas(text: str) -> str:
    out: list[str] = []
    in_string = False
    escaped = False
    for i, ch in enumerate(text):
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            out.append(ch)
            continue
        if ch == '"':
            in_string = True
        elif ch == ",":
            rest = text[i + 1:].lstrip()
            if rest[:1] in ("}", "]"):
                continue
        out.append(ch)
    return "".join(out)


def parse_jsonc(text: str) -> dict:
    """Parse JSON with comments and trailing commas (JSONC) into a dict."""
    try:
        data = json.loads(_strip_trailing_commas(_strip_comments(text)))
    except json.JSONDecodeError as exc:
        raise ArtifactError(f"invalid JSONC: {exc}") from exc
    if not isinstance(data, dict):
        raise ArtifactError("wrangler config must be a JSON object")
    return data


def load_author_config(path: Path) -> dict:
    """Load the app author's wrangler.jsonc and reject keys that battuta-artifact owns."""
    author = parse_jsonc(path.read_text(encoding="utf-8"))
    for key in FORBIDDEN_KEYS:
        if key in author:
            raise ArtifactError(f"wrangler.jsonc must not set {key}; battuta-artifact sets it")
    for key in ("main", "compatibility_date"):
        if not isinstance(author.get(key), str):
            raise ArtifactError(f"wrangler.jsonc must set {key} as a string")
    return author


@dataclass(frozen=True)
class Binding:
    binding: str
    service: str


def render_config(
    author: dict,
    *,
    slug: str,
    worker_name: str,
    bindings: list[Binding],
    mode: str,
) -> dict:
    """Preview-only wrangler config: the author's config with the preview Worker name and gateway bindings."""
    if mode != "preview":
        raise ValueError(f"unknown deploy mode: {mode}")
    services = [
        {"binding": b.binding, "service": b.service, "props": {"appId": f"{slug}-dev"}} for b in bindings
    ]
    return {
        **author,
        "name": worker_name,
        "workers_dev": False,
        "preview_urls": False,
        "services": services,
    }


def write_config(api_dir: Path, config: dict) -> Path:
    path = api_dir / GENERATED_CONFIG_NAME
    path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    return path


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
    return text.replace(credentials.api_token, "***") if credentials.api_token else text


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


def render_app_config(*, slug: str, worker_name: str, bindings: list[Binding], mode: str,
                      private_host: str | None = None, public_host: str | None = None) -> dict:
    """Camel-case Cloudflare fragment that vite.config.ts merges over the author's worker config."""
    if mode == "preview":
        if private_host is not None or public_host is not None:
            raise ValueError("preview config takes no hosts")
        app_id = f"{slug}-dev"
        routing: dict = {}
    elif mode == "deploy":
        if (private_host is None) == (public_host is None):
            raise ValueError("deploy config needs exactly one of private_host or public_host")
        app_id = slug
        if private_host is not None:
            # No zone: Cloudflare resolves the zone from the host (phase 0 confirms this).
            routing = {"triggers": [{"type": "fetch", "pattern": f"{private_host}/artifacts/a/{slug}/_serverFn/*"}]}
        else:
            routing = {"domains": [public_host]}
    else:
        raise ValueError(f"unknown mode: {mode}")
    return {
        "name": worker_name,
        "workersDev": False,
        "previewUrls": False,
        "env": {
            b.binding: {"type": "worker", "worker": b.service, "props": {"appId": app_id}} for b in bindings
        },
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
    for name, binding in expected.get("env", {}).items():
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
        host = {"public_host": f"{item['subdomain']}.{public_domain()}"}
    else:
        host = {"private_host": urlsplit(private_base_url()).hostname or ""}
    catalog = load_gateways()
    bindings = [Binding(catalog[name].binding, catalog[name].service) for name in item["gateways"]]
    expected = render_app_config(slug=item["slug"], worker_name=item["worker_name"], bindings=bindings,
                                 mode="deploy", **host)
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


def deploy_app_version(item: dict, number: int, version_directory: Path, *, credentials: CloudflareCredentials) -> None:
    """Upload the version's built Worker as v<N> from its snapshot; no rebuild."""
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
            runner.run(["pnpm", "install", "--frozen-lockfile"], cwd=root, env=env, step="pnpm install")
            runner.run(["pnpm", "exec", "cf", "deploy", "--prebuilt", "--tag", f"v{number}",
                        "--message", f"{item['slug']} v{number}", "--provision=false"],
                       cwd=root, env=env, step="cf deploy")
    except (ArtifactError, OSError) as exc:
        raise DeployFailed(f"App deploy failed: {_redact(str(exc), credentials)}") from None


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
