"""Fakes for tests: the Google Ads client at AdLoop's client boundary, and Cloudflare D1 backed by real SQLite files.

No account, network call or credential is involved. Requests and rows use the google-ads v25 proto
types AdLoop pins, so a field the real client would reject is rejected here too. Of a query's WHERE
clause, only campaign.id and campaign.name equality are evaluated; the rest is returned unfiltered, so
a caller that needs one resource matches it itself.
"""

import itertools
import json
import re
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace

from google.ads.googleads.v25.common import types as common_types
from google.ads.googleads.v25.enums import types as enum_types
from google.ads.googleads.v25.services import types as service_types
from google.ads.googleads.v25.services.types import google_ads_service as gas

from battuta_marketing.d1 import D1Error

_ID_CLAUSE = re.compile(r"campaign\.id = (\d+)")
_NAME_CLAUSE = re.compile(r"campaign\.name = '((?:[^'\\]|\\.)*)'")
_FROM = re.compile(r"\bFROM (\w+)")
# The resource each mutate service creates: its row field and the noun in its resource name.
_CREATED = {
    "AdGroupCriterionService": ("ad_group_criterion", "adGroupCriteria"),
    "CampaignCriterionService": ("campaign_criterion", "campaignCriteria"),
    "AdGroupAdService": ("ad_group_ad", "adGroupAds"),
}
_PATH_NOUNS = {"campaign_path": "campaigns", "ad_group_path": "adGroups"}
# The row field and status enum of each mutate service whose existing rows a status update changes.
_STATUS_OF = {
    "AdGroupService": ("ad_group", enum_types.AdGroupStatusEnum.AdGroupStatus),
    "AdGroupAdService": ("ad_group_ad", enum_types.AdGroupAdStatusEnum.AdGroupAdStatus),
}
# The bidding strategy Google reports for each campaign bidding oneof the fake campaigns can hold.
_BIDDING_NAMES = {"target_spend": "TARGET_SPEND"}


class SocketBlocked(OSError):
    """A test tried to open a socket. No network is allowed in these tests."""


def _unescape(text: str) -> str:
    return re.sub(r"\\(.)", r"\1", text)


def _id_of(resource: str) -> int:
    """The ID at the end of a resource name such as customers/1/adGroups/555."""
    return int(resource.rsplit("/", 1)[-1])


def _proto_type(name: str):
    for module in (gas, service_types, common_types):
        if hasattr(module, name):
            return getattr(module, name)()
    raise AttributeError(name)


class _EnumValues:
    """One enum's values, as the google-ads client's enums object gives them."""

    def __init__(self, enum_cls):
        self._enum = enum_cls

    def _values(self):
        return getattr(self._enum, self._enum.__name__[: -len("Enum")])

    def __getattr__(self, name):
        return getattr(self._values(), name)

    def __getitem__(self, name):
        return getattr(self._values(), name)


_ENUMS = SimpleNamespace(
    **{name: _EnumValues(getattr(enum_types, name)) for name in dir(enum_types) if name.endswith("Enum")}
)


def _campaign_row(campaign: dict) -> gas.GoogleAdsRow:
    row = gas.GoogleAdsRow()
    row.campaign.id = campaign["id"]
    row.campaign.name = campaign["name"]
    row.campaign.status = campaign["status"]
    row.campaign.start_date_time = campaign["start_date_time"]
    row.campaign.end_date_time = campaign["end_date_time"]
    row.campaign.campaign_budget = campaign["budget"]
    row.campaign.bidding_strategy_type = campaign["bidding_strategy_type"]
    row.campaign.target_spend.cpc_bid_ceiling_micros = campaign["cpc_bid_ceiling_micros"]
    row.campaign.geo_target_type_setting.positive_geo_target_type = campaign["location_option"]
    row.campaign_budget.total_amount_micros = campaign["total_amount_micros"]
    return row


def _created_row(field: str, message, resource: str, **fixes) -> gas.GoogleAdsRow:
    """The row Google returns for a created resource: the create's fields, its resource name and any fixed fields."""
    row = gas.GoogleAdsRow()
    getattr(gas.GoogleAdsRow.pb(row), field).CopyFrom(type(message).pb(message))
    target = getattr(row, field)
    target.resource_name = resource
    for name, value in fixes.items():
        setattr(target, name, value)
    return row


