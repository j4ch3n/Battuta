import json
import shutil
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import click
import httpx
import pytest
from click.testing import CliRunner
from cloudflare import CloudflareError, NotFoundError
from pydantic import ValidationError

from battuta_artifacts import cli as cli_module
from battuta_artifacts.registry import NotFound

from .conftest import CLOUD_ENV

VISIBILITY = pytest.mark.parametrize("app", [False, True], indirect=True, ids=["private", "public"])
TOKEN = CLOUD_ENV["CLOUDFLARE_API_TOKEN"]
ACCOUNT = CLOUD_ENV["CLOUDFLARE_ACCOUNT_ID"]
WORKER = "battuta-app-sizing"
DEPLOY = ["pnpm", "exec", "cf", "deploy", "--prebuilt", "--tag", "v2", "--message", "sizing v2", "--provision=false"]


def publish(app, *extra):
    return app.command("publish", "--project", "procurement", "--artifact", "sizing", *extra)


def build_and_publish(app):
    assert app.build().exit_code == 0
    result = publish(app)
    assert result.exit_code == 0, result.output


def deploy_calls(app_runner):
    return [call for call in app_runner.calls if call["step"] == "cf deploy"]


@VISIBILITY
def test_publish_deploys_the_built_snapshot_under_its_tag_then_publishes(app, app_runner):
    assert app.build().exit_code == 0
    app_runner.reset()

    result = publish(app)

    assert result.exit_code == 0, result.output
    assert app_runner.steps() == ["pnpm install", "cf deploy"]
    assert app_runner.calls[1]["args"] == DEPLOY
    env = app_runner.calls[1]["env"]
    assert (env["CLOUDFLARE_API_TOKEN"], env["CLOUDFLARE_ACCOUNT_ID"], env["CI"]) == (TOKEN, ACCOUNT, "true")
    assert "WRANGLER_OUTPUT_FILE_PATH" not in env
    deployed = app_runner.calls[0]["files"]
    assert ".cloudflare/output/v1/workers/default/worker.config.json" in deployed
    assert {"package.json", "pnpm-lock.yaml", "pnpm-workspace.yaml"} <= set(deployed)
    assert not any(path.startswith("src/") or path.startswith("_build/") for path in deployed)
    item = app.store.get("sizing")
    assert (item["status"], item["served_version"]) == ("published", 2)


def test_publish_of_an_already_served_version_runs_no_cloud_command(app, app_runner):
    build_and_publish(app)
    app_runner.reset()

    result = publish(app)

    assert result.exit_code == 0, result.output
    assert app_runner.calls == []


def test_deploy_failure_leaves_the_version_a_draft_and_redacts_the_token(app, app_runner):
    assert app.build().exit_code == 0
    app_runner.fail_step = "cf deploy"
    app_runner.fail_text = f"Authentication failed for {TOKEN}"

    result = publish(app, "--json")

    assert result.exit_code == 7, result.output
    error = json.loads(result.output)["error"]
    assert error["code"] == "DEPLOY_FAILED"
    assert TOKEN not in result.output
    assert "***" in error["message"]
    item = app.store.get("sizing")
    assert (item["status"], item["served_version"], item["latest_version"]) == ("draft", None, 2)


def test_failed_deploy_of_a_newer_build_keeps_the_served_version(app, app_runner):
    build_and_publish(app)
    assert app.build().exit_code == 0
    app_runner.fail_step = "cf deploy"

    result = publish(app)

    assert result.exit_code == 7, result.output
    item = app.store.get("sizing")
    assert (item["served_version"], item["latest_version"]) == (2, 3)
    assert item["serving"]["root"] == app.store.version("sizing", 2)["root"]


@pytest.mark.parametrize("name", list(CLOUD_ENV))
def test_missing_credentials_refuse_the_publish_before_any_command(app, app_runner, monkeypatch, name):
    assert app.build().exit_code == 0
    app_runner.reset()
    monkeypatch.delenv(name)

    result = publish(app, "--json")

    assert result.exit_code == 7, result.output
    assert app_runner.calls == []
    assert app.store.get("sizing")["served_version"] is None


def test_publish_refuses_auth_on_a_private_app_before_any_cloud_command(app, app_runner):
    assert app.build().exit_code == 0
    app_runner.reset()
    with sqlite3.connect(app.store.path) as db:
        db.execute("UPDATE artifacts SET gateways = ? WHERE slug = 'sizing'", ('["auth"]',))

    result = publish(app)

    assert result.exit_code != 0, result.output
    assert "needs a public app" in result.output
    assert app_runner.calls == []
    assert app.store.get("sizing")["served_version"] is None


@pytest.mark.parametrize(("app", "flags"), [
    (False, ("--public",)),
    (False, ("--subdomain", "blog")),
    (False, ("--public", "--subdomain", "blog")),
    (True, ("--private",)),
    (True, ("--subdomain", "other")),
    (True, ("--public", "--subdomain", "other")),
], indirect=["app"], ids=["private-public", "private-subdomain", "private-public-subdomain",
                         "public-private", "public-subdomain", "public-public-subdomain"])
def test_visibility_changes_that_apps_refuse_leave_everything_unchanged(app, app_runner, flags):
    before = app.store.get("sizing")

    result = publish(app, *flags)

    assert result.exit_code == 2, result.output
    assert app_runner.calls == []
    after = app.store.get("sizing")
    assert (after["is_public"], after["status"], after["revision"]) == (
        before["is_public"], before["status"], before["revision"])


