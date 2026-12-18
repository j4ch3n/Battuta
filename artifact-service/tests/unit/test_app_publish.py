import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest
from cloudflare import CloudflareError, NotFoundError

from battuta_artifacts import cli as cli_module
from battuta_artifacts.registry import ArtifactError, NotFound

PRIVATE_APP = ("--vendor", "mermaid", "--kind", "private-app", "--gateway", "gdrive")
GENERATED_CONFIG = ".wrangler-battuta.jsonc"
TOKEN = "token-secret-value"
ACCOUNT = "account-test"
BASE_URL = "https://artifacts.example.test/artifacts"
WORKER = "battuta-app-sizing-api"
ENV = {
    "CLOUDFLARE_API_TOKEN": TOKEN,
    "CLOUDFLARE_ACCOUNT_ID": ACCOUNT,
    "BATTUTA_PRIVATE_ARTIFACT_ACCESS_TEAM_DOMAIN": "team.cloudflareaccess.com",
    "BATTUTA_PRIVATE_ARTIFACT_ACCESS_AUD": "aud-value",
    "BATTUTA_PRIVATE_ARTIFACT_BASE_URL": BASE_URL,
}


class Wrangler:
    """Stands in for runner.run: records each call, reads the generated config, and can fail one step."""

    def __init__(self):
        self.calls = []
        self.fail_step = None
        self.fail_text = "boom"
        self.status_at_deploy = None
        self.store = None

    def __call__(self, args, *, cwd, env=None, step):
        config = Path(cwd) / GENERATED_CONFIG
        if step == "wrangler deploy" and self.store is not None:
            self.status_at_deploy = self.store.get("sizing")["status"]
        self.calls.append({"args": list(args), "env": env, "step": step,
                           "config": json.loads(config.read_text()) if config.exists() else None})
        if step == self.fail_step:
            raise ArtifactError(f"{step} failed: {self.fail_text}")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    def steps(self):
        return [call["step"] for call in self.calls]


@pytest.fixture
def wrangler():
    fake = Wrangler()
    with patch("battuta_artifacts.runner.run", side_effect=fake):
        yield fake


@pytest.fixture
def app(bundle, wrangler, monkeypatch):
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)
    result = bundle.init(*PRIVATE_APP)
    assert result.exit_code == 0, result.output
    built = bundle.build()  # The backend snapshot exists only from a build: version 2 is the first deployable draft.
    assert built.exit_code == 0, built.output
    wrangler.calls.clear()
    wrangler.store = bundle.store
    return bundle


def publish(app, *extra):
    return app.command("publish", "--project", "procurement", "--artifact", "sizing", *extra)


def rollback(app, target):
    return app.command("rollback", "--project", "procurement", "--artifact", "sizing", "--to", str(target))


def deploy_call(wrangler):
    return next(call for call in wrangler.calls if call["step"] == "wrangler deploy")


def test_publish_deploys_tagged_version_before_publishing_it(app, wrangler):
    result = publish(app)

    assert result.exit_code == 0, result.output
    assert wrangler.steps() == ["pnpm install", "wrangler deploy"]
    deploy = deploy_call(wrangler)
    assert deploy["args"][-4:] == ["--tag", "v2", "--message", "sizing v2"]
    assert wrangler.status_at_deploy == "draft"
    assert app.store.get("sizing")["status"] == "published"
    assert app.store.get("sizing")["served_version"] == 2
    assert deploy["env"]["CLOUDFLARE_API_TOKEN"] == TOKEN
    assert deploy["env"]["CLOUDFLARE_ACCOUNT_ID"] == ACCOUNT
    assert deploy["env"]["WRANGLER_SEND_METRICS"] == "false"
    assert "WRANGLER_OUTPUT_FILE_PATH" not in deploy["env"]
    assert deploy["config"]["routes"] == ["artifacts.example.test/artifacts/a/sizing/api/*"]
    assert deploy["config"]["services"][0]["props"]["appId"] == "sizing"
    assert deploy["config"]["name"] == WORKER


