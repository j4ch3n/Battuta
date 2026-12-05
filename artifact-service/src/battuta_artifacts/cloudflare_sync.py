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

from cloudflare import Cloudflare, CloudflareError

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
                   make_upload_client: Callable[[str], Any]) -> str:
    manifest = {path: {"hash": asset_hash(path, content), "size": len(content)} for path, content in assets.items()}
    session = client.workers.scripts.assets.upload.create(WORKER_NAME, account_id=settings.account_id, manifest=manifest)
    contents = {asset_hash(path, content): content for path, content in assets.items()}
    # Bucket uploads authenticate with the session JWT, not the account API token.
    upload = make_upload_client(session.jwt)
    completion = session.jwt
    for bucket in session.buckets or []:
        response = upload.workers.assets.upload.create(
            account_id=settings.account_id, base64=True,
            body={digest: base64.b64encode(contents[digest]).decode() for digest in bucket})
        completion = response.jwt
    return completion


def _reconcile_domains(client: Any, settings: Settings, zone_id: str | None, wanted: set[str]) -> None:
    own = [d for d in client.workers.domains.list(account_id=settings.account_id) if d.service == WORKER_NAME]
    attached = {d.hostname for d in own}
    for host in sorted(wanted - attached):
        client.workers.domains.update(account_id=settings.account_id, hostname=host, service=WORKER_NAME, zone_id=zone_id)
    for d in own:
        if d.hostname not in wanted:
            client.workers.domains.delete(d.id, account_id=settings.account_id)


def _sync(store: Registry, settings: Settings, client: Any, make_upload_client: Callable[[str], Any]) -> list[str]:
    items = store.public_artifacts()
    if not items:
        _reconcile_domains(client, settings, None, set())
        return []
    zone_id = _zone_id(client, settings)
    wanted = _wanted_hosts(items, settings.domain)
    for host in sorted(wanted):
        if host_taken(client, settings, host):
            raise _failed(f"DNS record for {host} is not owned by the public Worker")
    completion = _upload_assets(client, settings, build_assets(items, settings.rum_token), make_upload_client)
    client.workers.scripts.update(
        WORKER_NAME, account_id=settings.account_id,
        metadata={
            "main_module": "worker.js",
            "compatibility_date": COMPATIBILITY_DATE,
            "assets": {"jwt": completion},
            "bindings": [{"type": "assets", "name": "ASSETS"},
                         {"type": "plain_text", "name": "DOMAIN", "text": settings.domain}],
        },
        files=[("worker.js", WORKER_SOURCE.read_bytes(), "application/javascript+module")])
    client.workers.scripts.subdomain.create(WORKER_NAME, account_id=settings.account_id, enabled=False)
    _reconcile_domains(client, settings, zone_id, wanted)
    return sorted(wanted)


@contextmanager
def _locked(path: Path) -> Iterator[None]:
    with open(path, "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _reason(exc: Exception) -> str:
    status = getattr(exc, "status_code", None)
    return f"{type(exc).__name__} (HTTP {status})" if status else type(exc).__name__


def sync_public(store: Registry, settings: Settings, client: Any,
                make_upload_client: Callable[[str], Any] = lambda jwt: Cloudflare(api_token=jwt)) -> list[str]:
    """Returns the public hostnames. Error text carries the exception type only, never its message."""
    try:
        with _locked(store.path.parent / LOCK_NAME):
            return _sync(store, settings, client, make_upload_client)
    except (CloudflareError, OSError) as exc:
        raise _failed(_reason(exc)) from None