class _GoogleAdsService:
    def __init__(self, owner: "FakeGoogleAds"):
        self._owner = owner

    def search(self, customer_id: str, query: str):
        self._owner.searches.append((customer_id, query))
        self._owner.calls.append("search")
        if self._owner.error is not None:
            raise self._owner.error
        if self._owner.fail_reads_after_write and "apply" in self._owner.calls:
            raise RuntimeError("UNAVAILABLE: Google did not answer the read")
        return iter(list(self._owner.rows) + self._owner.matching_rows(query))

    def geo_target_constant_path(self, geo_target_id: str) -> str:
        return f"geoTargetConstants/{geo_target_id}"

    def language_constant_path(self, language_id: str) -> str:
        return f"languageConstants/{language_id}"

    def mutate(self, request=None, **kwargs):
        owner = self._owner
        if request.validate_only:
            owner.calls.append("validate")
            if owner.reject_validation is not None:
                raise owner.reject_validation
            return gas.MutateGoogleAdsResponse()
        owner.calls.append("apply")
        response = owner.create_from_request(request)
        if owner.lose_response_after_apply:
            raise RuntimeError("DEADLINE_EXCEEDED: the response was lost after the change was applied")
        return response


class _Service:
    """Any other service. Its mutates are recorded and applied to the fake's campaigns and created rows."""

    def __init__(self, owner: "FakeGoogleAds", name: str):
        self._owner = owner
        self._name = name

    def __getattr__(self, attr: str):
        if attr in _PATH_NOUNS:
            noun = _PATH_NOUNS[attr]
            return lambda customer_id, entity_id: f"customers/{customer_id}/{noun}/{entity_id}"
        if attr.startswith("mutate_"):
            return lambda request=None, **kwargs: self._owner.mutate_service(self._name, request, kwargs)
        if attr == "generate_keyword_forecast_metrics":
            return lambda request=None, **kwargs: self._owner.forecast_response(request)
        raise AttributeError(attr)