class FakeCloud:
    """Workers versions, deployments, routes, custom domains and scripts in memory; each mutation is recorded."""

    def __init__(self, *, versions=(), zones=None, routes=None, domains=None, error=None, script_missing=False,
                 databases=(), database_error=None, database_missing=False):
        self.versions = list(versions)
        self.databases = list(databases)
        self.database_error = database_error
        self.database_missing = database_missing
        self.database_creates = []
        self.database_deletes = []
        self.events = []
        self.zones = [SimpleNamespace(id="zone-short", name="example.test"),
                      SimpleNamespace(id="zone-long", name="artifacts.example.test")] if zones is None else zones
        self.routes = routes if routes is not None else {
            "zone-long": [SimpleNamespace(id="route-app", pattern="x", script=WORKER),
                          SimpleNamespace(id="route-other", pattern="y", script="battuta-other")],
        }
        self.domains = domains if domains is not None else [
            SimpleNamespace(id="domain-app", service=WORKER), SimpleNamespace(id="domain-other", service="other")]
        self.error = error
        self.script_missing = script_missing
        self.deployments = []
        self.route_deletes = []
        self.domain_deletes = []
        self.domain_queries = []
        self.script_deletes = []
        self.snapshots = []
        self.store = None
        self.buckets = {}  # name -> object keys still in it
        self.bucket_creates = []
        self.bucket_deletes = []
        self.object_deletes = []
        self.object_lists = []
        self.page_size = 2
        self.route_delete_error = None
        self.bucket_create_error = None
        self.object_delete_error = None
        self.bucket_delete_error = None
        self.client = SimpleNamespace(
            r2=SimpleNamespace(buckets=SimpleNamespace(
                get=self._get_bucket, create=self._create_bucket, delete=self._delete_bucket,
                objects=SimpleNamespace(list=self._list_objects, delete=self._delete_object))),
            zones=SimpleNamespace(list=lambda: list(self.zones)),
            workers=SimpleNamespace(
                scripts=SimpleNamespace(
                    versions=SimpleNamespace(list=self._versions),
                    deployments=SimpleNamespace(create=self._deploy),
                    delete=self._delete_script),
                routes=SimpleNamespace(list=self._routes, delete=self._delete_route),
                domains=SimpleNamespace(list=self._domains, delete=self._delete_domain)),
            d1=SimpleNamespace(database=SimpleNamespace(
                list=self._list_databases, create=self._create_database, delete=self._delete_database)))

    def _check(self):
        if self.error is not None:
            raise self.error

    def _get_bucket(self, bucket_name, *, account_id):
        if bucket_name not in self.buckets:
            raise not_found()
        return SimpleNamespace(name=bucket_name)

    def _create_bucket(self, *, account_id, name, **options):
        assert not options  # Default location and jurisdiction: nothing but the name.
        if self.bucket_create_error is not None:
            raise self.bucket_create_error
        self.bucket_creates.append(name)
        self.buckets[name] = []

    def _list_objects(self, bucket_name, *, account_id, per_page=None):
        """One page of the keys still present; the caller must list again after deleting."""
        if bucket_name not in self.buckets:
            raise not_found()
        self.object_lists.append(bucket_name)
        return SimpleNamespace(result=[SimpleNamespace(key=key) for key in self.buckets[bucket_name][:self.page_size]])

    def _delete_object(self, key, *, account_id, bucket_name):
        if self.object_delete_error is not None:
            raise self.object_delete_error
        self.buckets[bucket_name].remove(key)
        self.object_deletes.append((bucket_name, key))
        self.events.append(("object", key))

    def _delete_bucket(self, bucket_name, *, account_id):
        if self.bucket_delete_error is not None:
            raise self.bucket_delete_error
        assert not self.buckets[bucket_name], "R2 refuses to delete a bucket that is not empty"
        del self.buckets[bucket_name]
        self.bucket_deletes.append(bucket_name)
        self.events.append(("bucket", bucket_name))

    def _versions(self, worker_name, *, account_id):
        self._check()
        return list(self.versions)

    def _deploy(self, worker_name, *, account_id, strategy, versions):
        self._check()
        self.deployments.append({"worker": worker_name, "account_id": account_id, "strategy": strategy,
                                 "versions": versions})

    def _routes(self, *, zone_id):
        self._check()
        return list(self.routes.get(zone_id, []))

    def _delete_route(self, route_id, *, zone_id):
        if self.route_delete_error is not None:
            raise self.route_delete_error
        self.route_deletes.append((route_id, zone_id))

    def _domains(self, *, account_id, hostname):
        self._check()
        self.domain_queries.append((account_id, hostname))
        return list(self.domains)

    def _delete_domain(self, domain_id, *, account_id):
        self.domain_deletes.append((domain_id, account_id))

    def _delete_script(self, name, *, account_id):
        self._check()
        self.snapshots.append(sorted(item["slug"] for item in self.store.list()) if self.store else None)
        if self.script_missing:
            raise not_found()
        self.script_deletes.append((name, account_id))
        self.events.append(("worker", name))

    def _list_databases(self, *, account_id, name):
        """Loose like the API: every database comes back, so callers must match the exact name."""
        self._check()
        if self.database_error is not None:
            raise self.database_error
        return list(self.databases)

    def _create_database(self, *, account_id, name):
        self._check()
        self.database_creates.append(name)
        database = SimpleNamespace(uuid=f"db-{name}", name=name)
        self.databases.append(database)
        return database

    def _delete_database(self, database_id, *, account_id):
        if self.database_missing:
            raise not_found()
        if self.database_error is not None:
            raise self.database_error
        self.database_deletes.append((database_id, account_id))
        self.events.append(("d1", database_id))


def not_found():
    request = httpx.Request("DELETE", "https://api.cloudflare.test")
    return NotFoundError("not found", response=httpx.Response(404, request=request), body=None)


