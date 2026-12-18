import base64
import hashlib
import threading
from types import SimpleNamespace

import cloudflare
import httpx
import pytest

from battuta_artifacts import cloudflare_sync
from battuta_artifacts.cloudflare_sync import (
    WORKER_NAME,
    Settings,
    asset_hash,
    host_taken,
    settings_from_env,
    sync_public,
)
from battuta_artifacts.public import build_assets
from battuta_artifacts.registry import Registry, PublicSyncFailed, migrate

PAGE = "<html><body><p>hi</p></body></html>"
RUM = "rum-token-value"
API = "api-token-value"
JWT = "session-jwt"
COMPLETION = "completion-jwt"
SETTINGS = Settings(domain="example.test", rum_token=RUM, account_id="acct", api_token=API)


class FakeCloudflare:
    """Records each SDK call by its attribute path and answers from canned state."""

    def __init__(self, *, records=(), domains=(), buckets=(), session_jwt=JWT, completion_jwt=COMPLETION,
                 fail_on=None, before=None):
        self.calls = []
        self.records = list(records)
        self.domains = list(domains)
        self.buckets = list(buckets)
        self.session_jwt = session_jwt
        self.completion_jwt = completion_jwt
        self.fail_on = fail_on or {}
        self.before = before or {}
        self.zones = SimpleNamespace(list=self._op("zones.list", lambda **_: [SimpleNamespace(id="zone-1")]))
        self.dns = SimpleNamespace(records=SimpleNamespace(list=self._op("dns.records.list", self._records)))
        self.workers = SimpleNamespace(
            scripts=SimpleNamespace(
                assets=SimpleNamespace(upload=SimpleNamespace(create=self._op(
                    "workers.scripts.assets.upload.create",
                    lambda *_, **__: SimpleNamespace(jwt=self.session_jwt, buckets=self.buckets)))),
                update=self._op("workers.scripts.update", lambda *_, **__: None),
                delete=self._op("workers.scripts.delete", lambda *_, **__: None),
                subdomain=SimpleNamespace(create=self._op("workers.scripts.subdomain.create", lambda *_, **__: None)),
            ),
            assets=SimpleNamespace(upload=SimpleNamespace(create=self._op(
                "workers.assets.upload.create", self._bucket_upload))),
            domains=SimpleNamespace(
                list=self._op("workers.domains.list", self._domains),
                update=self._op("workers.domains.update", lambda **_: None),
                delete=self._op("workers.domains.delete", lambda *_, **__: None),
            ),
        )

    def _op(self, name, result):
        def call(*args, **kwargs):
            self.calls.append((name, args, kwargs))
            if name in self.before:
                self.before[name]()
            if name in self.fail_on:
                raise self.fail_on[name]
            return result(*args, **kwargs)
        return call

    def _bucket_upload(self, **_):
        # Like Cloudflare: earlier buckets answer 202 without a token; only the last returns the completion JWT.
        last = len(self.named("workers.assets.upload.create")) == len(self.buckets)
        return SimpleNamespace(jwt=self.completion_jwt if last else None)

    def _records(self, *, zone_id, name=None, **_):
        return [SimpleNamespace(name=n) for n in self.records if name is None or n == name["exact"]]

    def _domains(self, *, account_id, hostname=None, **_):
        return [d for d in self.domains if hostname is None or d.hostname == hostname]

    def named(self, name):
        return [(args, kwargs) for called, args, kwargs in self.calls if called == name]


def domain(id, hostname, service=WORKER_NAME):
    return SimpleNamespace(id=id, hostname=hostname, service=service)


def publish(store, tmp_path, slug, subdomain=None):
    source = tmp_path / slug
    source.mkdir()
    (source / "index.html").write_text(PAGE)
    store.register(slug=slug, title=slug, description=slug, source_root=str(source), status="published",
                   entry_path="index.html", format="html", files={"index.html": "text/html"})
    store.set_public(slug, public=True, subdomain=subdomain)


@pytest.fixture
def store(tmp_path):
    path = tmp_path / "registry.sqlite3"
    migrate(path)
    return Registry(path)


@pytest.fixture
def public_store(store, tmp_path):
    publish(store, tmp_path, "blog-post", subdomain="blog")
    publish(store, tmp_path, "scratch", subdomain="scratch")
    return store