class FakeGoogleAds:
    def __init__(self):
        self.rows: list = []
        self.error: Exception | None = None
        self.searches: list[tuple[str, str]] = []
        self.configs: list = []
        # Ordered Google calls: "search" (a read), "validate" (a dry run), "apply" (a live change), "forecast".
        self.calls: list[str] = []
        # Campaigns as Google holds them: dicts keyed by id, status, dates, budget resource and total micros.
        self.campaigns: list[dict] = []
        # Rows created by live mutates of ad groups, campaigns and ads, as (row field, row).
        self.created: list[tuple[str, gas.GoogleAdsRow]] = []
        # Metrics the keyword forecast returns, by KeywordForecastMetrics field name.
        self.forecast: dict = {}
        # The forecast requests sent, in order.
        self.forecast_requests: list = []
        self.reject_validation: Exception | None = None
        self.lose_response_after_apply = False
        # Reads fail once any live write has been sent, so a read-back after an apply fails and earlier reads do not.
        self.fail_reads_after_write = False
        self._ids = itertools.count(1001)

    def client_factory(self, config):
        self.configs.append(config)
        return self

    def get_service(self, name: str):
        if name == "GoogleAdsService":
            return _GoogleAdsService(self)
        return _Service(self, name)

    def get_type(self, name: str):
        return _proto_type(name)

    @property
    def enums(self):
        return _ENUMS

    def matching_rows(self, query: str) -> list:
        source = _FROM.search(query)
        if source is None or source.group(1) != "campaign":
            resource = source.group(1) if source else ""
            return [row for field, row in self.created if field == resource]
        id_clause, name_clause = _ID_CLAUSE.search(query), _NAME_CLAUSE.search(query)
        return [
            _campaign_row(campaign)
            for campaign in self.campaigns
            if (id_clause is None or str(campaign["id"]) == id_clause.group(1))
            and (name_clause is None or campaign["name"] == _unescape(name_clause.group(1)))
        ]

    def create_from_request(self, request) -> gas.MutateGoogleAdsResponse:
        """Creates what a live atomic mutate asks for. Each temporary resource (budget -1, campaign -2, ad group -3)
        must be created by an earlier operation in the same request, as Google requires."""
        customer_id = request.customer_id
        made: dict[str, str] = {}  # temporary resource name -> the resource Google created
        totals: dict[str, int] = {}  # budget resource -> total micros
        responses = []

        def resolve(temporary: str) -> str:
            if temporary not in made:
                raise ValueError(f"{temporary} is not created earlier in the request")
            return made[temporary]

        for operation in request.mutate_operations:
            kind = type(operation).pb(operation).WhichOneof("operation")
            if kind == "campaign_budget_operation":
                budget = operation.campaign_budget_operation.create
                resource = f"customers/{customer_id}/campaignBudgets/{next(self._ids)}"
                made[budget.resource_name] = resource
                totals[resource] = budget.total_amount_micros
                responses.append(("campaign_budget_result", resource))
            elif kind == "campaign_operation":
                campaign = operation.campaign_operation.create
                budget_resource = resolve(campaign.campaign_budget)
                campaign_id = next(self._ids)
                resource = f"customers/{customer_id}/campaigns/{campaign_id}"
                made[campaign.resource_name] = resource
                bidding = type(campaign).pb(campaign).WhichOneof("campaign_bidding_strategy")
                self.campaigns.append(
                    {
                        "id": campaign_id,
                        "name": campaign.name,
                        "status": campaign.status.name,
                        "start_date_time": campaign.start_date_time,
                        "end_date_time": campaign.end_date_time,
                        "budget": budget_resource,
                        "total_amount_micros": totals[budget_resource],
                        "bidding_strategy_type": _BIDDING_NAMES.get(bidding, "UNSPECIFIED"),
                        "cpc_bid_ceiling_micros": campaign.target_spend.cpc_bid_ceiling_micros,
                        "location_option": campaign.geo_target_type_setting.positive_geo_target_type.name,
                    }
                )
                responses.append(("campaign_result", resource))
            elif kind == "ad_group_operation":
                ad_group = operation.ad_group_operation.create
                campaign_resource = resolve(ad_group.campaign)
                ad_group_id = next(self._ids)
                resource = f"customers/{customer_id}/adGroups/{ad_group_id}"
                made[ad_group.resource_name] = resource
                row = _created_row("ad_group", ad_group, resource, id=ad_group_id, campaign=campaign_resource)
                self.created.append(("ad_group", row))
                responses.append(("ad_group_result", resource))
            elif kind == "campaign_criterion_operation":
                criterion = operation.campaign_criterion_operation.create
                campaign_resource = resolve(criterion.campaign)
                resource = f"customers/{customer_id}/campaignCriteria/{next(self._ids)}"
                row = _created_row("campaign_criterion", criterion, resource, campaign=campaign_resource)
                self.created.append(("campaign_criterion", row))
                responses.append(("campaign_criterion_result", resource))
            else:
                raise ValueError(f"the fake does not create {kind}")
        response = gas.MutateGoogleAdsResponse()
        for field, resource in responses:
            result = gas.MutateOperationResponse()
            getattr(result, field).resource_name = resource
            response.mutate_operation_responses.append(result)
        return response

    def mutate_service(self, service: str, request, kwargs: dict):
        if request is None:
            request = SimpleNamespace(
                customer_id=kwargs["customer_id"], operations=kwargs["operations"], validate_only=False
            )
        if request.validate_only:
            self.calls.append("validate")
            if self.reject_validation is not None:
                raise self.reject_validation
            return SimpleNamespace(results=[])
        self.calls.append("apply")
        names = [self._apply_operation(service, request.customer_id, operation) for operation in request.operations]
        if self.lose_response_after_apply:
            raise RuntimeError("DEADLINE_EXCEEDED: the response was lost after the change was applied")
        return SimpleNamespace(results=[SimpleNamespace(resource_name=name) for name in names])

    def _apply_operation(self, service: str, customer_id: str, operation) -> str:
        if service == "CampaignService":
            resource = operation.update.resource_name
            campaign = self._campaign(resource)
            campaign["status"] = enum_types.CampaignStatusEnum.CampaignStatus(operation.update.status).name
            return resource
        if service == "CampaignBudgetService":
            resource = operation.update.resource_name
            for campaign in self.campaigns:
                if campaign["budget"] == resource:
                    campaign["total_amount_micros"] = operation.update.total_amount_micros
            return resource
        if service in _STATUS_OF and operation.update.resource_name:
            field, status_enum = _STATUS_OF[service]
            resource = operation.update.resource_name
            row = self._created_row_of(field, resource)
            getattr(row, field).status = status_enum(operation.update.status).name
            return resource
        if service == "AdGroupAdService":
            ad_group_id = _id_of(operation.create.ad_group)
            ad_id = next(self._ids)
            resource = f"customers/{customer_id}/adGroupAds/{ad_group_id}~{ad_id}"
            row = _created_row("ad_group_ad", operation.create, resource)
            row.ad_group_ad.ad.id = ad_id
            self.created.append(("ad_group_ad", row))
            return resource
        if service in _CREATED:
            field, noun = _CREATED[service]
            resource = f"customers/{customer_id}/{noun}/{next(self._ids)}"
            self.created.append((field, _created_row(field, operation.create, resource)))
            return resource
        raise ValueError(f"the fake does not mutate {service}")

    def _created_row_of(self, field: str, resource: str) -> gas.GoogleAdsRow:
        for kind, row in self.created:
            if kind == field and getattr(row, field).resource_name == resource:
                return row
        raise ValueError(f"no {field} {resource} in the fake account")

    def _campaign(self, resource: str) -> dict:
        campaign_id = int(resource.rsplit("/", 1)[-1])
        for campaign in self.campaigns:
            if campaign["id"] == campaign_id:
                return campaign
        raise ValueError(f"no campaign {resource} in the fake account")

    def forecast_response(self, request=None):
        self.calls.append("forecast")
        self.forecast_requests.append(request)
        response = service_types.GenerateKeywordForecastMetricsResponse()
        for key, value in self.forecast.items():
            setattr(response.campaign_forecast_metrics, key, value)
        return response