class Annotated:
    """Stands in for an SDK model: annotations come out through model_dump(by_alias=True)."""

    def __init__(self, tags):
        self.tags = tags

    def model_dump(self, *, by_alias):
        return dict(self.tags)


@pytest.fixture
def cloud(app, monkeypatch):
    fake = FakeCloud()
    fake.store = app.store
    settings = SimpleNamespace(domain="example.test")
    monkeypatch.setattr(cli_module, "cloudflare_client", lambda credentials: fake.client)
    monkeypatch.setattr(cli_module, "public_client", lambda: (settings, fake.client))
    monkeypatch.setattr(cli_module, "sync_public", lambda store, settings, client: [])
    return fake


def rollback(app, target):
    return app.command("rollback", "--project", "procurement", "--artifact", "sizing", "--to", str(target))


@pytest.mark.parametrize("make_annotations", [dict, Annotated], ids=["mapping", "model"])
def test_rollback_sends_all_traffic_to_the_tagged_version(app, app_runner, cloud, make_annotations):
    build_and_publish(app)
    assert app.build().exit_code == 0
    assert publish(app).exit_code == 0
    cloud.versions = [SimpleNamespace(id="version-2", annotations=make_annotations({"workers/tag": "v2"})),
                      SimpleNamespace(id="version-3", annotations=make_annotations({"workers/tag": "v3"}))]

    result = rollback(app, 2)

    assert result.exit_code == 0, result.output
    assert cloud.deployments == [{"worker": WORKER, "account_id": ACCOUNT, "strategy": "percentage",
                                  "versions": [{"version_id": "version-2", "percentage": 100}]}]
    assert app.store.get("sizing")["served_version"] == 2


def test_rollback_to_a_tag_that_is_not_in_cloudflare_fails_and_keeps_the_served_version(app, app_runner, cloud):
    build_and_publish(app)
    assert app.build().exit_code == 0
    assert publish(app).exit_code == 0
    cloud.versions = [SimpleNamespace(id="version-3", annotations={"workers/tag": "v3"})]

    result = rollback(app, 1)

    assert result.exit_code == 7, result.output
    assert "rebuild and publish" in result.output
    assert cloud.deployments == []
    assert app.store.get("sizing")["served_version"] == 3


def test_rollback_failure_from_cloudflare_is_redacted(app, app_runner, cloud):
    build_and_publish(app)
    cloud.error = CloudflareError(f"denied for {TOKEN}")

    result = rollback(app, 2)

    assert result.exit_code == 7, result.output
    assert TOKEN not in result.output
    assert app.store.get("sizing")["served_version"] == 2


def deregister(app, *args):
    return app.command("deregister", *args)


@VISIBILITY
def test_withdrawal_removes_the_route_or_custom_domain_then_the_worker(app, cloud):
    public = app.store.get("sizing")["is_public"]
    result = deregister(app, "sizing")

    assert result.exit_code == 0, result.output
    assert cloud.script_deletes == [(WORKER, ACCOUNT)]
    if public:
        assert cloud.domain_queries == [(ACCOUNT, "blog.example.test")]
        assert cloud.domain_deletes == [("domain-app", ACCOUNT)]
        assert cloud.route_deletes == []
    else:
        assert cloud.route_deletes == [("route-app", "zone-long")]
        assert cloud.domain_deletes == []
    with pytest.raises(NotFound):
        app.store.get("sizing")


def test_missing_worker_at_withdrawal_is_already_gone(app, cloud):
    cloud.script_missing = True

    result = deregister(app, "sizing")

    assert result.exit_code == 0, result.output
    with pytest.raises(NotFound):
        app.store.get("sizing")


@pytest.mark.parametrize(("app", "failure"), [
    (False, "no_zone"),
    (False, "cloudflare_error"),
    (True, "domains_error"),
    (False, "missing_token"),
], indirect=["app"], ids=["private-no-zone", "private-api-error", "public-api-error", "private-no-token"])
def test_cleanup_failure_keeps_the_registration(app, cloud, failure, monkeypatch):
    if failure == "no_zone":
        cloud.zones = [SimpleNamespace(id="zone-other", name="unrelated.test")]
    elif failure == "missing_token":
        monkeypatch.delenv("CLOUDFLARE_API_TOKEN")
    else:
        cloud.error = CloudflareError(f"denied for {TOKEN}")

    result = deregister(app, "sizing", "--json")

    assert result.exit_code == 8, result.output
    assert json.loads(result.output)["error"]["code"] == "CLOUD_CLEANUP_FAILED"
    assert TOKEN not in result.output
    assert app.store.get("sizing")["slug"] == "sizing"
    assert cloud.script_deletes == []


def test_project_withdrawal_tears_down_every_app_before_removing_any(app, cloud):
    second = app.command("init", "ledger", "--project", "procurement", "--title", "Ledger", "--description", "D",
                         "--vendor", "mermaid", "--kind", "app", "--gateway", "gdrive")
    assert second.exit_code == 0, second.output

    result = app.command("deregister-project", "procurement")

    assert result.exit_code == 0, result.output
    assert sorted(name for name, _ in cloud.script_deletes) == ["battuta-app-ledger", WORKER]
    assert cloud.snapshots == [["ledger", "sizing"], ["ledger", "sizing"]]
    assert app.store.list() == []


def test_project_withdrawal_keeps_every_app_when_one_teardown_fails(app, cloud, monkeypatch):
    second = app.command("init", "ledger", "--project", "procurement", "--title", "Ledger", "--description", "D",
                         "--vendor", "mermaid", "--kind", "app", "--gateway", "gdrive")
    assert second.exit_code == 0, second.output

    def fail_sizing(name, *, account_id):
        if name == WORKER:
            raise CloudflareError("denied")
        cloud.script_deletes.append((name, account_id))

    cloud.client.workers.scripts.delete = fail_sizing

    result = app.command("deregister-project", "procurement", "--json")

    assert result.exit_code == 8, result.output
    assert sorted(item["slug"] for item in app.store.list()) == ["ledger", "sizing"]