def test_deploy_failure_keeps_the_version_draft_and_redacts_the_token(app, wrangler):
    wrangler.fail_step = "wrangler deploy"
    wrangler.fail_text = f"Authentication failed for {TOKEN}"

    result = publish(app, "--json")

    assert result.exit_code == 7, result.output
    error = json.loads(result.output)["error"]
    assert error["code"] == "DEPLOY_FAILED"
    assert TOKEN not in result.output
    assert "***" in error["message"]
    item = app.store.get("sizing")
    assert (item["status"], item["served_version"], item["latest_version"]) == ("draft", None, 2)


def test_failed_deploy_of_a_new_build_leaves_the_served_version_unchanged(app, wrangler):
    assert publish(app).exit_code == 0
    assert app.build().exit_code == 0
    wrangler.calls.clear()
    wrangler.fail_step = "wrangler deploy"

    result = publish(app)

    assert result.exit_code == 7, result.output
    item = app.store.get("sizing")
    assert (item["served_version"], item["latest_version"]) == (2, 3)
    assert item["serving"]["root"] == app.store.version("sizing", 2)["root"]


@pytest.mark.parametrize("name", list(ENV))
def test_missing_setting_refuses_publish_before_any_runner_call(app, wrangler, monkeypatch, name):
    monkeypatch.delenv(name)

    result = publish(app, "--json")

    assert result.exit_code != 0, result.output
    assert wrangler.calls == []
    item = app.store.get("sizing")
    assert (item["status"], item["served_version"]) == ("draft", None)


@pytest.mark.parametrize("flags", [("--public",), ("--public", "--subdomain", "blog"), ("--subdomain", "blog")])
def test_private_app_cannot_be_made_public(app, wrangler, flags):
    result = publish(app, *flags)

    assert result.exit_code == 2, result.output
    assert wrangler.calls == []
    item = app.store.get("sizing")
    assert (item["is_public"], item["status"]) == (0, "draft")


def test_already_published_newest_version_runs_no_wrangler_command(app, wrangler):
    assert publish(app).exit_code == 0
    wrangler.calls.clear()

    result = publish(app)

    assert result.exit_code == 0, result.output
    assert wrangler.calls == []


def test_rollback_activates_the_tagged_version_it_serves(app, wrangler):
    assert publish(app).exit_code == 0
    assert app.build().exit_code == 0
    assert publish(app).exit_code == 0
    wrangler.calls.clear()

    result = rollback(app, 2)

    assert result.exit_code == 0, result.output
    assert wrangler.steps() == ["pnpm install", "wrangler versions deploy"]
    activation = wrangler.calls[1]
    assert activation["args"] == ["pnpm", "exec", "wrangler", "versions", "deploy", "--version-tag", "v2@100%",
                                  "--name", WORKER, "--yes"]
    assert activation["env"]["CLOUDFLARE_API_TOKEN"] == TOKEN
    assert app.store.get("sizing")["served_version"] == 2


def test_failed_activation_fails_rollback_and_keeps_the_served_version(app, wrangler):
    assert publish(app).exit_code == 0
    assert app.build().exit_code == 0
    assert publish(app).exit_code == 0
    wrangler.calls.clear()
    wrangler.fail_step = "wrangler versions deploy"
    wrangler.fail_text = f"version v1 not found for {TOKEN}"

    result = rollback(app, 2)

    assert result.exit_code == 7, result.output
    assert "rebuild and publish" in result.output
    assert TOKEN not in result.output
    assert wrangler.steps() == ["pnpm install", "wrangler versions deploy"]
    assert app.store.get("sizing")["served_version"] == 3