def campaign_row(
    campaign_id: int,
    name: str,
    status: str,
    *,
    start_date_time: str = "2027-01-10 00:00:00",
    end_date_time: str = "2027-02-09 23:59:59",
    total_amount_micros: int = 0,
    cost_micros: int = 0,
    clicks: int = 0,
    conversions: float = 0.0,
) -> SimpleNamespace:
    """A GAQL row as a test supplies it: one day's or one campaign's values, read by the query's field names."""
    return SimpleNamespace(
        campaign=SimpleNamespace(
            id=campaign_id, name=name, status=status, start_date_time=start_date_time, end_date_time=end_date_time
        ),
        campaign_budget=SimpleNamespace(total_amount_micros=total_amount_micros),
        metrics=SimpleNamespace(cost_micros=cost_micros, clicks=clicks, conversions=conversions),
    )


def search_term_row(
    term: str,
    *,
    status: str = "ADDED",
    campaign_id: int = 1,
    campaign_name: str = "Water purifier - UK",
    ad_group_id: int = 555,
    ad_group_name: str = "Water filters",
    clicks: int = 0,
    impressions: int = 0,
    cost_micros: int = 0,
    conversions: float = 0.0,
) -> gas.GoogleAdsRow:
    """A search_term_view row for one day, on the google-ads v25 proto, so a field name the client would reject fails."""
    row = gas.GoogleAdsRow()
    row.search_term_view.search_term = term
    row.search_term_view.status = enum_types.SearchTermTargetingStatusEnum.SearchTermTargetingStatus[status]
    row.campaign.id = campaign_id
    row.campaign.name = campaign_name
    row.ad_group.id = ad_group_id
    row.ad_group.name = ad_group_name
    row.metrics.clicks = clicks
    row.metrics.impressions = impressions
    row.metrics.cost_micros = cost_micros
    row.metrics.conversions = conversions
    return row


def campaign(campaign_id: int, name: str, status: str, *, total_micros: int = 0) -> dict:
    """A campaign the fake account holds, with its own budget."""
    return {
        "id": campaign_id,
        "name": name,
        "status": status,
        "start_date_time": "2027-01-10 00:00:00",
        "end_date_time": "2027-02-09 23:59:59",
        "budget": f"customers/1234567890/campaignBudgets/{campaign_id}",
        "total_amount_micros": total_micros,
        "bidding_strategy_type": "UNSPECIFIED",
        "cpc_bid_ceiling_micros": 0,
        "location_option": "UNSPECIFIED",
    }


class FakeD1:
    """Stands in for battuta_marketing.d1.query. Each database ID maps to a SQLite file holding that app's tables, and
    each query runs on that real SQLite file. A query SQLite refuses raises D1Error, as the D1 endpoint's refusal does.
    Every call is recorded, so a test can check the account, token, database and query text that were used."""

    def __init__(self) -> None:
        self.databases: dict[str, Path] = {}
        self.calls: list[dict] = []
        self.error: Exception | None = None

    def query(self, account_id, token, database_id, sql, params):
        self.calls.append(
            {"account_id": account_id, "token": token, "database_id": database_id, "sql": sql, "params": list(params)}
        )
        if self.error is not None:
            raise self.error
        path = self.databases.get(database_id)
        if path is None:
            raise D1Error("database not found")
        connection = sqlite3.connect(path)
        try:
            cursor = connection.execute(sql, params)
            columns = [column[0] for column in cursor.description]
            return [dict(zip(columns, row)) for row in cursor.fetchall()]
        except sqlite3.Error as error:
            raise D1Error(str(error)) from error
        finally:
            connection.close()


