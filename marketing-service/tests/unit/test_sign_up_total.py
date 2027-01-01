"""The landing page's sign-up total for a named project. The project's ads.landing_slug comes from `battuta-project ads show
--json` and the app's D1 database ID from `battuta-artifact show --json`; both commands are fakes on PATH here. One fixed
COUNT query runs with the read-only token. Real SQLite stands in for D1 (FakeD1), so the counts, the case-insensitive email
uniqueness and a missing table are SQLite's own. Every failure is unreadable, never 0. The home folder is temporary, and
no socket opens."""

import json
import re
import sqlite3
from datetime import date

import pytest
from fakes import campaign_row, make_app_database, write_settings_file

from battuta_marketing import env_file, landing, tools
from battuta_marketing.d1 import D1Error

pytestmark = pytest.mark.usefixtures("no_sockets")

ADS_ID = "123-456-7890"
WINDOW = {"date_range_start": "2026-12-01", "date_range_end": "2026-12-31"}
ACCOUNT_ID = "acct-test-0001"
READ_TOKEN = "read-only-token-test"
PUBLISH_TOKEN = "publishing-token-test"
PROJECT = "sample-shop"
SLUG = "sample-landing"
DATABASE_ID = "db-sample"


class World:
    """The fake battuta commands, the fake D1 databases and the private settings file of one test."""

    def __init__(self, d1_database, tmp_path, commands) -> None:
        self.d1 = d1_database
        self.tmp = tmp_path
        self.commands = commands

    def keys(self, account: bool = True, token: bool = True) -> None:
        lines = []
        if account:
            lines.append(f"BATTUTA_CLOUDFLARE_ACCOUNT_ID={ACCOUNT_ID}")
        if token:
            lines.append(f"BATTUTA_CLOUDFLARE_D1_READ_TOKEN={READ_TOKEN}")
        write_settings_file(lines)
        env_file.load()

    def app(self, project=PROJECT, slug=SLUG, database_id=DATABASE_ID, sign_ups=(), tables=True) -> str:
        """A project whose landing slug is linked to an app database holding the given sign-ups."""
        self.commands.link(project, slug, database_id)
        self.d1.databases[database_id] = make_app_database(
            self.tmp / f"{database_id}.sqlite3", sign_ups, sign_ups_table=tables
        )
        return project


@pytest.fixture
def world(d1_database, tmp_path, commands, monkeypatch) -> World:
    # The publishing key is set in the environment: the read must never use it.
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", PUBLISH_TOKEN)
    return World(d1_database, tmp_path, commands)


def test_two_projects_sharing_one_ad_account_each_get_their_own_total(world, fake_google):
    world.keys()
    world.app(project="sample-shop", slug="sample-landing", database_id="db-sample", sign_ups=["ann@x.test", "bob@x.test"])
    world.app(
        project="sample-shop-b",
        slug="air-landing",
        database_id="db-sample-b",
        sign_ups=["cy@x.test", "dee@x.test", "eve@x.test"],
    )
    fake_google.rows = [campaign_row(1, "Desk lamp - UK", "ENABLED"), campaign_row(2, "Table lamp - UK", "ENABLED")]

    totals = {
        name: tools.call_tool("ads_sign_up_count", {"customer_id": ADS_ID, **WINDOW, "project": name})[
            "landing_page_sign_ups"
        ]["sign_ups"]
        for name in ("sample-shop", "sample-shop-b")
    }

    assert totals == {"sample-shop": 2, "sample-shop-b": 3}
    assert [call["database_id"] for call in world.d1.calls] == ["db-sample", "db-sample-b"]


def test_each_total_is_read_with_the_read_token_and_the_account_id(world):
    world.keys()
    world.app(sign_ups=["ann@x.test"])

    assert landing.read_sign_ups(PROJECT, None).sign_ups == 1

    [call] = world.d1.calls
    assert (call["account_id"], call["token"], call["database_id"]) == (ACCOUNT_ID, READ_TOKEN, DATABASE_ID)
    assert call["token"] != PUBLISH_TOKEN


def test_the_battuta_commands_are_run_with_argument_lists_and_read_only_arguments(world):
    world.keys()
    world.app(sign_ups=["ann@x.test"])

    landing.read_sign_ups(PROJECT, None)

    assert world.commands.project.calls == [["ads", "show", "--json", "--", PROJECT]]
    assert world.commands.artifact.calls == [["show", "--json", "--", SLUG]]


