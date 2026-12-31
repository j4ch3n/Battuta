"""A project's sign-up total, counted in its landing page's app database with the read-only D1 token.

The chain: the explicit project name gives its ads.landing_slug from `battuta-project ads show --json`; the slug gives the
app's D1 database ID from `battuta-artifact show --json`; one fixed COUNT query then runs on that database. Both commands
run as argument lists with a timeout, never through a shell, and are read only. The query returns only the total. Every
failure is returned as UNREADABLE with a short reason, never as 0, and a command's own error text is never shown. Google's
conversions are never used in its place.
"""

import json
import subprocess
from datetime import date

from battuta_marketing import d1, settings
from battuta_marketing.d1_queries import ALL_TIME_SQL, SINCE_SQL
from battuta_marketing.results import LandingSignUps, Status

PROJECT_CLI = "battuta-project"
ARTIFACT_CLI = "battuta-artifact"
CLI_TIMEOUT_SECONDS = 30
ALL_TIME = "all time (no start date given)"


class _Unreadable(Exception):
    """The total cannot be read. The message is a short reason, and names no credential or command error text."""


def read_sign_ups(project: str | None, start_date: date | None) -> LandingSignUps:
    """The project's sign-up total, for all time or from start_date. A failed read is returned, not raised."""
    window = ALL_TIME if start_date is None else f"from {start_date.isoformat()}"
    try:
        total = _total(project, start_date)
    except _Unreadable as error:
        return LandingSignUps(
            status=Status.UNREADABLE,
            sign_ups=None,
            window=window,
            read_error=str(error),
            message=(
                "The landing page's sign-up total could not be read, so it is not known. Google's conversions are not "
                "used in its place."
            ),
        )
    return LandingSignUps(
        status=Status.READ,
        sign_ups=total,
        window=window,
        message="The sign-up total of the project's landing page. It is not Google's conversions.",
    )


def _total(project: str | None, start_date: date | None) -> int:
    if project is None or not project.strip():
        raise _Unreadable("no project was named")
    name = project.strip()
    if name.startswith(".") or any(char in name for char in ("/", "\\", "\x00")):
        raise _Unreadable(f"unknown project {name!r}")
    database_id = _database_id(_landing_slug(name))
    limits = settings.load()
    if not limits.cloudflare_account_id:
        raise _Unreadable(f"{settings.CLOUDFLARE_ACCOUNT_VARIABLE} is not set")
    if not limits.cloudflare_read_token:
        raise _Unreadable(f"{settings.CLOUDFLARE_READ_TOKEN_VARIABLE} is not set")
    sql, params = (ALL_TIME_SQL, []) if start_date is None else (SINCE_SQL, [start_date.isoformat()])
    try:
        rows = d1.query(limits.cloudflare_account_id, limits.cloudflare_read_token, database_id, sql, params)
    except d1.D1Error as error:
        raise _Unreadable(f"the count could not be read ({error})") from None
    return _count(rows)


def _run_json(argv: list[str], what: str) -> dict:
    """Runs one battuta command and returns its JSON object. Every failure is an _Unreadable with a short reason."""
    try:
        completed = subprocess.run(argv, capture_output=True, check=False, timeout=CLI_TIMEOUT_SECONDS)
    except FileNotFoundError:
        raise _Unreadable(f"{argv[0]} is not installed or not on PATH") from None
    except subprocess.TimeoutExpired:
        raise _Unreadable(f"{argv[0]} did not answer within {CLI_TIMEOUT_SECONDS} seconds") from None
    except OSError as error:
        raise _Unreadable(f"{argv[0]} could not run ({type(error).__name__})") from None
    if completed.returncode != 0:
        raise _Unreadable(f"{what} could not be read: {argv[0]} exited with status {completed.returncode}")
    try:
        payload = json.loads(completed.stdout)
    except ValueError:
        raise _Unreadable(f"{argv[0]} printed no readable JSON") from None
    if not isinstance(payload, dict):
        raise _Unreadable(f"{argv[0]} printed no readable JSON object")
    return payload


def _landing_slug(name: str) -> str:
    """The project's ads.landing_slug, from its link. A project without a landing page is unreadable, never guessed."""
    payload = _run_json([PROJECT_CLI, "ads", "show", "--json", "--", name], "the project")
    if payload.get("project") != name:
        raise _Unreadable(f"{PROJECT_CLI} answered for a different project")
    ads = payload.get("ads")
    slug = ads.get("landing_slug") if isinstance(ads, dict) else None
    if not isinstance(slug, str) or not slug.strip():
        raise _Unreadable(f"project {name!r} has no landing_slug")
    return slug.strip()


def _database_id(slug: str) -> str:
    """The D1 database ID the artifact registry binds to the landing slug, from the artifact's own JSON."""
    if slug.startswith("-"):
        raise _Unreadable(f"the landing_slug {slug!r} is not an artifact slug")
    payload = _run_json([ARTIFACT_CLI, "show", "--json", "--", slug], "the app's database")
    artifact = payload.get("artifact")
    database_id = artifact.get("d1_database_id") if isinstance(artifact, dict) else None
    if not isinstance(database_id, str) or not database_id.strip():
        raise _Unreadable(f"the artifact with the landing_slug {slug!r} has no database ID")
    return database_id.strip()


def _count(rows: list[dict]) -> int:
    if len(rows) != 1 or not isinstance(rows[0], dict):
        raise _Unreadable("the count returned no single row")
    total = rows[0].get("total")
    if isinstance(total, bool) or not isinstance(total, int) or total < 0:
        raise _Unreadable("the count is not a whole number")
    return total