LEDGER_WORKER = "battuta-app-ledger"
LEDGER_DATABASE = "battuta-app-ledger"
MIGRATE = ["pnpm", "exec", "cf", "d1", "migrations", "apply", f"db-{LEDGER_DATABASE}", "--dir", "migrations"]


@pytest.fixture
def ledger(app, app_runner):
    """A private app with a database, beside `sizing`."""
    result = app.command("init", "ledger", "--project", "procurement", "--title", "Ledger", "--description", "D",
                         "--vendor", "mermaid", "--kind", "app", "--gateway", "gdrive", "--database")
    assert result.exit_code == 0, result.output
    app_runner.reset()
    return app


def ledger_command(app, *args):
    return app.command(*args, "--project", "procurement", "--artifact", "ledger")


def test_publish_ensures_the_database_migrates_it_then_deploys_with_the_binding(ledger, app_runner, cloud):
    assert ledger_command(ledger, "build").exit_code == 0
    app_runner.reset()

    result = ledger_command(ledger, "publish")

    assert result.exit_code == 0, result.output
    assert cloud.database_creates == [LEDGER_DATABASE]
    assert app_runner.steps() == ["pnpm install", "d1 migrations", "cf deploy"]
    migrate = app_runner.calls[1]
    assert migrate["args"] == MIGRATE
    assert "migrations/0001_init.sql" in migrate["files"]
    assert migrate["env"]["CLOUDFLARE_API_TOKEN"] == TOKEN
    assert app_runner.calls[2]["worker"]["env"]["DB"] == {"type": "d1", "id": f"db-{LEDGER_DATABASE}"}
    item = ledger.store.get("ledger")
    assert (item["status"], item["served_version"], item["d1_database_id"]) == (
        "published", 2, f"db-{LEDGER_DATABASE}")


def test_build_keeps_the_migrations_in_the_version_snapshot(ledger):
    assert ledger_command(ledger, "build").exit_code == 0

    root = Path(ledger.store.version("ledger", 2)["root"])

    assert (root / "migrations/0001_init.sql").is_file()


def test_existing_database_is_adopted_by_exact_name(ledger, app_runner, cloud):
    cloud.databases = [SimpleNamespace(uuid="db-old", name="battuta-app-ledger-old"),
                       SimpleNamespace(uuid="db-exact", name=LEDGER_DATABASE)]
    assert ledger_command(ledger, "build").exit_code == 0
    app_runner.reset()

    result = ledger_command(ledger, "publish")

    assert result.exit_code == 0, result.output
    assert cloud.database_creates == []
    assert app_runner.calls[0]["args"] == ["pnpm", "install", "--frozen-lockfile"]
    assert app_runner.calls[1]["args"] == ["pnpm", "exec", "cf", "d1", "migrations", "apply", "db-exact",
                                           "--dir", "migrations"]
    assert ledger.store.get("ledger")["d1_database_id"] == "db-exact"


def test_failed_migration_stops_the_deploy_and_leaves_a_draft(ledger, app_runner, cloud):
    assert ledger_command(ledger, "build").exit_code == 0
    app_runner.reset()
    app_runner.fail_step = "d1 migrations"
    app_runner.fail_text = f"migration failed for {TOKEN}"

    result = ledger_command(ledger, "publish", "--json")

    assert result.exit_code == 7, result.output
    assert json.loads(result.output)["error"]["code"] == "DEPLOY_FAILED"
    assert TOKEN not in result.output
    assert app_runner.steps() == ["pnpm install", "d1 migrations"]
    item = ledger.store.get("ledger")
    assert (item["status"], item["served_version"], item["latest_version"]) == ("draft", None, 2)


def test_database_failure_at_publish_is_a_deploy_failure_with_no_deploy(ledger, app_runner, cloud):
    assert ledger_command(ledger, "build").exit_code == 0
    app_runner.reset()
    cloud.database_error = CloudflareError(f"denied for {TOKEN}")

    result = ledger_command(ledger, "publish", "--json")

    assert result.exit_code == 7, result.output
    assert TOKEN not in result.output
    assert app_runner.calls == []
    assert ledger.store.get("ledger")["served_version"] is None


def test_deregister_keeps_the_database_and_reports_it(ledger, app_runner, cloud):
    assert ledger_command(ledger, "build").exit_code == 0
    assert ledger_command(ledger, "publish").exit_code == 0

    result = ledger.command("deregister", "ledger", "--json")

    assert result.exit_code == 0, result.output
    assert cloud.database_deletes == []
    assert json.loads(result.output)["databases_kept"] == [{"name": LEDGER_DATABASE, "id": f"db-{LEDGER_DATABASE}"}]


def test_deregister_delete_data_removes_the_database_after_the_worker(ledger, app_runner, cloud):
    assert ledger_command(ledger, "build").exit_code == 0
    assert ledger_command(ledger, "publish").exit_code == 0

    result = ledger.command("deregister", "ledger", "--delete-data", "--json")

    assert result.exit_code == 0, result.output
    assert cloud.events == [("worker", LEDGER_WORKER), ("d1", f"db-{LEDGER_DATABASE}")]
    assert json.loads(result.output)["databases_kept"] == []
    with pytest.raises(NotFound):
        ledger.store.get("ledger")


def test_database_already_gone_at_delete_data_is_not_an_error(ledger, app_runner, cloud):
    assert ledger_command(ledger, "build").exit_code == 0
    assert ledger_command(ledger, "publish").exit_code == 0
    cloud.database_missing = True

    result = ledger.command("deregister", "ledger", "--delete-data")

    assert result.exit_code == 0, result.output


