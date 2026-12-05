"""Deploys every public artifact to one Cloudflare Worker with static assets and reconciles its custom domains."""

from __future__ import annotations

import base64
import fcntl
import hashlib
import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from cloudflare import Cloudflare, CloudflareError, NotFoundError

from .config import public_domain
from .public import build_assets
from .registry import SHARED_HOST, PublicSyncFailed, Registry

WORKER_NAME = "battuta-public-artifacts"
WORKER_SOURCE = Path(__file__).parent / "worker" / "worker.js"
COMPATIBILITY_DATE = "2026-12-01"
LOCK_NAME = "public-sync.lock"


@dataclass
class Settings:
    domain: str
    rum_token: str = field(repr=False)
    account_id: str
    api_token: str = field(repr=False)


def _failed(reason: str) -> PublicSyncFailed:
    return PublicSyncFailed(f"Public sync failed: {reason}. Run battuta-artifact sync-public to retry.")


def _env(name: str) -> str:
    value = os.environ.get(name, "")
    if not value:
        raise _failed(f"{name} is not set")
    return value


def settings_from_env() -> Settings:
    try:
        domain = public_domain()
    except ValueError as exc:
        raise _failed(str(exc)) from None
    return Settings(domain=domain, rum_token=_env("BATTUTA_PUBLIC_ARTIFACT_RUM_TOKEN"),
                    account_id=_env("CLOUDFLARE_ACCOUNT_ID"), api_token=_env("CLOUDFLARE_API_TOKEN"))


def asset_hash(path: str, content: bytes) -> str:
    """Direct Upload hash: sha256 of the base64 body plus the extension, first 32 hex chars."""
    encoded = base64.b64encode(content).decode()
    return hashlib.sha256((encoded + PurePosixPath(path).suffix[1:]).encode()).hexdigest()[:32]


class _Run:
    """One sync attempt: names the failing step and redacts every secret seen so far."""

    def __init__(self, settings: Settings):
        self.secrets = [settings.api_token, settings.rum_token]

    def redact(self, text: str) -> str:
        for secret in self.secrets:
            if secret:
                text = text.replace(secret, "***")
        return text

    def failure(self, step: str, exc: Exception) -> PublicSyncFailed:
        return _failed(f"{step} failed ({type(exc).__name__}): {self.redact(str(exc))}")

    @contextmanager
    def step(self, name: str) -> Iterator[None]:
        try:
            yield
        except (CloudflareError, OSError) as exc:
            raise self.failure(name, exc) from None

    def token(self, value: str | None) -> str:
        if not value:
            raise _failed("Cloudflare returned no asset upload token")
        self.secrets.append(value)
        return value


def _zone_id(client: Any, settings: Settings) -> str:
    for zone in client.zones.list(name=settings.domain):
        return zone.id
    raise _failed(f"no Cloudflare zone for {settings.domain}")


def host_taken(client: Any, settings: Settings, host: str) -> bool:
    """A DNS record that this Worker's custom domain does not own blocks the host."""
    zone_id = _zone_id(client, settings)
    if not list(client.dns.records.list(zone_id=zone_id, name={"exact": host})):
        return False
    owned = [d for d in client.workers.domains.list(account_id=settings.account_id, hostname=host)
             if d.service == WORKER_NAME]
    return not owned


def _wanted_hosts(items: list[dict], domain: str) -> set[str]:
    hosts = {f"{item['subdomain']}.{domain}" for item in items if item["subdomain"]}
    if any(not item["subdomain"] for item in items):
        hosts.add(f"{SHARED_HOST}.{domain}")
    return hosts


def _upload_assets(client: Any, settings: Settings, assets: dict[str, bytes],
                   make_upload_client: Callable[[str], Any], run: _Run) -> str:
    manifest = {path: {"hash": asset_hash(path, content), "size": len(content)} for path, content in assets.items()}
    with run.step("asset upload session"):
        session = client.workers.scripts.assets.upload.create(WORKER_NAME, account_id=settings.account_id,
                                                              manifest=manifest)
    session_jwt = run.token(getattr(session, "jwt", None))
    contents = {asset_hash(path, content): content for path, content in assets.items()}
    # Bucket uploads authenticate with the session JWT, not the account API token.
    upload = make_upload_client(session_jwt)
    buckets = getattr(session, "buckets", None) or []
    # With nothing to upload the session token completes the upload; otherwise only the last
    # bucket's response (HTTP 201) carries the completion token, earlier ones (202) carry none.
    completion = None if buckets else session_jwt
    for bucket in buckets:
        if any(digest not in contents for digest in bucket):
            raise _failed("asset upload session returned a digest that is not in the manifest")
        with run.step("asset upload"):
            response = upload.workers.assets.upload.create(
                account_id=settings.account_id, base64=True,
                body={digest: base64.b64encode(contents[digest]).decode() for digest in bucket})
        completion = getattr(response, "jwt", None) or completion
    return run.token(completion)


