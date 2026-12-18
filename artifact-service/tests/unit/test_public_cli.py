import json
import shutil
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from battuta_artifacts import cli as cli_module
from battuta_artifacts.cloudflare_sync import WORKER_NAME
from battuta_artifacts.cli import main
from battuta_artifacts.models import assemble_files
from battuta_artifacts.registry import Registry, migrate, version_root

PROJECT = "site"
CLOUDFLARE = {"CLOUDFLARE_ACCOUNT_ID": "account-test", "CLOUDFLARE_API_TOKEN": "token-test",
              "BATTUTA_PUBLIC_ARTIFACT_RUM_TOKEN": "rum-test"}
NO_CLOUDFLARE = {name: None for name in CLOUDFLARE}


class FakeCloudflare:
    """In-memory stand-in for the Cloudflare SDK calls that sync and host checks make."""

    def __init__(self):
        self.records = set()  # hostnames with a DNS record
        self.attached = {}  # hostname -> service
        self.deploys = 0
        self.zones = SimpleNamespace(list=lambda name: [SimpleNamespace(id="zone-test")])
        self.dns = SimpleNamespace(records=SimpleNamespace(list=self._dns_records))
        self.workers = SimpleNamespace(
            scripts=SimpleNamespace(
                assets=SimpleNamespace(upload=SimpleNamespace(
                    create=lambda *args, **kwargs: SimpleNamespace(jwt="session-jwt", buckets=[]))),
                update=self._deploy,
                delete=lambda *args, **kwargs: None,
                subdomain=SimpleNamespace(create=lambda *args, **kwargs: None)),
            domains=SimpleNamespace(list=self._domains, update=self._attach, delete=self._detach))

    def _dns_records(self, *, zone_id, name=None):
        return [SimpleNamespace(name=name["exact"])] if name["exact"] in self.records else []

    def _domains(self, *, account_id, hostname=None):
        return [SimpleNamespace(id=host, hostname=host, service=service)
                for host, service in self.attached.items() if hostname in (None, host)]

    def _attach(self, *, account_id, hostname, service, zone_id):
        self.attached[hostname] = service

    def _detach(self, domain_id, *, account_id):
        del self.attached[domain_id]

    def _deploy(self, *args, **kwargs):
        self.deploys += 1

    def worker_hosts(self):
        return sorted(host for host, service in self.attached.items() if service == WORKER_NAME)


