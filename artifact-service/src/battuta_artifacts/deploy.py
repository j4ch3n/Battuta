"""Generated Wrangler config for app backends. Pure functions: no subprocess, no network."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from cloudflare import CloudflareError, NotFoundError

from . import runner
from .gateways import load_gateways
from .registry import ArtifactError, CloudCleanupFailed, DeployFailed

FORBIDDEN_KEYS = ("name", "routes", "route", "services", "workers_dev", "preview_urls", "account_id", "custom_domain")
GENERATED_CONFIG_NAME = ".wrangler-battuta.jsonc"
BACKEND_REQUIRED = ("api/package.json", "api/pnpm-lock.yaml", "api/wrangler.jsonc")
BACKEND_SKIPPED_DIRS = ("node_modules", ".wrangler", "dist")
CLOUDFLARE_CREDENTIAL_VARS = ("CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID")
MODES = ("deploy", "preview")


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


def route_pattern(private_base_url: str, slug: str) -> str:
    try:
        host = urlsplit(private_base_url).hostname
    except ValueError as exc:
        raise ArtifactError("private artifact base URL is not a valid URL") from exc
    if not host:
        raise ArtifactError("private artifact base URL must include a hostname")
    return f"{host}/artifacts/a/{slug}/api/*"


def render_config(
    author: dict,
    *,
    slug: str,
    worker_name: str,
    bindings: list[Binding],
    mode: str,
    private_base_url: str | None = None,
) -> dict:
    if mode not in MODES:
        raise ValueError(f"unknown deploy mode: {mode}")
    if mode == "deploy":
        if not private_base_url:
            raise ArtifactError("deploy requires the private artifact base URL")
        app_id = slug
        injected = {"routes": [route_pattern(private_base_url, slug)]}
    else:
        app_id = f"{slug}-dev"
        injected = {}
    services = [
        {"binding": b.binding, "service": b.service, "props": {"appId": app_id}} for b in bindings
    ]
    return {
        **author,
        **injected,
        "name": worker_name,
        "workers_dev": False,
        "preview_urls": False,
        "services": services,
    }


def write_config(api_dir: Path, config: dict) -> Path:
    path = api_dir / GENERATED_CONFIG_NAME
    path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    return path


def _backend_skipped(part: str) -> bool:
    return part.startswith(".") or part in BACKEND_SKIPPED_DIRS


def collect_backend_sources(source_root: Path) -> dict[str, str]:
    """Regular files under <source_root>/api as source path -> stored path, both `api/<rel>`; links and hidden paths skipped."""
    api = source_root / "api"
    if api.is_symlink() or not api.is_dir():
        raise ArtifactError("Private-app backend directory api/ is missing.")
    sources: dict[str, str] = {}
    for dirpath, dirnames, filenames in os.walk(api):
        base = Path(dirpath)
        dirnames[:] = sorted(name for name in dirnames
                             if not _backend_skipped(name) and not (base / name).is_symlink())
        for name in sorted(filenames):
            full = base / name
            if _backend_skipped(name) or full.is_symlink() or not full.is_file():
                continue
            stored = f"api/{full.relative_to(api).as_posix()}"
            sources[stored] = stored
    missing = [path for path in BACKEND_REQUIRED if path not in sources]
    if missing:
        raise ArtifactError(f"Private-app backend is missing: {', '.join(missing)}")
    return sources


@contextmanager
def workdir(version_directory: Path):
    """A writable copy of the snapshot's api/ tree; snapshot files are read-only, so modes are not copied."""
    with tempfile.TemporaryDirectory(prefix="battuta-deploy-") as tmp:
        target = Path(tmp) / "api"
        shutil.copytree(version_directory / "api", target, copy_function=shutil.copyfile)
        yield target


def _build_env() -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if key not in CLOUDFLARE_CREDENTIAL_VARS}
    env["WRANGLER_SEND_METRICS"] = "false"
    return env