def test_database_delete_failure_keeps_the_registration(ledger, app_runner, cloud):
    assert ledger_command(ledger, "build").exit_code == 0
    assert ledger_command(ledger, "publish").exit_code == 0
    cloud.database_error = CloudflareError(f"denied for {TOKEN}")

    result = ledger.command("deregister", "ledger", "--delete-data", "--json")

    assert result.exit_code == 8, result.output
    assert json.loads(result.output)["error"]["code"] == "CLOUD_CLEANUP_FAILED"
    assert TOKEN not in result.output
    assert ledger.store.get("ledger")["slug"] == "ledger"


def test_project_withdrawal_keeps_databases_unless_asked(ledger, app_runner, cloud):
    assert ledger_command(ledger, "build").exit_code == 0
    assert ledger_command(ledger, "publish").exit_code == 0

    kept = ledger.command("deregister-project", "procurement", "--json")
    assert kept.exit_code == 0, kept.output
    assert json.loads(kept.output)["databases_kept"] == [{"name": LEDGER_DATABASE, "id": f"db-{LEDGER_DATABASE}"}]
    assert cloud.database_deletes == []
    assert ledger.store.list() == []

    # A later app with the same slug adopts the kept database by name, then --delete-data removes it.
    shutil.rmtree(ledger.project / "artifacts/ledger")  # Deregistration keeps the source folder.
    assert ledger.command("init", "ledger", "--project", "procurement", "--title", "Ledger", "--description", "D",
                          "--vendor", "mermaid", "--kind", "app", "--gateway", "gdrive", "--database").exit_code == 0
    assert ledger_command(ledger, "build").exit_code == 0
    assert ledger_command(ledger, "publish").exit_code == 0
    assert cloud.database_creates == [LEDGER_DATABASE]
    cleared = ledger.command("deregister-project", "procurement", "--delete-data", "--json")
    assert cleared.exit_code == 0, cleared.output
    assert json.loads(cleared.output)["databases_kept"] == []
    assert cloud.database_deletes == [(f"db-{LEDGER_DATABASE}", ACCOUNT)]


STASH_WORKER = "battuta-app-stash"
STASH_ROUTES = [SimpleNamespace(id="route-fn", pattern="x/_serverFn/*", script=STASH_WORKER),
                SimpleNamespace(id="route-files", pattern="x/files/*", script=STASH_WORKER),
                SimpleNamespace(id="route-files-exact", pattern="x/files", script=STASH_WORKER),
                SimpleNamespace(id="route-other", pattern="y", script="battuta-other")]


@pytest.fixture
def stash(app, app_runner):
    """A private app with file storage, beside `sizing`."""
    result = app.command("init", "stash", "--project", "procurement", "--title", "Stash", "--description", "D",
                         "--vendor", "mermaid", "--kind", "app", "--gateway", "gdrive", "--storage")
    assert result.exit_code == 0, result.output
    app_runner.reset()
    return app


def stash_command(app, *args):
    return app.command(*args, "--project", "procurement", "--artifact", "stash")


def stash_bucket(stash) -> str:
    return f"battuta-app-{stash.store.get('stash')['id']}"


def published_stash(stash, cloud):
    assert stash_command(stash, "build").exit_code == 0
    assert stash_command(stash, "publish").exit_code == 0
    cloud.buckets[stash_bucket(stash)] = ["a.txt", "b/c.txt", "d.txt", "e.txt", "f.txt"]
    cloud.routes = {"zone-long": list(STASH_ROUTES)}
    cloud.events.clear()


@pytest.mark.parametrize("exists", [False, True], ids=["missing", "exists"])
def test_publish_ensures_the_bucket_before_the_deploy(stash, app_runner, cloud, monkeypatch, exists):
    bucket = stash_bucket(stash)
    if exists:
        cloud.buckets[bucket] = ["kept.txt"]
    assert stash_command(stash, "build").exit_code == 0
    app_runner.reset()
    real = cli_module.deploy_app_version

    def deploy(*args, **kwargs):
        cloud.events.append(("deploy", sorted(cloud.buckets)))  # The bucket must already exist at deploy time.
        return real(*args, **kwargs)

    monkeypatch.setattr(cli_module, "deploy_app_version", deploy)

    result = stash_command(stash, "publish")

    assert result.exit_code == 0, result.output
    assert cloud.bucket_creates == ([] if exists else [bucket])
    assert cloud.events == [("deploy", [bucket])]
    assert cloud.buckets[bucket] == (["kept.txt"] if exists else [])
    assert app_runner.steps() == ["pnpm install", "cf deploy"]
    assert app_runner.calls[1]["worker"]["env"]["FILES"] == {"type": "r2", "name": bucket}
    assert stash.store.get("stash")["served_version"] == 2


def test_failed_bucket_create_is_a_clear_error_and_nothing_deploys(stash, app_runner, cloud):
    assert stash_command(stash, "build").exit_code == 0
    app_runner.reset()
    cloud.bucket_create_error = CloudflareError(f"denied for {TOKEN}")

    result = stash_command(stash, "publish", "--json")

    assert result.exit_code == 7, result.output
    error = json.loads(result.output)["error"]
    assert error["code"] == "DEPLOY_FAILED"
    assert "file bucket could not be ensured" in error["message"]
    assert TOKEN not in result.output
    assert app_runner.calls == []
    assert stash.store.get("stash")["served_version"] is None
    assert cloud.buckets == {}