@pytest.fixture
def site(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    monkeypatch.setattr("battuta_artifacts.files.allowed_link_root", lambda project: None)  # No project checkout.
    source = root / "source"
    source.mkdir()
    (source / "index.html").write_text("<html><body>page</body></html>")
    (root / "broken").mkdir()
    (root / "broken" / "index.html").write_text("<html>no body end</html>")
    (source / "notes.md").write_text("# Notes")
    db = root / "registry.sqlite3"
    migrate(db)
    store = Registry(db)
    fake = FakeCloudflare()
    made = []

    def factory(settings):
        made.append(settings)
        return fake

    monkeypatch.setattr(cli_module, "cloudflare_client", factory)
    base_env = {"BATTUTA_ARTIFACT_DB": str(db), "BATTUTA_PRIVATE_ARTIFACT_BASE_URL": "https://artifacts.example.test/artifacts",
                "BATTUTA_PUBLIC_ARTIFACT_BASE_URL": "https://example.test", **CLOUDFLARE}

    def add(name, entry="index.html", status="published", directory=source):
        store.register(slug=name, title=name, description=name, status=status, project=PROJECT, name=name,
                       **assemble_files(directory, entry, ()))

    def new_draft(name):
        current = store.get(name)
        store.add_version(name, source_root=current["source_root"], entry_path=current["entry_path"],
                          format=current["format"], files=current["files"], status="draft")

    def run(*args, env=None):
        return CliRunner(env={**base_env, **(env or {})}).invoke(main, args)

    return SimpleNamespace(store=store, fake=fake, made=made, add=add, new_draft=new_draft, run=run, source=source,
                           db=db)


def publish_args(name, *extra):
    return ("publish", "--project", PROJECT, "--artifact", name, *extra)


def test_public_publish_refuses_markdown_before_touching_registry_or_cloudflare(site):
    site.add("notes", entry="notes.md", status="draft")
    before = site.store.get("notes")

    result = site.run(*publish_args("notes", "--public", "--subdomain", "blog"), env=NO_CLOUDFLARE)

    assert result.exit_code == 2, result.output
    after = site.store.get("notes")
    assert (after["is_public"], after["revision"], after["status"]) == (0, before["revision"], "draft")
    assert site.made == []


def test_failing_public_check_leaves_registry_unchanged(site):
    site.add("broken", status="draft", directory=site.source.parent / "broken")
    before = site.store.get("broken")

    result = site.run(*publish_args("broken", "--public", "--subdomain", "blog"))

    assert result.exit_code == 2, result.output
    after = site.store.get("broken")
    assert (after["is_public"], after["subdomain"], after["revision"], after["status"]) == (
        0, None, before["revision"], "draft")
    assert site.made == []


def test_version_checked_before_publish_is_the_one_published(site, monkeypatch):
    site.add("draft", status="draft")
    real_check = cli_module.check_publishable

    def check_then_race(version):
        real_check(version)
        site.new_draft("draft")  # A concurrent build lands between the check and the publish.

    monkeypatch.setattr(cli_module, "check_publishable", check_then_race)

    result = site.run(*publish_args("draft", "--public", "--subdomain", "blog"), "--json")

    assert result.exit_code == 4, result.output
    assert json.loads(result.output)["error"]["code"] == "CONFLICT"
    item = site.store.get("draft")
    assert (item["is_public"], item["served_version"], item["latest_version"]) == (0, None, 2)


def test_taken_subdomain_is_refused_before_publishing(site):
    site.add("draft", status="draft")
    site.fake.records.add("blog.example.test")

    result = site.run(*publish_args("draft", "--public", "--subdomain", "blog"), "--json")

    assert result.exit_code == 4, result.output
    assert json.loads(result.output)["error"]["code"] == "CONFLICT"
    item = site.store.get("draft")
    assert (item["is_public"], item["status"]) == (0, "draft")
    assert site.fake.worker_hosts() == []


def test_subdomain_held_by_another_artifact_refuses_before_any_write(site):
    site.add("holder")
    site.add("draft", status="draft")
    assert site.run(*publish_args("holder", "--public", "--subdomain", "blog")).exit_code == 0
    before = site.store.get("draft")

    result = site.run(*publish_args("draft", "--public", "--subdomain", "blog"), "--json")

    assert result.exit_code == 4, result.output
    assert json.loads(result.output)["error"]["code"] == "CONFLICT"
    after = site.store.get("draft")
    assert (after["status"], after["is_public"], after["revision"]) == ("draft", 0, before["revision"])


def test_publish_by_slug_reaches_the_markdown_refusal(site, monkeypatch):
    site.store.register(slug="notes", title="notes", description="notes", source_root=str(site.source), status="draft",
                        entry_path="notes.md", format="markdown", files={"notes.md": "text/markdown"})
    before = site.store.get("notes")
    checked = []
    real_check = cli_module.check_publishable

    def spy(version):
        checked.append(version)
        real_check(version)

    monkeypatch.setattr(cli_module, "check_publishable", spy)

    result = site.run("publish", "--slug", "notes", "--public", "--subdomain", "blog", "--json", env=NO_CLOUDFLARE)

    assert len(checked) == 1
    assert result.exit_code == 2, result.output
    assert json.loads(result.output)["error"]["code"] == "INVALID_INPUT"
    after = site.store.get("notes")
    assert (after["is_public"], after["revision"]) == (0, before["revision"])
    assert site.made == []


def test_public_publish_serves_subdomain_and_reports_public_url(site):
    site.add("demo")

    result = site.run(*publish_args("demo", "--public", "--subdomain", "blog"), "--json")

    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["artifact"]["public_url"] == "https://blog.example.test/"
    assert site.fake.worker_hosts() == ["blog.example.test"]
    human = site.run(*publish_args("demo", "--public", "--subdomain", "blog"))
    assert "https://blog.example.test/" in human.output


def test_public_publish_without_subdomain_is_refused_before_any_change(site):
    site.add("demo")
    before = site.store.get("demo")

    result = site.run(*publish_args("demo", "--public"))

    assert result.exit_code == 2, result.output
    after = site.store.get("demo")
    assert (after["is_public"], after["subdomain"], after["revision"]) == (0, None, before["revision"])
    assert site.made == []


def test_public_is_sticky_across_publish_and_rollback(site):
    site.add("demo")
    assert site.run(*publish_args("demo", "--public", "--subdomain", "blog")).exit_code == 0
    deploys = site.fake.deploys
    site.new_draft("demo")

    published = site.run(*publish_args("demo"), "--json")
    assert published.exit_code == 0, published.output
    assert json.loads(published.output)["artifact"]["public_url"] == "https://blog.example.test/"
    assert site.fake.deploys == deploys + 1

    rolled_back = site.run("rollback", "--project", PROJECT, "--artifact", "demo", "--to", "1")
    assert rolled_back.exit_code == 0, rolled_back.output
    assert site.fake.deploys == deploys + 2
    assert site.store.get("demo")["served_version"] == 1


def test_private_withdraws_public_url_and_detaches_domain(site):
    site.add("demo")
    assert site.run(*publish_args("demo", "--public", "--subdomain", "blog")).exit_code == 0

    result = site.run(*publish_args("demo", "--private"), "--json")

    assert result.exit_code == 0, result.output
    assert "public_url" not in json.loads(result.output)["artifact"]
    item = site.store.get("demo")
    assert (item["is_public"], item["subdomain"]) == (0, None)
    assert site.fake.worker_hosts() == []


def test_private_operations_never_read_cloudflare_settings(site):
    site.add("demo", status="draft")

    assert site.run(*publish_args("demo"), env=NO_CLOUDFLARE).exit_code == 0
    assert site.run("deregister", "demo", env=NO_CLOUDFLARE).exit_code == 0
    assert site.made == []


def test_deregister_public_removes_registration_and_domain(site):
    site.add("demo")
    assert site.run(*publish_args("demo", "--public", "--subdomain", "blog")).exit_code == 0

    result = site.run("deregister", "demo")

    assert result.exit_code == 0, result.output
    assert site.store.list() == []
    assert site.fake.worker_hosts() == []


def test_deregister_public_without_credentials_is_refused_before_removal(site):
    site.add("demo")
    assert site.run(*publish_args("demo", "--public", "--subdomain", "blog")).exit_code == 0

    result = site.run("deregister", "demo", "--json", env=NO_CLOUDFLARE)

    assert result.exit_code == 6, result.output
    assert json.loads(result.output)["error"]["code"] == "PUBLIC_SYNC_FAILED"
    assert site.store.get("demo")["is_public"] == 1


@pytest.mark.parametrize("command", [("deregister", "demo"), ("deregister-project", PROJECT)],
                         ids=["deregister", "deregister-project"])
def test_sync_failure_after_deregister_keeps_cleanup_warning(site, monkeypatch, command):
    registry_for = SimpleNamespace(load=lambda name: SimpleNamespace(root=site.source))
    monkeypatch.setattr("battuta_project.registry.ProjectRegistry", lambda: registry_for)
    site.add("demo")
    assert site.run(*publish_args("demo", "--public", "--subdomain", "blog")).exit_code == 0
    # A version directory replaced by a symlink is reported as a failed copy removal.
    scope = version_root(site.db) / site.store.get("demo")["id"]
    shutil.rmtree(scope)
    scope.symlink_to(site.source)

    def unreachable(**kwargs):
        raise OSError("connection reset")

    site.fake.workers.domains.list = unreachable  # Credentials are present; the sync fails after the commit.

    result = site.run(*command, "--json")

    assert result.exit_code == 6, result.output
    error = json.loads(result.output)["error"]
    assert error["code"] == "PUBLIC_SYNC_FAILED"
    assert str(scope) in error["message"]


def test_deregister_project_resyncs_when_public_artifacts_are_removed(site, monkeypatch):
    registry_for = SimpleNamespace(load=lambda name: SimpleNamespace(root=site.source))
    monkeypatch.setattr("battuta_project.registry.ProjectRegistry", lambda: registry_for)
    site.add("demo")
    assert site.run(*publish_args("demo", "--public", "--subdomain", "blog")).exit_code == 0

    result = site.run("deregister-project", PROJECT)

    assert result.exit_code == 0, result.output
    assert site.store.list() == []
    assert site.fake.worker_hosts() == []


def test_deregister_project_public_without_credentials_is_refused_before_removal(site, monkeypatch):
    registry_for = SimpleNamespace(load=lambda name: SimpleNamespace(root=site.source))
    monkeypatch.setattr("battuta_project.registry.ProjectRegistry", lambda: registry_for)
    site.add("demo")
    assert site.run(*publish_args("demo", "--public", "--subdomain", "blog")).exit_code == 0

    result = site.run("deregister-project", PROJECT, "--json", env=NO_CLOUDFLARE)

    assert result.exit_code == 6, result.output
    assert json.loads(result.output)["error"]["code"] == "PUBLIC_SYNC_FAILED"
    assert site.store.get("demo")["is_public"] == 1


@pytest.mark.parametrize("extra", [("--subdomain", "blog"), ("--public", "--private")],
                         ids=["subdomain-without-public", "public-and-private"])
def test_invalid_visibility_flags_are_usage_errors(site, extra):
    site.add("demo")

    result = site.run(*publish_args("demo", *extra))

    assert result.exit_code == 2, result.output
    assert site.store.get("demo")["is_public"] == 0
    assert site.made == []


def test_invalid_subdomain_is_refused_before_any_cloudflare_call(site):
    site.add("demo")

    result = site.run(*publish_args("demo", "--public", "--subdomain", "Bad-Name"), "--json")

    assert result.exit_code == 2, result.output
    assert site.made == []
    assert site.store.get("demo")["is_public"] == 0


def test_host_check_failure_names_the_step_without_secrets(site):
    site.add("demo")

    def unreachable(**kwargs):
        raise OSError("connection reset")

    site.fake.dns.records.list = unreachable

    result = site.run(*publish_args("demo", "--public", "--subdomain", "blog"), "--json")

    assert result.exit_code == 6, result.output
    message = json.loads(result.output)["error"]["message"]
    assert "token-test" not in message
    assert site.store.get("demo")["is_public"] == 0


def test_sync_public_reports_hostnames(site):
    site.add("blog-post")
    site.add("scratch")
    assert site.run(*publish_args("blog-post", "--public", "--subdomain", "blog")).exit_code == 0
    assert site.run(*publish_args("scratch", "--public", "--subdomain", "news")).exit_code == 0

    result = site.run("sync-public", "--json")

    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["hosts"] == ["blog.example.test", "news.example.test"]
    human = site.run("sync-public")
    assert "blog.example.test" in human.output


@pytest.mark.parametrize(("kind", "is_public", "expected"), [
    ("app", True, {"url": "https://blog.example.test/", "public_url": "https://blog.example.test/"}),
    ("app", False, {"url": "https://private.example.test/artifacts/a/demo/", "local_url": "http://127.0.0.1:8000/artifacts/a/demo/"}),
    ("static", True, {"url": "https://private.example.test/artifacts/a/demo/", "public_url": "https://blog.example.test/"}),
    ("static", False, {"url": "https://private.example.test/artifacts/a/demo/", "local_url": "http://127.0.0.1:8000/artifacts/a/demo/"}),
], ids=["public-app", "private-app", "public-static", "private-static"])
def test_presented_links_follow_visibility_and_kind(monkeypatch, kind, is_public, expected):
    monkeypatch.setenv("BATTUTA_PRIVATE_ARTIFACT_BASE_URL", "https://private.example.test/artifacts")
    monkeypatch.setenv("BATTUTA_PUBLIC_ARTIFACT_BASE_URL", "https://example.test")
    item = {"slug": "demo", "status": "published", "kind": kind, "is_public": is_public, "subdomain": "blog"}

    presented = cli_module.presented(item)

    assert {key: presented[key] for key in expected} == expected
    if kind == "app" and is_public:
        assert "local_url" not in presented