def upload_factory(client, jwts):
    def make(jwt):
        jwts.append(jwt)
        return client
    return make


def test_asset_hash_matches_direct_sha256_of_base64_and_extension():
    content = b"<p>hi</p>"
    expected = hashlib.sha256((base64.b64encode(content).decode() + "html").encode()).hexdigest()[:32]

    assert asset_hash("/blog/index.html", content) == expected


def test_full_sync_deploys_assets_and_reconciles_domains(public_store, tmp_path):
    items = public_store.public_artifacts()
    assets = build_assets(items, RUM)
    hashes = {asset_hash(path, content): content for path, content in assets.items()}
    client = FakeCloudflare(buckets=[list(hashes)])
    jwts = []

    hosts = sync_public(public_store, SETTINGS, client, make_upload_client=upload_factory(client, jwts))

    assert hosts == ["blog.example.test", "scratch.example.test"]
    assert client.named("zones.list")[0][1] == {"name": "example.test"}
    [(_, manifest_kwargs)] = client.named("workers.scripts.assets.upload.create")
    assert manifest_kwargs["manifest"] == {
        path: {"hash": asset_hash(path, content), "size": len(content)} for path, content in assets.items()}
    assert jwts == [JWT]
    [(_, upload_kwargs)] = client.named("workers.assets.upload.create")
    assert upload_kwargs["base64"] is True
    assert upload_kwargs["body"] == {h: base64.b64encode(c).decode() for h, c in hashes.items()}
    [(_, update_kwargs)] = client.named("workers.scripts.update")
    metadata = update_kwargs["metadata"]
    assert metadata["assets"]["jwt"] == COMPLETION
    assert metadata["bindings"] == [{"type": "assets", "name": "ASSETS"},
                                    {"type": "plain_text", "name": "DOMAIN", "text": "example.test"}]
    assert update_kwargs["files"][0][0] == "worker.js"
    assert client.named("workers.scripts.subdomain.create")[0][1] == {"account_id": "acct", "enabled": False}
    attached = {kwargs["hostname"]: kwargs["zone_id"] for _, kwargs in client.named("workers.domains.update")}
    assert attached == {"blog.example.test": "zone-1", "scratch.example.test": "zone-1"}


def test_script_assets_run_the_worker_first(public_store):
    client = FakeCloudflare()

    sync_public(public_store, SETTINGS, client, make_upload_client=upload_factory(client, []))

    [(_, update_kwargs)] = client.named("workers.scripts.update")
    assert update_kwargs["metadata"]["assets"]["config"] == {"run_worker_first": True}


def test_script_upload_keeps_workers_logs_on(public_store):
    client = FakeCloudflare()

    sync_public(public_store, SETTINGS, client, make_upload_client=upload_factory(client, []))

    [(_, update_kwargs)] = client.named("workers.scripts.update")
    assert update_kwargs["metadata"]["observability"] == {"enabled": True, "head_sampling_rate": 1}


def test_own_custom_domain_is_not_taken(public_store):
    client = FakeCloudflare(records=["blog.example.test"], domains=[domain("d1", "blog.example.test")])

    hosts = sync_public(public_store, SETTINGS, client, make_upload_client=upload_factory(client, []))

    assert "blog.example.test" in hosts
    assert client.named("workers.scripts.update")
    assert not any(kwargs["hostname"] == "blog.example.test" for _, kwargs in client.named("workers.domains.update"))


@pytest.mark.parametrize(
    ("domains", "owner", "taken"),
    [
        ([domain("d1", "sizing.example.test", "battuta-app-sizing")], "battuta-app-sizing", False),
        ([domain("d1", "sizing.example.test", "other-worker")], "battuta-app-sizing", True),
        ([], "battuta-app-sizing", True),
    ],
    ids=["owned-by-owner", "owned-by-other", "no-custom-domain"],
)
def test_host_with_a_dns_record_is_taken_unless_the_owner_claims_it(domains, owner, taken):
    client = FakeCloudflare(records=["sizing.example.test"], domains=domains)

    assert host_taken(client, SETTINGS, "sizing.example.test", owner=owner) is taken


