import sqlite3
import subprocess
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, call, patch

import pytest

from battuta_artifacts.gateways import load_gateways, resource_path
from battuta_artifacts.palette import project_colour
from battuta_artifacts.registry import ArtifactError
from battuta_artifacts.vendors import select_vendors

SOURCE = Path(__file__).parents[2] / "src/battuta_artifacts"
APP_OPTIONS = ("--kind", "app")
VENDOR_OPTIONS = ("--vendor", "mermaid", "--vendor", "chartjs")
SIGN_UPS_SQL = """CREATE TABLE sign_ups (
  id INTEGER PRIMARY KEY,
  email TEXT NOT NULL UNIQUE COLLATE NOCASE,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


@pytest.fixture
def install():
    with patch("battuta_artifacts.runner.run", return_value=subprocess.CompletedProcess([], 0, "", "")) as run:
        yield run


@pytest.fixture
def cloudflare():
    """Public settings and a host check; `taken` answers whether the host is held by something else."""
    settings = SimpleNamespace(domain="example.test")
    with patch("battuta_artifacts.cli.public_client", return_value=(settings, MagicMock(name="Cloudflare"))), \
            patch("battuta_artifacts.cli.host_taken", return_value=False) as taken:
        yield taken


def test_app_init_writes_the_fixed_starter_files_with_shared_theme_and_fonts(bundle, install):
    result = bundle.init(*APP_OPTIONS)

    assert result.exit_code == 0, result.output
    directory = bundle.directory
    assert (directory / "package.json").read_bytes() == (SOURCE / "starters/app/package.json").read_bytes()
    assert (directory / "cloudflare.config.ts").is_file()
    assert (directory / "src/theme.css").read_bytes() == (SOURCE / "assets/theme.css").read_bytes()
    assert (directory / "public/fonts.js").read_bytes() == (SOURCE / "starter/fonts.js").read_bytes()
    assert (directory / "public/favicon.svg").read_bytes() == (SOURCE / "assets/favicon.svg").read_bytes()
    assert not (directory / "node_modules").exists()


def test_app_init_sets_the_project_colour_in_project_css(bundle, install):
    result = bundle.init(*APP_OPTIONS)

    assert result.exit_code == 0, result.output
    colour = project_colour("procurement")
    css = (bundle.directory / "src/project.css").read_text()
    assert colour["paint"] in css and colour["ink"] in css
    assert '@import "./project.css" layer(base);' in (bundle.directory / "src/styles.css").read_text()


@pytest.mark.parametrize("args", [(), ("--gateway", "gdrive")], ids=["no-gateway", "gdrive"])
def test_app_init_copies_gateway_types_per_bound_gateway(bundle, install, args):
    result = bundle.init(*APP_OPTIONS, *args)

    assert result.exit_code == 0, result.output
    gateways = bundle.directory / "src/gateways"
    if not args:
        assert not gateways.exists()
        return
    types = resource_path(load_gateways()["gdrive"].types)
    assert (gateways / "gdrive.d.ts").read_bytes() == types.read_bytes()


def test_auth_starter_files_are_copied_only_with_the_auth_gateway(bundle, install, cloudflare):
    result = bundle.init(*APP_OPTIONS, "--gateway", "auth", "--subdomain", "sizing-site")

    assert result.exit_code == 0, result.output
    for relative in ("src/routes/api/auth/$.ts", "src/server/auth.ts", "src/components/SignIn.tsx",
                     "src/components/SignInScreen.tsx", "src/routeTree.gen.ts"):
        assert (bundle.directory / relative).read_bytes() == (SOURCE / "starters/auth" / relative).read_bytes()
    assert (bundle.directory / "src/gateways/auth.d.ts").read_bytes() == resource_path(
        load_gateways()["auth"].types).read_bytes()


def test_gdrive_app_init_has_no_auth_starter_files(bundle, install):
    result = bundle.init(*APP_OPTIONS)

    assert result.exit_code == 0, result.output
    assert not (bundle.directory / "src/routes/api").exists()
    assert not (bundle.directory / "src/server/auth.ts").exists()


def test_auth_gateway_refuses_a_private_app_and_writes_nothing(bundle, install):
    result = bundle.init(*APP_OPTIONS, "--gateway", "auth")

    assert result.exit_code != 0, result.output
    assert "needs a public app" in result.output
    assert not bundle.directory.exists()
    assert bundle.store.list() == []
    install.assert_not_called()


def test_app_init_adds_vendor_packages_once_and_imports_their_styles(bundle, install):
    result = bundle.init(*APP_OPTIONS, *VENDOR_OPTIONS)

    assert result.exit_code == 0, result.output
    vendors = select_vendors(("mermaid", "chartjs"))
    install.assert_called_once_with(
        ["pnpm", "add", "--save-exact", *(f"{vendor.npm}@{vendor.version}" for vendor in vendors)],
        cwd=bundle.directory, step="pnpm add")
    styles = (bundle.directory / "src/styles.css").read_text()
    for vendor in vendors:
        assert (bundle.directory / f"src/vendor/{vendor.name}.css").read_bytes() == (
            SOURCE / "authoring" / vendor.style).read_bytes()
        assert f'@import "./vendor/{vendor.name}.css";' in styles
        for license_path in vendor.licenses:
            assert (bundle.directory / "public/licenses" / Path(license_path).name).is_file()
    assert styles.index('@import "./project.css"') < styles.index('@import "./vendor/')


def test_app_init_without_vendors_installs_the_frozen_lockfile(bundle, install):
    result = bundle.init(*APP_OPTIONS)

    assert result.exit_code == 0, result.output
    install.assert_called_once_with(["pnpm", "install", "--frozen-lockfile"], cwd=bundle.directory, step="pnpm install")


@pytest.mark.parametrize(
    "extra",
    [(), ("--subdomain", "sizing-site")],
    ids=["private", "public"],
)
def test_app_init_registers_package_json_entry_with_worker_and_visibility(bundle, install, cloudflare, extra):
    result = bundle.init(*APP_OPTIONS, "--gateway", "gdrive", *extra)

    assert result.exit_code == 0, result.output
    row = bundle.store.get("sizing")
    subdomain = extra[1] if extra else None
    assert (row["kind"], row["entry_path"], row["gateways"], row["worker_name"]) == (
        "app", "package.json", ["gdrive"], "battuta-app-sizing")
    assert (row["subdomain"], bool(row["is_public"])) == (subdomain, subdomain is not None)


def test_public_app_init_checks_the_host_against_its_own_worker(bundle, install, cloudflare):
    result = bundle.init(*APP_OPTIONS, "--subdomain", "sizing-site")

    assert result.exit_code == 0, result.output
    assert cloudflare.call_args.args[2] == "sizing-site.example.test"
    assert cloudflare.call_args.kwargs == {"owner": "battuta-app-sizing"}


@pytest.mark.parametrize(
    "args",
    [("--kind", "static"), ("--vendor", "mermaid", "--gateway", "gdrive"), ("--vendor", "mermaid", "--subdomain", "x-site"),
     ("--kind", "app", "--subdomain", "Bad_Name")],
    ids=["static-without-vendor", "gateway-with-static", "subdomain-with-static", "invalid-subdomain"],
)
def test_invalid_app_options_create_no_draft(bundle, install, cloudflare, args):
    result = bundle.init(*args)

    assert result.exit_code == 2, result.output
    assert not bundle.directory.exists()
    assert bundle.store.list() == []
    install.assert_not_called()


def test_taken_subdomain_is_a_conflict_that_writes_nothing(bundle, install, cloudflare):
    cloudflare.return_value = True

    result = bundle.init(*APP_OPTIONS, "--subdomain", "sizing-site")

    assert result.exit_code == 4, result.output
    assert not bundle.directory.exists()
    assert bundle.store.list() == []
    install.assert_not_called()


def test_install_failure_removes_draft_and_registry_row(bundle, install):
    install.side_effect = ArtifactError("pnpm install failed: lockfile is out of date")

    result = bundle.init(*APP_OPTIONS)

    assert result.exit_code == 2, result.output
    assert not bundle.directory.exists()
    assert bundle.store.list() == []


def test_vendor_install_failure_removes_draft_and_registry_row(bundle, install):
    install.side_effect = ArtifactError("pnpm add failed: network")

    result = bundle.init(*APP_OPTIONS, *VENDOR_OPTIONS)

    assert result.exit_code == 2, result.output
    assert not bundle.directory.exists()
    assert bundle.store.list() == []


def test_too_long_worker_name_is_refused_before_creating_a_draft(bundle, install):
    result = bundle.init(*APP_OPTIONS, "--slug", "a" * 52)

    assert result.exit_code == 2, result.output
    assert not bundle.directory.exists()
    assert bundle.store.list() == []
    install.assert_not_called()


def test_database_option_adds_migrations_database_module_and_type(bundle, install):
    result = bundle.init(*APP_OPTIONS, "--database")

    assert result.exit_code == 0, result.output
    for relative in ("migrations/0001_init.sql", "src/server/db.ts", "src/database.d.ts"):
        assert (bundle.directory / relative).read_bytes() == (SOURCE / "starters/database" / relative).read_bytes()
    assert bundle.store.get("sizing")["has_database"] is True


def test_apps_without_the_database_option_have_no_database_files(bundle, install):
    result = bundle.init(*APP_OPTIONS)

    assert result.exit_code == 0, result.output
    assert not (bundle.directory / "migrations").exists()
    assert not (bundle.directory / "src/server/db.ts").exists()
    assert bundle.store.get("sizing")["has_database"] is False


def test_database_option_is_refused_for_static_pages_and_writes_nothing(bundle, install):
    result = bundle.init("--vendor", "mermaid", "--database")

    assert result.exit_code == 2, result.output
    assert "requires --kind app" in result.output
    assert not bundle.directory.exists()
    assert bundle.store.list() == []
    install.assert_not_called()


def test_storage_is_off_by_default_and_opt_in(bundle, install):
    result = bundle.init(*APP_OPTIONS, "--storage")

    assert result.exit_code == 0, result.output
    assert bundle.store.get("sizing")["has_storage"] is True


def test_apps_without_the_storage_option_have_no_storage(bundle, install):
    result = bundle.init(*APP_OPTIONS)

    assert result.exit_code == 0, result.output
    assert bundle.store.get("sizing")["has_storage"] is False


def test_storage_option_is_refused_for_static_pages_and_writes_nothing(bundle, install):
    result = bundle.init("--vendor", "mermaid", "--storage")

    assert result.exit_code == 2, result.output
    assert "requires --kind app" in result.output
    assert not bundle.directory.exists()
    assert bundle.store.list() == []
    install.assert_not_called()


FILE_ROUTE_FILES = ("src/routes/files/$.ts", "src/server/files.ts", "src/storage.d.ts", "src/client/files.ts")


def test_file_api_starter_files_are_copied_only_with_storage(bundle, install):
    result = bundle.init(*APP_OPTIONS, "--storage")

    assert result.exit_code == 0, result.output
    for relative in FILE_ROUTE_FILES:
        assert (bundle.directory / relative).read_bytes() == (SOURCE / "starters/storage" / relative).read_bytes()


def test_apps_without_storage_have_no_file_api_files(bundle, install):
    result = bundle.init(*APP_OPTIONS)

    assert result.exit_code == 0, result.output
    assert not any((bundle.directory / relative).exists() for relative in FILE_ROUTE_FILES)


def test_signups_option_adds_the_sign_ups_migration_after_the_init_migration(bundle, install):
    result = bundle.init(*APP_OPTIONS, "--database", "--signups")

    assert result.exit_code == 0, result.output
    migrations = bundle.directory / "migrations"
    assert sorted(path.name for path in migrations.iterdir()) == ["0001_init.sql", "0002_sign_ups.sql"]
    assert (migrations / "0002_sign_ups.sql").read_text() == SIGN_UPS_SQL
    assert (migrations / "0001_init.sql").read_bytes() == (SOURCE / "starters/database/migrations/0001_init.sql").read_bytes()


def test_signups_are_off_by_default_and_add_no_sign_ups_migration(bundle, install):
    result = bundle.init(*APP_OPTIONS, "--database")

    assert result.exit_code == 0, result.output
    migrations = bundle.directory / "migrations"
    assert sorted(path.name for path in migrations.iterdir()) == ["0001_init.sql"]
    assert (migrations / "0001_init.sql").read_bytes() == (SOURCE / "starters/database/migrations/0001_init.sql").read_bytes()


@pytest.mark.parametrize(
    "args",
    [("--vendor", "mermaid", "--signups"), ("--kind", "app", "--signups")],
    ids=["static-page", "app-without-database"],
)
def test_signups_without_app_and_database_is_refused_and_writes_nothing(bundle, install, args):
    result = bundle.init(*args)

    assert result.exit_code == 2, result.output
    assert "--signups requires" in result.output
    assert not bundle.directory.exists()
    assert bundle.store.list() == []
    install.assert_not_called()


def test_sign_ups_migration_rejects_case_variants_and_stores_utc_timestamps(bundle, install, tmp_path):
    result = bundle.init(*APP_OPTIONS, "--database", "--signups")
    assert result.exit_code == 0, result.output

    with closing(sqlite3.connect(tmp_path / "d1.sqlite3")) as database:
        for name in ("0001_init.sql", "0002_sign_ups.sql"):
            database.executescript((bundle.directory / "migrations" / name).read_text())
        database.execute("INSERT INTO sign_ups (email) VALUES (?)", ("Ann@Example.com",))
        with pytest.raises(sqlite3.IntegrityError):
            database.execute("INSERT INTO sign_ups (email) VALUES (?)", ("ann@example.com",))
        database.commit()

        assert database.execute("SELECT COUNT(*) FROM sign_ups").fetchone() == (1,)
        email, created_at = database.execute("SELECT email, created_at FROM sign_ups").fetchone()
    assert email == "Ann@Example.com"
    stamped = datetime.strptime(created_at, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    assert abs(datetime.now(timezone.utc) - stamped) < timedelta(minutes=1)