def _detach_unwanted(client: Any, settings: Settings, wanted: set[str], run: _Run) -> set[str]:
    """Runs before any asset upload, so a withdrawn host stops serving even if the upload fails."""
    with run.step("custom domain list"):
        own = [d for d in client.workers.domains.list(account_id=settings.account_id) if d.service == WORKER_NAME]
    for d in own:
        if d.hostname not in wanted:
            with run.step("custom domain detach"):
                client.workers.domains.delete(d.id, account_id=settings.account_id)
    return {d.hostname for d in own if d.hostname in wanted}


def _attach_missing(client: Any, settings: Settings, zone_id: str | None, missing: set[str], run: _Run) -> None:
    for host in sorted(missing):
        with run.step("custom domain attach"):
            client.workers.domains.update(account_id=settings.account_id, hostname=host, service=WORKER_NAME,
                                          zone_id=zone_id)


def _sync(store: Registry, settings: Settings, client: Any, make_upload_client: Callable[[str], Any],
          run: _Run) -> list[str]:
    items = store.public_artifacts()
    if not items:
        _detach_unwanted(client, settings, set(), run)
        # Nothing public: remove the Worker with its files; the next public publish recreates it.
        with run.step("worker delete"):
            try:
                client.workers.scripts.delete(WORKER_NAME, account_id=settings.account_id)
            except NotFoundError:
                pass
        return []
    with run.step("zone lookup"):
        zone_id = _zone_id(client, settings)
    wanted = _wanted_hosts(items, settings.domain)
    for host in sorted(wanted):
        with run.step(f"DNS check for {host}"):
            taken = host_taken(client, settings, host)
        if taken:
            raise _failed(f"DNS record for {host} is not owned by the public Worker")
    with run.step("reading public files"):
        assets = build_assets(items, settings.rum_token)
    with run.step("reading worker source"):
        source = WORKER_SOURCE.read_bytes()
    attached = _detach_unwanted(client, settings, wanted, run)
    completion = _upload_assets(client, settings, assets, make_upload_client, run)
    with run.step("worker script upload"):
        client.workers.scripts.update(
            WORKER_NAME, account_id=settings.account_id,
            metadata={
                "main_module": "worker.js",
                "compatibility_date": COMPATIBILITY_DATE,
                "assets": {"jwt": completion, "config": {"run_worker_first": True}},
                "bindings": [{"type": "assets", "name": "ASSETS"},
                             {"type": "plain_text", "name": "DOMAIN", "text": settings.domain}],
                # Sent on every deploy: the upload replaces the Worker's settings, so a dashboard toggle would not last.
                "observability": {"enabled": True, "head_sampling_rate": 1},
            },
            files=[("worker.js", source, "application/javascript+module")])
    with run.step("workers.dev disable"):
        client.workers.scripts.subdomain.create(WORKER_NAME, account_id=settings.account_id, enabled=False)
    _attach_missing(client, settings, zone_id, wanted - attached, run)
    return sorted(wanted)


@contextmanager
def _locked(path: Path) -> Iterator[None]:
    with open(path, "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def sync_public(store: Registry, settings: Settings, client: Any,
                make_upload_client: Callable[[str], Any] = lambda jwt: Cloudflare(api_token=jwt)) -> list[str]:
    """Returns the public hostnames. Failures name the step and the SDK/OS message, with secrets redacted."""
    run = _Run(settings)
    try:
        with _locked(store.path.parent / LOCK_NAME):
            return _sync(store, settings, client, make_upload_client, run)
    except (CloudflareError, OSError) as exc:
        raise run.failure("public sync", exc) from None