def test_host_without_a_dns_record_is_free():
    client = FakeCloudflare(domains=[domain("d1", "sizing.example.test", "other-worker")])

    assert host_taken(client, SETTINGS, "sizing.example.test", owner="battuta-app-sizing") is False


def test_foreign_dns_record_blocks_sync_before_upload(public_store):
    client = FakeCloudflare(records=["blog.example.test"], domains=[domain("d9", "blog.example.test", "other-worker")])

    with pytest.raises(PublicSyncFailed, match="blog.example.test"):
        sync_public(public_store, SETTINGS, client, make_upload_client=upload_factory(client, []))
    assert not client.named("workers.scripts.assets.upload.create")


def test_unwanted_host_is_detached_before_assets_upload(public_store):
    client = FakeCloudflare(
        domains=[domain("old", "gone.example.test")],
        buckets=bucket_digests(public_store),
        fail_on={"workers.assets.upload.create": cloudflare.CloudflareError("upload rejected")})

    with pytest.raises(PublicSyncFailed):
        sync_public(public_store, SETTINGS, client, make_upload_client=upload_factory(client, []))

    names = [name for name, _, _ in client.calls]
    assert [args for args, _ in client.named("workers.domains.delete")] == [("old",)]
    assert names.index("workers.domains.delete") < names.index("workers.scripts.assets.upload.create")
    assert not client.named("workers.domains.update")


def test_new_hosts_are_attached_after_the_worker_script_is_uploaded(public_store):
    client = FakeCloudflare()

    sync_public(public_store, SETTINGS, client, make_upload_client=upload_factory(client, []))

    names = [name for name, _, _ in client.calls]
    assert names.index("workers.scripts.update") < names.index("workers.domains.update")


def test_empty_public_set_detaches_all_domains(store):
    client = FakeCloudflare(domains=[
        domain("d1", "blog.example.test"),
        domain("d2", "old.example.test"),
        domain("d3", "other.example.net", "other-worker"),
    ])

    hosts = sync_public(store, SETTINGS, client, make_upload_client=upload_factory(client, []))

    assert hosts == []
    assert [args for args, _ in client.named("workers.domains.delete")] == [("d1",), ("d2",)]
    assert not client.named("workers.scripts.assets.upload.create")
    names = [name for name, _, _ in client.calls]
    assert names.index("workers.domains.delete") < names.index("workers.scripts.delete")
    assert [args for args, _ in client.named("workers.scripts.delete")] == [(WORKER_NAME,)]


def test_empty_public_set_without_a_worker_succeeds(store):
    missing = cloudflare.NotFoundError(
        "worker not found", response=httpx.Response(404, request=httpx.Request("DELETE", "https://api.test")), body=None)
    client = FakeCloudflare(fail_on={"workers.scripts.delete": missing})

    assert sync_public(store, SETTINGS, client, make_upload_client=upload_factory(client, [])) == []
    assert not client.named("workers.scripts.update")


def test_stale_own_domain_is_detached_and_foreign_domain_kept(public_store):
    client = FakeCloudflare(domains=[
        domain("old", "gone.example.test"),
        domain("foreign", "other.example.net", "other-worker"),
    ])

    sync_public(public_store, SETTINGS, client, make_upload_client=upload_factory(client, []))

    assert [args for args, _ in client.named("workers.domains.delete")] == [("old",)]


def bucket_digests(store):
    assets = build_assets(store.public_artifacts(), RUM)
    return [[asset_hash(path, content) for path, content in assets.items()]]


@pytest.mark.parametrize("failing, known", [
    ("zones.list", (API, RUM)),
    ("workers.scripts.assets.upload.create", (API, RUM)),
    ("workers.assets.upload.create", (API, RUM, JWT)),
    ("workers.scripts.update", (API, RUM, JWT)),
    ("workers.domains.update", (API, RUM, JWT, COMPLETION)),
])
def test_sdk_error_is_a_sync_failure_without_secrets(public_store, failing, known):
    message = f"rejected {' and '.join(known)} for account"
    client = FakeCloudflare(buckets=bucket_digests(public_store), fail_on={failing: cloudflare.CloudflareError(message)})

    with pytest.raises(PublicSyncFailed) as raised:
        sync_public(public_store, SETTINGS, client, make_upload_client=upload_factory(client, []))

    text = str(raised.value)
    assert (raised.value.code, raised.value.exit_code) == ("PUBLIC_SYNC_FAILED", 6)
    for secret in (API, RUM, JWT, COMPLETION):
        assert secret not in text