def test_delete_data_removes_the_worker_then_empties_the_bucket_by_pages_then_removes_it(stash, app_runner, cloud):
    published_stash(stash, cloud)
    bucket = stash_bucket(stash)
    cloud.script_deletes.clear()

    result = stash.command("deregister", "stash", "--delete-data", "--json")

    assert result.exit_code == 0, result.output
    assert cloud.events == [("worker", STASH_WORKER),
                            *[("object", key) for key in ["a.txt", "b/c.txt", "d.txt", "e.txt", "f.txt"]],
                            ("bucket", bucket)]
    assert len(cloud.object_lists) == 4  # Pages of 2, 2, 1, then the empty page that ends it.
    assert cloud.buckets == {}
    assert json.loads(result.output)["buckets_kept"] == []
    with pytest.raises(NotFound):
        stash.store.get("stash")


@pytest.mark.parametrize("step", ["empty", "remove"])
def test_failed_empty_or_remove_reports_partial_deletion_and_keeps_the_registration(stash, app_runner, cloud, step):
    published_stash(stash, cloud)
    bucket = stash_bucket(stash)
    if step == "empty":
        cloud.object_delete_error = CloudflareError(f"denied for {TOKEN}")
    else:
        cloud.bucket_delete_error = CloudflareError(f"denied for {TOKEN}")

    result = stash.command("deregister", "stash", "--delete-data", "--json")

    assert result.exit_code == 8, result.output
    error = json.loads(result.output)["error"]
    assert error["code"] == "CLOUD_CLEANUP_FAILED"
    assert "Partial deletion" in error["message"] and bucket in error["message"]
    assert TOKEN not in result.output
    kept = stash.store.get("stash")
    assert (kept["slug"], kept["has_storage"], kept["id"]) == ("stash", True, bucket.removeprefix("battuta-app-"))
    assert bucket in cloud.buckets and cloud.bucket_deletes == []
    assert (len(cloud.buckets[bucket]) == 5) if step == "empty" else (cloud.buckets[bucket] == [])


def test_project_delete_data_keeps_the_bucket_of_an_app_another_project_owns(stash, app_runner, cloud):
    root = stash.project / "legal"  # Owned by `legal`, but its source lies under the procurement checkout.
    (root / "code").mkdir(parents=True)
    procurement = stash.registry.return_value.load.side_effect
    legal = SimpleNamespace(name="legal", root=root, code=root / "code")
    stash.registry.return_value.load.side_effect = lambda name: legal if name == "legal" else procurement(name)
    created = stash.command("init", "other", "--project", "legal", "--title", "Other", "--description", "D",
                            "--vendor", "mermaid", "--kind", "app", "--gateway", "gdrive", "--storage")
    assert created.exit_code == 0, created.output
    published_stash(stash, cloud)
    assert stash.command("build", "--project", "legal", "--artifact", "other").exit_code == 0
    assert stash.command("publish", "--project", "legal", "--artifact", "other").exit_code == 0
    assert stash.store.get("other")["project"] == "legal"
    bucket, other_bucket = stash_bucket(stash), f"battuta-app-{stash.store.get('other')['id']}"
    assert other_bucket != bucket
    cloud.buckets[other_bucket] = ["keep.txt", "dir/keep.txt"]
    cloud.script_deletes.clear()

    result = stash.command("deregister-project", "procurement", "--delete-data", "--json")

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert sorted(name for name, _ in cloud.script_deletes) == ["battuta-app-other", WORKER, STASH_WORKER]  # Workers: as today, incl. storage-less `sizing`.
    assert bucket not in cloud.buckets and cloud.bucket_deletes == [bucket]
    assert all(name == bucket for name, _ in cloud.object_deletes)
    assert cloud.buckets == {other_bucket: ["keep.txt", "dir/keep.txt"]}
    assert payload["buckets_kept"] == [{"name": other_bucket, "owner": "legal"}]
    assert other_bucket in payload["message"] and "legal" in payload["message"] and bucket not in payload["message"]
    for slug in ("stash", "other"):  # Registration removal is unchanged: both are sourced under the checkout.
        with pytest.raises(NotFound):
            stash.store.get(slug)


@pytest.mark.parametrize("command", ["deregister", "deregister-project"])
def test_withdraw_keeps_the_files_and_the_bucket_and_names_it(stash, app_runner, cloud, command):
    published_stash(stash, cloud)
    bucket = stash_bucket(stash)
    target = ["stash"] if command == "deregister" else ["procurement"]

    result = stash.command(command, *target, "--json")

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["buckets_kept"] == [{"name": bucket}]
    assert bucket in payload["message"]
    assert cloud.object_deletes == [] and cloud.bucket_deletes == [] and cloud.object_lists == []
    assert len(cloud.buckets[bucket]) == 5
    with pytest.raises(NotFound):
        stash.store.get("stash")


@pytest.mark.parametrize("app", [True], indirect=True, ids=["public"])
@pytest.mark.parametrize("command", ["deregister", "deregister-project"])
def test_public_sync_failure_after_withdraw_names_the_kept_bucket(app, app_runner, cloud, monkeypatch, command):
    with patch("battuta_artifacts.cli.host_taken", return_value=False):  # A public stash needs its subdomain at init.
        created = app.command("init", "stash", "--project", "procurement", "--title", "Stash", "--description", "D",
                              "--vendor", "mermaid", "--kind", "app", "--gateway", "gdrive", "--storage",
                              "--subdomain", "stash")
    assert created.exit_code == 0, created.output
    assert app.store.get("stash")["is_public"] == 1
    app_runner.reset()
    assert stash_command(app, "build").exit_code == 0
    assert stash_command(app, "publish").exit_code == 0
    bucket = f"battuta-app-{app.store.get('stash')['id']}"
    cloud.buckets[bucket] = ["a.txt", "b/c.txt", "d.txt", "e.txt", "f.txt"]
    cloud.routes = {"zone-long": list(STASH_ROUTES)}
    cloud.events.clear()
    target = ["stash"] if command == "deregister" else ["procurement"]

    def failing_sync(store, settings, client):
        raise cli_module.PublicSyncFailed("public sync failed")

    monkeypatch.setattr(cli_module, "sync_public", failing_sync)

    result = app.command(command, *target, "--json")

    assert result.exit_code == 6, result.output
    error = json.loads(result.output)["error"]
    assert error["code"] == "PUBLIC_SYNC_FAILED"
    assert bucket in error["message"] and "Pass --delete-data" in error["message"]
    assert cloud.object_deletes == [] and cloud.bucket_deletes == []
    assert len(cloud.buckets[bucket]) == 5
    with pytest.raises(NotFound):
        app.store.get("stash")