def test_a_start_date_counts_only_sign_ups_made_on_or_after_it(world):
    world.keys()
    world.app(
        sign_ups=[
            ("early@x.test", "2026-11-30 23:59:59"),
            ("start@x.test", "2026-12-01 00:00:00"),
            ("late@x.test", "2026-12-15 09:30:00"),
        ]
    )

    result = landing.read_sign_ups(PROJECT, date(2026, 12, 1))

    assert result.sign_ups == 2
    assert result.window == "from 2026-12-01"


@pytest.mark.parametrize(
    "spellings",
    [("Ann@Example.com", "ann@example.com"), ("ANN@EXAMPLE.COM", "Ann@example.COM")],
    ids=["mixed-then-lower", "upper-then-mixed"],
)
def test_a_repeated_email_in_any_letter_case_counts_once(world, spellings):
    world.keys()
    world.app(sign_ups=list(spellings))

    assert landing.read_sign_ups(PROJECT, None).sign_ups == 1


def test_the_sign_ups_table_refuses_a_second_spelling_of_an_email(tmp_path):
    path = make_app_database(tmp_path / "app.sqlite3", ["Ann@Example.com"])
    connection = sqlite3.connect(path)
    try:
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("INSERT INTO sign_ups (email) VALUES (?)", ("ann@example.com",))
    finally:
        connection.close()


def test_the_count_query_is_one_fixed_text_and_never_names_an_email(world):
    world.keys()
    world.app(sign_ups=["ann@x.test"])

    landing.read_sign_ups(PROJECT, None)
    landing.read_sign_ups(PROJECT, date(2026, 12, 1))

    all_time, since = world.d1.calls
    assert all_time["sql"] == "SELECT COUNT(*) AS total FROM sign_ups"
    assert all_time["params"] == []
    assert since["sql"] == "SELECT COUNT(*) AS total FROM sign_ups WHERE created_at >= ?"
    assert since["params"] == ["2026-12-01"]
    assert not any(re.search("email", call["sql"], re.IGNORECASE) for call in world.d1.calls)


def test_the_reading_returns_the_total_and_no_email(world):
    world.keys()
    world.app(sign_ups=["ann@x.test", "bob@x.test"])

    result = landing.read_sign_ups(PROJECT, None).model_dump(mode="json")

    assert result["sign_ups"] == 2
    assert "@x.test" not in json.dumps(result)


# Each arrangement sets up one missing piece and returns the project name to read. The flag says whether the query is
# sent: a failure before the query must never reach D1.


def _ready(world, **keys) -> str:
    world.keys(**keys)
    return world.app()


def _unknown_project(world):
    world.keys()
    return "nobody"


def _path_like_project(world):
    _ready(world)
    return f"../{PROJECT}"


def _no_project_given(world):
    _ready(world)
    return None


def _project_command_missing(world):
    _ready(world)
    world.commands.project.remove()
    return PROJECT


def _project_command_fails(world):
    _ready(world)
    world.commands.project.answer(f"ads show --json -- {PROJECT}", code=1, stderr="raw detail")
    return PROJECT


def _project_output_not_json(world):
    _ready(world)
    world.commands.project.answer(f"ads show --json -- {PROJECT}", stdout="not json")
    return PROJECT


def _project_has_no_ads_section(world):
    _ready(world)
    world.commands.project.answer(f"ads show --json -- {PROJECT}", stdout=json.dumps({"project": PROJECT}))
    return PROJECT


def _project_has_no_landing_slug(world):
    _ready(world)
    shown = {"project": PROJECT, "ads": {"customer_id": ADS_ID}}
    world.commands.project.answer(f"ads show --json -- {PROJECT}", stdout=json.dumps(shown))
    return PROJECT


def _project_answers_for_another_project(world):
    _ready(world)
    shown = {"project": "sample-shop-b", "ads": {"customer_id": ADS_ID, "landing_slug": SLUG}}
    world.commands.project.answer(f"ads show --json -- {PROJECT}", stdout=json.dumps(shown))
    return PROJECT


def _artifact_command_missing(world):
    _ready(world)
    world.commands.artifact.remove()
    return PROJECT


def _artifact_command_fails(world):
    _ready(world)
    world.commands.artifact.answer(f"show --json -- {SLUG}", code=1, stderr="raw detail")
    return PROJECT


def _artifact_output_not_json(world):
    _ready(world)
    world.commands.artifact.answer(f"show --json -- {SLUG}", stdout="{")
    return PROJECT


def _artifact_has_no_database_id(world):
    _ready(world)
    world.commands.link(PROJECT, SLUG, None)
    return PROJECT