# The app's opt-in sign_ups table, from artifact-service's migration: the test database is built from it, not a copy.
SIGN_UPS_MIGRATION = (
    Path(__file__).resolve().parents[2] / "artifact-service/src/battuta_artifacts/starters/signups/migrations/0002_sign_ups.sql"
)
DEFAULT_CREATED_AT = "2026-12-15 10:00:00"


def make_app_database(path: Path, sign_ups=(), *, sign_ups_table: bool = True) -> Path:
    """An app's SQLite database. With sign_ups_table, it has the sign_ups table from the migration. Each sign-up is an
    email, or an (email, created_at) pair; a repeat of an email already present is ignored, as the app's own insert is."""
    connection = sqlite3.connect(path)
    try:
        if sign_ups_table:
            connection.executescript(SIGN_UPS_MIGRATION.read_text(encoding="utf-8"))
        else:
            connection.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY)")
        for item in sign_ups:
            email, created_at = (item, DEFAULT_CREATED_AT) if isinstance(item, str) else item
            connection.execute("INSERT OR IGNORE INTO sign_ups (email, created_at) VALUES (?, ?)", (email, created_at))
        connection.commit()
    finally:
        connection.close()
    return path


_FAKE_COMMAND = """#!{python}
import json
import sys
import time
from pathlib import Path

root = Path({root!r})
argv = sys.argv[1:]
with (root / "calls.jsonl").open("a", encoding="utf-8") as log:
    log.write(json.dumps(argv) + "\\n")
answers = json.loads((root / "answers.json").read_text(encoding="utf-8"))
answer = answers.get(" ".join(argv), {{"stdout": "", "code": 2, "stderr": "no answer is set for this command"}})
time.sleep(answer.get("sleep", 0))
sys.stdout.write(answer.get("stdout", ""))
sys.stderr.write(answer.get("stderr", ""))
sys.exit(answer.get("code", 0))
"""


class FakeCommand:
    """A stand-in for a battuta command, as an executable on PATH. It records each argument list it is run with and
    answers with what the test set for that exact argument list: stdout, an exit status, stderr and a delay. An argument
    list with no answer exits 2. The command is run as a real process, so the argument list, the exit status, the
    timeout and the missing-command case are the real subprocess behaviour."""

    def __init__(self, bin_dir: Path, name: str) -> None:
        self.name = name
        self.path = bin_dir / name
        self.root = bin_dir / f".{name}-fake"
        self.root.mkdir(parents=True, exist_ok=True)
        self._answers = self.root / "answers.json"
        self._answers.write_text("{}", encoding="utf-8")
        self.path.write_text(_FAKE_COMMAND.format(python=sys.executable, root=str(self.root)), encoding="utf-8")
        self.path.chmod(0o755)

    def answer(self, argv: str, stdout: str = "", code: int = 0, stderr: str = "", sleep: float = 0) -> None:
        """Sets the answer for one exact argument list, written as the words after the command name."""
        answers = json.loads(self._answers.read_text(encoding="utf-8"))
        answers[argv] = {"stdout": stdout, "code": code, "stderr": stderr, "sleep": sleep}
        self._answers.write_text(json.dumps(answers), encoding="utf-8")

    def remove(self) -> None:
        """Makes the command missing: it is no longer on PATH."""
        self.path.unlink()

    @property
    def calls(self) -> list[list[str]]:
        log = self.root / "calls.jsonl"
        if not log.exists():
            return []
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]


class ProjectCommands:
    """The two battuta commands the marketing read calls, as fakes on PATH: battuta-project (ads show) and battuta-artifact
    (show). link() sets the answers a project with a landing page gives, in the JSON shape those commands print."""

    def __init__(self, bin_dir: Path) -> None:
        self.project = FakeCommand(bin_dir, "battuta-project")
        self.artifact = FakeCommand(bin_dir, "battuta-artifact")

    def link(self, project: str, slug: str, database_id: str | None) -> None:
        shown = {"project": project, "ads": {"customer_id": "123-456-7890", "landing_slug": slug}}
        self.project.answer(f"ads show --json -- {project}", stdout=json.dumps(shown))
        artifact = {"slug": slug, "d1_database_id": database_id, "has_database": database_id is not None}
        self.artifact.answer(f"show --json -- {slug}", stdout=json.dumps({"ok": True, "artifact": artifact}))


def write_settings_file(lines: list[str], mode: int = 0o600) -> Path:
    """The temporary private settings file, ~/.battuta/.env.marketer, with the given lines and mode."""
    path = Path.home() / ".battuta" / ".env.marketer"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    path.chmod(mode)
    return path