def verify_build(item: dict, version_directory: Path) -> None:
    """Check the snapshot's backend without credentials: install, typecheck, test, then a preview-mode dry run."""
    env = _build_env()
    with workdir(version_directory) as api:
        runner.run(["pnpm", "install", "--frozen-lockfile"], cwd=api, env=env, step="pnpm install")
        runner.run(["pnpm", "run", "typecheck"], cwd=api, env=env, step="typecheck")
        runner.run(["pnpm", "run", "test"], cwd=api, env=env, step="backend tests")
        catalog = load_gateways()
        bindings = [Binding(catalog[name].binding, catalog[name].service) for name in item["gateways"]]
        config = render_config(load_author_config(api / "wrangler.jsonc"), slug=item["slug"],
                               worker_name=item["worker_name"], bindings=bindings, mode="preview")
        config_path = write_config(api, config)
        runner.run(["pnpm", "exec", "wrangler", "deploy", "--dry-run", "-c", str(config_path)], cwd=api, env=env,
                   step="wrangler dry run")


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


def deploy_version(item: dict, version_number: int, version_directory: Path, *, private_base_url: str,
                   credentials: CloudflareCredentials) -> None:
    """Upload the snapshot's backend as a Worker version tagged v<N>; Cloudflare keeps the tag for rollback."""
    env = _cloud_env(credentials)
    try:
        with workdir(version_directory) as api:
            runner.run(["pnpm", "install", "--frozen-lockfile"], cwd=api, env=env, step="pnpm install")
            catalog = load_gateways()
            bindings = [Binding(catalog[name].binding, catalog[name].service) for name in item["gateways"]]
            config = render_config(load_author_config(api / "wrangler.jsonc"), slug=item["slug"],
                                   worker_name=item["worker_name"], bindings=bindings, mode="deploy",
                                   private_base_url=private_base_url)
            config_path = write_config(api, config)
            runner.run(["pnpm", "exec", "wrangler", "deploy", "-c", str(config_path), "--tag", f"v{version_number}",
                        "--message", f"{item['slug']} v{version_number}"], cwd=api, env=env, step="wrangler deploy")
    except (ArtifactError, OSError) as exc:
        raise DeployFailed(f"Private app deploy failed: {_redact(str(exc), credentials)}") from None


def activate_version(item: dict, version_number: int, version_directory: Path, *,
                     credentials: CloudflareCredentials) -> None:
    """Send 100% of traffic to the tagged Worker version v<N> that an earlier deploy uploaded."""
    env = _cloud_env(credentials)
    try:
        with workdir(version_directory) as api:
            runner.run(["pnpm", "install", "--frozen-lockfile"], cwd=api, env=env, step="pnpm install")
            runner.run(["pnpm", "exec", "wrangler", "versions", "deploy", "--version-tag", f"v{version_number}@100%",
                        "--name", item["worker_name"], "--yes"], cwd=api, env=env, step="wrangler versions deploy")
    except (ArtifactError, OSError) as exc:
        raise DeployFailed(
            f"Private app version v{version_number} could not be activated; rebuild and publish instead. "
            f"{_redact(str(exc), credentials)}") from None


def _zone_for_host(client, host: str):
    """The zone whose name is the longest suffix of the host."""
    matches = [zone for zone in client.zones.list()
               if host == zone.name or host.endswith("." + zone.name)]
    if not matches:
        return None
    return max(matches, key=lambda zone: len(zone.name))


def teardown(item: dict, *, private_base_url: str, credentials: CloudflareCredentials, client) -> None:
    """Remove the app's routes in the host's zone, then its Worker script; a missing script is already gone."""
    host = urlsplit(private_base_url).hostname or ""
    try:
        zone = _zone_for_host(client, host)
        if zone is None:
            raise CloudCleanupFailed(f"Private app cleanup failed: no Cloudflare zone for {host}")
        for route in list(client.workers.routes.list(zone_id=zone.id)):
            if route.script == item["worker_name"]:
                client.workers.routes.delete(route.id, zone_id=zone.id)
        try:
            client.workers.scripts.delete(item["worker_name"], account_id=credentials.account_id)
        except NotFoundError:
            pass
    except (CloudflareError, OSError) as exc:
        raise CloudCleanupFailed(
            f"Private app cleanup failed ({type(exc).__name__}): {_redact(str(exc), credentials)}") from None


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
