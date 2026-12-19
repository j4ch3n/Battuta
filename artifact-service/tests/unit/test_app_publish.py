import json
import shutil
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from cloudflare import CloudflareError, NotFoundError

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
        self.client = SimpleNamespace(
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
