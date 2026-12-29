"""Withdrawals that keep an app's D1 database or R2 bucket must name those stores on every failure after teardown."""

import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from battuta_artifacts import cli as cli_module
from battuta_artifacts.deploy import database_name
from battuta_artifacts.registry import CloudCleanupFailed, Conflict, NotFound, PublicSyncFailed

from .test_app_publish import STASH_ROUTES, cloud  # noqa: F401  (cloud is the shared fake-Cloudflare fixture)

WARNING = "Partial deletion: the files were deleted"


def create_kept_app(app, *, public=False):
    """A `stash` app with a D1 database and file storage; a plain withdrawal keeps both."""
    extra = ("--subdomain", "stash") if public else ()
    with patch("battuta_artifacts.cli.host_taken", return_value=False):
        created = app.command("init", "stash", "--project", "procurement", "--title", "Stash", "--description", "D",
                              "--vendor", "mermaid", "--kind", "app", "--gateway", "gdrive", "--storage", "--database",
                              *extra)
    assert created.exit_code == 0, created.output


def published_kept_app(app, cloud, *, public=False):
    """Publishes `stash` and returns the names a plain withdrawal would keep: its D1 database and R2 bucket."""
    create_kept_app(app, public=public)
    assert app.command("build", "--project", "procurement", "--artifact", "stash").exit_code == 0
    assert app.command("publish", "--project", "procurement", "--artifact", "stash").exit_code == 0
    record = app.store.get("stash")
    bucket = f"battuta-app-{record['id']}"
    cloud.buckets[bucket] = ["a.txt", "b/c.txt"]
    cloud.routes = {"zone-long": list(STASH_ROUTES)}
    return SimpleNamespace(bucket=bucket, database=f"{database_name('stash')} ({record['d1_database_id']})")


def add_foreign_app(app, cloud):
    """`other` belongs to project `legal` but its source lies under the procurement checkout."""
    root = app.project / "legal"
    (root / "code").mkdir(parents=True)
    procurement = app.registry.return_value.load.side_effect
    legal = SimpleNamespace(name="legal", root=root, code=root / "code")
    app.registry.return_value.load.side_effect = lambda name: legal if name == "legal" else procurement(name)
    created = app.command("init", "other", "--project", "legal", "--title", "Other", "--description", "D",
                          "--vendor", "mermaid", "--kind", "app", "--gateway", "gdrive", "--storage")
    assert created.exit_code == 0, created.output
    assert app.command("build", "--project", "legal", "--artifact", "other").exit_code == 0
    assert app.command("publish", "--project", "legal", "--artifact", "other").exit_code == 0
    other_bucket = f"battuta-app-{app.store.get('other')['id']}"
    cloud.buckets[other_bucket] = ["keep.txt"]
    return other_bucket


def failing_sync(store, settings, client):
    raise PublicSyncFailed("public sync failed")


# (a) PublicSyncFailed from sync_public names the kept D1 database and R2 bucket.
@pytest.mark.parametrize("command", [("deregister", "stash"), ("deregister-project", "procurement")],
                         ids=["deregister", "deregister-project"])
def test_public_sync_failure_names_the_kept_d1_database_and_r2_bucket(app, cloud, monkeypatch, command):
    kept = published_kept_app(app, cloud, public=True)
    monkeypatch.setattr(cli_module, "sync_public", failing_sync)

    result = app.command(*command, "--json")

    assert result.exit_code == 6, result.output
    message = json.loads(result.output)["error"]["message"]
    assert kept.database in message and kept.bucket in message


# (b) An ArtifactError other than PublicSyncFailed, raised after teardown, names the kept stores.
@pytest.mark.parametrize(("failure", "exit_code"), [("store", 4), ("public_client", 8)], ids=["store", "public-client"])
def test_other_artifact_error_after_teardown_names_the_kept_stores(app, cloud, monkeypatch, failure, exit_code):
    kept = published_kept_app(app, cloud, public=True)
    if failure == "store":
        def conflicting(self, slug, **kwargs):
            raise Conflict("revision moved")

        monkeypatch.setattr(cli_module.Registry, "deregister", conflicting)
    else:
        def unavailable():
            raise CloudCleanupFailed("App cleanup failed: credentials missing")

        monkeypatch.setattr(cli_module, "public_client", unavailable)

    result = app.command("deregister", "stash", "--json")

    assert result.exit_code == exit_code, result.output
    message = json.loads(result.output)["error"]["message"]
    assert kept.database in message and kept.bucket in message