def test_rollback_keeps_the_files_and_the_bucket(stash, app_runner, cloud):
    published_stash(stash, cloud)
    bucket = stash_bucket(stash)
    assert stash_command(stash, "build").exit_code == 0
    assert stash_command(stash, "publish").exit_code == 0
    cloud.versions = [SimpleNamespace(id="version-2", annotations={"workers/tag": "v2"})]
    creates = list(cloud.bucket_creates)

    result = stash_command(stash, "rollback", "--to", "2")

    assert result.exit_code == 0, result.output
    assert cloud.object_deletes == [] and cloud.bucket_deletes == [] and cloud.bucket_creates == creates
    assert len(cloud.buckets[bucket]) == 5


def test_teardown_removes_the_serverfn_and_both_file_routes_of_a_storage_app(stash, app_runner, cloud):
    published_stash(stash, cloud)

    result = stash.command("deregister", "stash")

    assert result.exit_code == 0, result.output
    assert sorted(route for route, _ in cloud.route_deletes) == ["route-files", "route-files-exact", "route-fn"]


def test_failed_route_removal_keeps_the_registration(stash, app_runner, cloud):
    published_stash(stash, cloud)
    cloud.route_delete_error = CloudflareError(f"denied for {TOKEN}")

    result = stash.command("deregister", "stash", "--delete-data", "--json")

    assert result.exit_code == 8, result.output
    assert TOKEN not in result.output
    assert stash.store.get("stash")["slug"] == "stash"
    assert cloud.script_deletes == [] and cloud.object_lists == [] and cloud.bucket_deletes == []


def test_a_reused_slug_gets_its_own_empty_bucket_and_never_the_kept_one(stash, app_runner, cloud):
    published_stash(stash, cloud)
    old_id, old_bucket = stash.store.get("stash")["id"], stash_bucket(stash)
    assert stash.command("deregister", "stash").exit_code == 0  # Withdrawal keeps the old files.
    with pytest.raises(NotFound):
        stash.store.get("stash")
    assert len(cloud.buckets[old_bucket]) == 5
    shutil.rmtree(stash.project / "artifacts" / "stash")  # The owner's step: withdrawal keeps the source folder.
    app_runner.reset()

    created = stash.command("init", "stash", "--project", "procurement", "--title", "Stash", "--description", "D",
                            "--vendor", "mermaid", "--kind", "app", "--gateway", "gdrive", "--storage")
    assert created.exit_code == 0, created.output
    assert stash_command(stash, "build").exit_code == 0
    assert stash_command(stash, "publish").exit_code == 0

    new_id, new_bucket = stash.store.get("stash")["id"], stash_bucket(stash)
    assert new_id != old_id
    assert new_bucket == f"battuta-app-{new_id}" != old_bucket
    assert cloud.bucket_creates[-1] == new_bucket and cloud.bucket_creates.count(old_bucket) == 1
    assert cloud.buckets[new_bucket] == []  # Its own empty bucket.
    assert len(cloud.buckets[old_bucket]) == 5  # The earlier app's kept files are untouched.
    assert app_runner.calls[-1]["worker"]["env"]["FILES"] == {"type": "r2", "name": new_bucket}
    assert old_bucket not in json.dumps(app_runner.calls[-1]["worker"])


def test_publish_of_an_app_without_storage_binds_no_bucket_and_makes_no_bucket_call(app, app_runner, cloud):
    assert app.build().exit_code == 0
    app_runner.reset()

    result = publish(app)

    assert result.exit_code == 0, result.output
    assert "FILES" not in app_runner.calls[1]["worker"]["env"]
    assert cloud.bucket_creates == [] and cloud.buckets == {}


def test_d1_failure_after_bucket_removal_says_the_files_are_gone(app, app_runner, cloud):
    created = app.command("init", "stash", "--project", "procurement", "--title", "Stash", "--description", "D",
                          "--vendor", "mermaid", "--kind", "app", "--gateway", "gdrive", "--storage", "--database")
    assert created.exit_code == 0, created.output
    app_runner.reset()
    published_stash(app, cloud)
    bucket = stash_bucket(app)
    cloud.database_error = CloudflareError(f"denied for {TOKEN}")

    result = app.command("deregister", "stash", "--delete-data", "--json")

    assert result.exit_code == 8, result.output
    message = json.loads(result.output)["error"]["message"]
    assert "Partial deletion: the files were deleted" in message and "cannot be restored" in message
    assert "stash" in message and "denied" in message
    assert TOKEN not in result.output
    assert bucket in cloud.bucket_deletes and bucket not in cloud.buckets
    assert app.store.get("stash")["slug"] == "stash"