def _database_unknown_to_d1(world):
    _ready(world)
    del world.d1.databases[DATABASE_ID]
    return PROJECT


def _sign_ups_table_missing(world):
    world.keys()
    world.app(tables=False)
    return PROJECT


def _query_refused(world):
    _ready(world)
    world.d1.error = D1Error("HTTP 403")
    return PROJECT


def _missing_account_id(world):
    _ready(world, account=False)
    return PROJECT


def _missing_read_token(world):
    _ready(world, token=False)
    return PROJECT


@pytest.mark.parametrize(
    "arrange, reaches_d1",
    [
        pytest.param(_no_project_given, False, id="no-project-given"),
        pytest.param(_unknown_project, False, id="unknown-project"),
        pytest.param(_path_like_project, False, id="path-like-project"),
        pytest.param(_project_command_missing, False, id="battuta-project-missing"),
        pytest.param(_project_command_fails, False, id="battuta-project-fails"),
        pytest.param(_project_output_not_json, False, id="battuta-project-not-json"),
        pytest.param(_project_has_no_ads_section, False, id="no-ads-section"),
        pytest.param(_project_has_no_landing_slug, False, id="no-landing-slug"),
        pytest.param(_project_answers_for_another_project, False, id="answer-for-another-project"),
        pytest.param(_artifact_command_missing, False, id="battuta-artifact-missing"),
        pytest.param(_artifact_command_fails, False, id="no-registry-entry"),
        pytest.param(_artifact_output_not_json, False, id="battuta-artifact-not-json"),
        pytest.param(_artifact_has_no_database_id, False, id="no-database-id"),
        pytest.param(_missing_account_id, False, id="missing-account-id"),
        pytest.param(_missing_read_token, False, id="missing-read-token"),
        pytest.param(_database_unknown_to_d1, True, id="database-unknown-to-d1"),
        pytest.param(_sign_ups_table_missing, True, id="missing-sign-ups-table"),
        pytest.param(_query_refused, True, id="query-refused"),
    ],
)
def test_a_missing_piece_reads_unreadable_and_never_zero(world, arrange, reaches_d1):
    project = arrange(world)

    result = landing.read_sign_ups(project, None).model_dump(mode="json")

    assert result["status"] == "UNREADABLE"
    assert result["sign_ups"] is None
    assert result["read_error"]
    assert bool(world.d1.calls) is reaches_d1
    assert all(call["token"] == READ_TOKEN for call in world.d1.calls)
    shown = json.dumps(result)
    assert READ_TOKEN not in shown and PUBLISH_TOKEN not in shown


def test_a_failing_command_error_text_is_never_shown(world):
    _project_command_fails(world)

    result = landing.read_sign_ups(PROJECT, None).model_dump(mode="json")

    assert result["status"] == "UNREADABLE"
    assert "raw detail" not in json.dumps(result)


def test_a_command_that_runs_too_long_is_unreadable_and_not_zero(world, monkeypatch):
    _ready(world)
    monkeypatch.setattr(landing, "CLI_TIMEOUT_SECONDS", 0.5)
    world.commands.project.answer(f"ads show --json -- {PROJECT}", sleep=30)

    result = landing.read_sign_ups(PROJECT, None).model_dump(mode="json")

    assert result["status"] == "UNREADABLE"
    assert result["sign_ups"] is None
    assert world.d1.calls == []


@pytest.mark.parametrize("ads", [None, {"customer_id": ADS_ID}], ids=["no-ads-section", "no-landing-slug"])
def test_a_project_without_a_landing_slug_reads_as_before_with_only_its_sign_ups_unreadable(
    world, fake_google, ads
):
    world.keys()
    shown = {"project": PROJECT} if ads is None else {"project": PROJECT, "ads": ads}
    world.commands.project.answer(f"ads show --json -- {PROJECT}", stdout=json.dumps(shown))
    fake_google.rows = [campaign_row(1, "Desk lamp - UK", "ENABLED", conversions=2.0)]

    sign_up = tools.call_tool("ads_sign_up_count", {"customer_id": ADS_ID, **WINDOW, "project": PROJECT})
    spend = tools.call_tool("ads_spend", {"customer_id": ADS_ID, **WINDOW})

    assert sign_up["campaigns"][0]["google_recorded_conversions"] == 2.0
    assert sign_up["landing_page_sign_ups"]["status"] == "UNREADABLE"
    assert "campaigns" in spend
    assert world.d1.calls == []