def test_missing_session_token_stops_before_upload_client_and_further_calls(public_store):
    client = FakeCloudflare(session_jwt=None, buckets=bucket_digests(public_store))
    jwts = []

    with pytest.raises(PublicSyncFailed):
        sync_public(public_store, SETTINGS, client, make_upload_client=upload_factory(client, jwts))

    assert jwts == []
    assert not client.named("workers.assets.upload.create")
    assert not client.named("workers.scripts.update")
    assert not client.named("workers.domains.update")


def test_missing_bucket_token_stops_before_script_update(public_store):
    client = FakeCloudflare(completion_jwt=None, buckets=bucket_digests(public_store))

    with pytest.raises(PublicSyncFailed):
        sync_public(public_store, SETTINGS, client, make_upload_client=upload_factory(client, []))

    assert not client.named("workers.scripts.update")
    assert not client.named("workers.domains.update")


def test_only_the_last_bucket_carries_the_completion_token(public_store):
    digests = bucket_digests(public_store)[0]
    client = FakeCloudflare(buckets=[[digest] for digest in digests])

    sync_public(public_store, SETTINGS, client, make_upload_client=upload_factory(client, []))

    assert len(client.named("workers.assets.upload.create")) == len(digests) > 1
    [(_, update)] = client.named("workers.scripts.update")
    assert update["metadata"]["assets"]["jwt"] == COMPLETION


def test_bucket_digest_outside_manifest_is_reported(public_store):
    client = FakeCloudflare(buckets=[["not-a-digest"]])

    with pytest.raises(PublicSyncFailed):
        sync_public(public_store, SETTINGS, client, make_upload_client=upload_factory(client, []))
    assert not client.named("workers.assets.upload.create")


@pytest.mark.parametrize("name", [
    "BATTUTA_PUBLIC_ARTIFACT_BASE_URL",
    "BATTUTA_PUBLIC_ARTIFACT_RUM_TOKEN",
    "CLOUDFLARE_ACCOUNT_ID",
    "CLOUDFLARE_API_TOKEN",
])
def test_settings_from_env_names_the_missing_variable(monkeypatch, name):
    values = {
        "BATTUTA_PUBLIC_ARTIFACT_BASE_URL": "https://example.test",
        "BATTUTA_PUBLIC_ARTIFACT_RUM_TOKEN": RUM,
        "CLOUDFLARE_ACCOUNT_ID": "acct",
        "CLOUDFLARE_API_TOKEN": API,
    }
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv(name)

    with pytest.raises(PublicSyncFailed, match=name):
        settings_from_env()


def test_settings_from_env_rejects_invalid_domain_without_echoing_it(monkeypatch):
    monkeypatch.setenv("BATTUTA_PUBLIC_ARTIFACT_BASE_URL", "http://leaky.example.test/path")
    monkeypatch.setenv("BATTUTA_PUBLIC_ARTIFACT_RUM_TOKEN", RUM)
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "acct")
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", API)

    with pytest.raises(PublicSyncFailed) as raised:
        settings_from_env()

    assert "BATTUTA_PUBLIC_ARTIFACT_BASE_URL" in str(raised.value)
    assert "leaky" not in str(raised.value)


def test_second_sync_waits_for_the_lock(store):
    first_started, release, second_started = threading.Event(), threading.Event(), threading.Event()

    def hold():
        first_started.set()
        release.wait(5)

    first = FakeCloudflare(before={"workers.domains.list": hold})
    second = FakeCloudflare(before={"workers.domains.list": second_started.set})
    threads = [threading.Thread(target=sync_public, args=(store, SETTINGS, client, upload_factory(client, [])))
               for client in (first, second)]

    threads[0].start()
    assert first_started.wait(5)
    threads[1].start()
    assert not second_started.wait(0.3)
    release.set()
    for thread in threads:
        thread.join(5)

    assert second_started.is_set()