class FakeCloudflare:
    """Zones, Worker routes and scripts in memory; records each delete and the registry state at that moment."""

    def __init__(self, *, zones=None, routes=None, script_missing=False, error=None):
        self.zones = [SimpleNamespace(id="zone-short", name="example.test"),
                      SimpleNamespace(id="zone-long", name="artifacts.example.test")] if zones is None else zones
        self.routes = routes if routes is not None else {
            "zone-long": [SimpleNamespace(id="route-app", pattern="x", script=WORKER),
                          SimpleNamespace(id="route-other", pattern="y", script="battuta-other")],
            "zone-short": [SimpleNamespace(id="route-short", pattern="z", script=WORKER)],
        }
        self.script_missing = script_missing
        self.error = error
        self.route_deletes = []
        self.script_deletes = []
        self.snapshots = []
        self.store = None
        self.client = SimpleNamespace(
            zones=SimpleNamespace(list=self._zones),
            workers=SimpleNamespace(
                routes=SimpleNamespace(list=self._routes, delete=self._delete_route),
                scripts=SimpleNamespace(delete=self._delete_script)))

    def _zones(self):
        return list(self.zones)

    def _routes(self, *, zone_id):
        if self.error is not None:
            raise self.error
        return list(self.routes.get(zone_id, []))

    def _delete_route(self, route_id, *, zone_id):
        self.route_deletes.append((route_id, zone_id))

    def _delete_script(self, name, *, account_id):
        self.snapshots.append(sorted(item["slug"] for item in self.store.list()) if self.store else None)
        if self.script_missing:
            request = httpx.Request("DELETE", "https://api.cloudflare.test")
            raise NotFoundError("not found", response=httpx.Response(404, request=request), body=None)
        self.script_deletes.append((name, account_id))


@pytest.fixture
def cloud(app, monkeypatch):
    fake = FakeCloudflare()
    fake.store = app.store
    monkeypatch.setattr(cli_module, "cloudflare_client", lambda credentials: fake.client)
    return fake


def deregister(app, *args):
    return app.command("deregister", *args)


def test_deregister_deletes_only_matching_routes_in_longest_suffix_zone_then_the_script(app, cloud):
    result = deregister(app, "sizing")

    assert result.exit_code == 0, result.output
    assert cloud.route_deletes == [("route-app", "zone-long")]
    assert cloud.script_deletes == [(WORKER, ACCOUNT)]
    with pytest.raises(NotFound):
        app.store.get("sizing")


def test_deregister_treats_a_missing_script_as_already_gone(app, cloud):
    cloud.script_missing = True

    result = deregister(app, "sizing")

    assert result.exit_code == 0, result.output
    with pytest.raises(NotFound):
        app.store.get("sizing")


@pytest.mark.parametrize("failure", ["no_zone", "cloudflare_error", "missing_token"])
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


def test_project_deregister_tears_down_every_private_app_before_removing_any(app, cloud):
    second = app.command("init", "ledger", "--project", "procurement", "--title", "Ledger", "--description", "D",
                         *PRIVATE_APP)
    assert second.exit_code == 0, second.output

    result = app.command("deregister-project", "procurement")

    assert result.exit_code == 0, result.output
    assert len(cloud.script_deletes) == 2
    assert cloud.snapshots == [["ledger", "sizing"], ["ledger", "sizing"]]
    assert app.store.list() == []


def test_project_deregister_keeps_every_app_when_one_teardown_fails(app, cloud):
    app.command("init", "ledger", "--project", "procurement", "--title", "Ledger", "--description", "D",
                *PRIVATE_APP)
    original = cloud._delete_script

    def fail_second(name, *, account_id):
        if name == WORKER:
            raise CloudflareError("denied")
        original(name, account_id=account_id)

    cloud.client.workers.scripts.delete = fail_second

    result = app.command("deregister-project", "procurement", "--json")

    assert result.exit_code == 8, result.output
    assert sorted(item["slug"] for item in app.store.list()) == ["ledger", "sizing"]