# (c) sqlite3.Error from a store step after teardown names the kept stores.
@pytest.mark.parametrize(("command", "method"), [
    (("deregister", "stash"), "deregister"),
    (("deregister-project", "procurement"), "deregister_project"),
    (("deregister-project", "procurement"), "project_has_public"),
], ids=["deregister", "deregister-project", "deregister-project-check"])
def test_sqlite_error_after_teardown_names_the_kept_stores(app, cloud, monkeypatch, command, method):
    kept = published_kept_app(app, cloud)

    def locked(self, *args, **kwargs):
        raise sqlite3.Error("database is locked")

    monkeypatch.setattr(cli_module.Registry, method, locked)

    result = app.command(*command, "--json")

    assert result.exit_code == 5, result.output
    error = json.loads(result.output)["error"]
    assert error["code"] == "STORAGE_ERROR"
    assert kept.database in error["message"] and kept.bucket in error["message"]


# (d) An unhandled exception after teardown: ArtifactGroup writes only the deletion warning to stderr, so the
# kept stores are not named anywhere on that path.
def test_unhandled_error_after_teardown_names_the_kept_stores_on_stderr(app, cloud, monkeypatch):
    kept = published_kept_app(app, cloud)

    def broken(self, slug, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(cli_module.Registry, "deregister", broken)

    result = CliRunner().invoke(cli_module.main, ["deregister", "stash"])

    assert isinstance(result.exception, RuntimeError)
    assert kept.database in result.stderr and kept.bucket in result.stderr


# (e) A non-OSError from version-copy cleanup, after the deregistration commit, names the kept stores.
def test_version_copy_cleanup_error_after_commit_names_the_kept_stores(app, cloud, monkeypatch):
    kept = published_kept_app(app, cloud)

    def broken_cleanup(self, recorded):
        raise RuntimeError("cleanup broke")

    monkeypatch.setattr(cli_module.Registry, "_remove_version_copies", broken_cleanup)

    result = CliRunner().invoke(cli_module.main, ["deregister", "stash"])

    assert isinstance(result.exception, RuntimeError)
    with pytest.raises(NotFound):
        app.store.get("stash")  # The registration was committed before the cleanup failed.
    assert kept.database in result.stderr and kept.bucket in result.stderr


# (f) A public sync failure after --delete-data says the files were deleted, once.
def test_public_sync_failure_after_delete_data_says_the_files_were_deleted(app, cloud, monkeypatch):
    published_kept_app(app, cloud, public=True)
    bucket = f"battuta-app-{app.store.get('stash')['id']}"
    monkeypatch.setattr(cli_module, "sync_public", failing_sync)

    result = app.command("deregister", "stash", "--delete-data", "--json")

    assert result.exit_code == 6, result.output
    message = json.loads(result.output)["error"]["message"]
    assert message.count(WARNING) == 1 and "cannot be restored" in message
    assert cloud.bucket_deletes == [bucket]


# (g) --delete-data with another project's kept bucket: after a failure, both the deletion warning and the foreign
# kept-bucket message appear, each exactly once.
@pytest.mark.parametrize(("failure", "exit_code"), [("sync", 6), ("store", 5)], ids=["sync", "store"])
def test_delete_data_with_a_foreign_kept_bucket_reports_both_once(app, cloud, monkeypatch, failure, exit_code):
    published_kept_app(app, cloud, public=True)
    other_bucket = add_foreign_app(app, cloud)
    if failure == "sync":
        monkeypatch.setattr(cli_module, "sync_public", failing_sync)
    else:
        def locked(self, *args, **kwargs):
            raise sqlite3.Error("database is locked")

        monkeypatch.setattr(cli_module.Registry, "deregister_project", locked)

    result = app.command("deregister-project", "procurement", "--delete-data", "--json")

    assert result.exit_code == exit_code, result.output
    message = json.loads(result.output)["error"]["message"]
    assert message.count(WARNING) == 1
    assert message.count(f"{other_bucket} (owned by legal)") == 1