def test_second_app_teardown_failure_says_the_first_apps_files_were_deleted(app, app_runner, cloud):
    created = app.command("init", "archive", "--project", "procurement", "--title", "Archive", "--description", "D",
                          "--vendor", "mermaid", "--kind", "app", "--gateway", "gdrive", "--storage")
    assert created.exit_code == 0, created.output
    app_runner.reset()
    archive_bucket = f"battuta-app-{app.store.get('archive')['id']}"
    cloud.buckets[archive_bucket] = ["a.txt"]
    cloud.route_delete_error = CloudflareError(f"denied for {TOKEN}")  # Fails at sizing's route, after archive is cleared.

    result = app.command("deregister-project", "procurement", "--delete-data", "--json")

    assert result.exit_code == 8, result.output
    message = json.loads(result.output)["error"]["message"]
    assert "Partial deletion: the files were deleted" in message and "cannot be restored" in message
    assert "archive" in message and "denied" in message
    assert TOKEN not in result.output
    assert cloud.bucket_deletes == [archive_bucket] and archive_bucket not in cloud.buckets
    assert app.store.get("archive")["slug"] == "archive"
    assert app.store.get("sizing")["slug"] == "sizing"


PUBLIC_CLIENT = cli_module.public_client  # Captured at import, before the cloud fixture swaps in a fake.


@pytest.mark.parametrize("app", [True], indirect=True, ids=["public"])
def test_missing_public_credentials_after_bucket_removal_say_the_files_are_gone(stash, app_runner, cloud, monkeypatch):
    published_stash(stash, cloud)
    bucket = stash_bucket(stash)
    monkeypatch.setattr(cli_module, "public_client", PUBLIC_CLIENT)
    monkeypatch.delenv("BATTUTA_PUBLIC_ARTIFACT_RUM_TOKEN")

    result = stash.command("deregister-project", "procurement", "--delete-data", "--json")

    assert result.exit_code == 6, result.output
    message = json.loads(result.output)["error"]["message"]
    assert "Partial deletion: the files were deleted" in message and "cannot be restored" in message
    assert "stash" in message
    assert bucket in cloud.bucket_deletes and bucket not in cloud.buckets
    assert stash.store.get("stash")["slug"] == "stash"
    assert stash.store.get("sizing")["slug"] == "sizing"


def test_failure_before_bucket_removal_does_not_claim_deleted_files(stash, app_runner, cloud):
    published_stash(stash, cloud)
    bucket = stash_bucket(stash)
    cloud.route_delete_error = CloudflareError(f"denied for {TOKEN}")

    result = stash.command("deregister", "stash", "--delete-data", "--json")

    assert result.exit_code == 8, result.output
    assert "denied" in result.output
    assert "Partial deletion: the files were deleted" not in result.output and "cannot be restored" not in result.output
    assert cloud.object_deletes == [] and cloud.bucket_deletes == []
    assert bucket in cloud.buckets


def test_sqlite_failure_after_bucket_removal_says_the_files_are_gone(stash, app_runner, cloud, monkeypatch):
    published_stash(stash, cloud)
    bucket = stash_bucket(stash)

    def locked_database(self, slug, **kwargs):
        raise sqlite3.Error("database is locked")

    monkeypatch.setattr(cli_module.Registry, "deregister", locked_database)

    result = stash.command("deregister", "stash", "--delete-data", "--json")

    assert result.exit_code == 5, result.output
    error = json.loads(result.output)["error"]
    assert error["code"] == "STORAGE_ERROR"
    assert "database is locked" in error["message"]
    assert "Partial deletion: the files were deleted" in error["message"] and "cannot be restored" in error["message"]
    assert "stash" in error["message"]
    assert bucket in cloud.bucket_deletes and bucket not in cloud.buckets
    assert stash.store.get("stash")["slug"] == "stash"


def test_unhandled_error_after_bucket_removal_warns_on_stderr_and_still_raises(stash, app_runner, cloud, monkeypatch):
    published_stash(stash, cloud)
    bucket = stash_bucket(stash)

    def broken_registry(self, slug, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(cli_module.Registry, "deregister", broken_registry)

    result = CliRunner().invoke(cli_module.main, ["deregister", "stash", "--delete-data"])

    assert result.exit_code == 1, result.stderr
    assert isinstance(result.exception, RuntimeError) and str(result.exception) == "boom"
    assert "Partial deletion: the files were deleted" in result.stderr and "cannot be restored" in result.stderr
    assert "stash" in result.stderr
    assert bucket in cloud.bucket_deletes and bucket not in cloud.buckets
    assert stash.store.get("stash")["slug"] == "stash"


@pytest.mark.parametrize(("make_error", "status"), [
    pytest.param(lambda: sqlite3.Error("database is locked"), 5, id="sqlite"),
    pytest.param(lambda: OSError("disk full"), 5, id="os"),
    pytest.param(lambda: ValueError("bad value"), 2, id="value"),
    pytest.param(lambda: click.ClickException("usage problem"), 2, id="click"),
    pytest.param(lambda: ValidationError.from_exception_data(
        "Settings", [{"type": "missing", "loc": ("name",), "input": {}}]), 2, id="pydantic"),
])
def test_text_output_keeps_the_error_and_says_the_files_were_deleted(stash, app_runner, cloud, monkeypatch, make_error,
                                                                    status):
    published_stash(stash, cloud)
    bucket = stash_bucket(stash)
    error = make_error()

    def failing_registry(self, slug, **kwargs):
        raise error

    monkeypatch.setattr(cli_module.Registry, "deregister", failing_registry)

    result = CliRunner().invoke(cli_module.main, ["deregister", "stash", "--delete-data"])

    assert result.exit_code == status, result.stderr
    assert f"Error: {error}" in result.stderr
    assert "Partial deletion: the files were deleted" in result.stderr and "cannot be restored" in result.stderr
    assert bucket in cloud.bucket_deletes and bucket not in cloud.buckets
    assert stash.store.get("stash")["slug"] == "stash"
