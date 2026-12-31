"""Search campaigns with a Google total budget and an end date 3 to 90 days after the start.

AdLoop's draft_campaign has no total budget, and it refuses an end date for a Search campaign, so this
module builds the create itself. It registers the create as a plan family with AdLoop, so the create
goes through AdLoop's plan store, validate-only dry run, two-phase apply and audit log.

The create is one atomic mutate: a total-budget budget, a paused Search campaign that bids Maximise clicks
(TARGET_SPEND) with a maximum cost per click, its location and language criteria, and an ad group.

Creating a campaign is two steps. Previewing first looks up the name in Google: a campaign of that name that is
not removed is returned instead, and its settings are not compared with the request. Otherwise previewing stores a
plan and dry-runs it with Google, and creates nothing. Applying is the live change, and it needs the owner's yes in
chat. Applying looks up the name again before it creates anything. Each apply is read back from Google. An unclear
outcome is read from Google by campaign name and is never retried here.
"""

import math
import os
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from adloop.ads.currency import to_micros
from adloop.ads.gaql import execute_query
from adloop.ads.write import confirm_and_apply
from adloop.config import AdLoopConfig, SafetyConfig
from adloop.safety.extensions import register_plan_family
from adloop.safety.preview import ChangePlan, get_plan, remove_plan, store_plan

from battuta_marketing.accounts import account_id, config_for, login_customer_id
from battuta_marketing.outcomes import read_or_error, unclear_if_unread

OPERATION = "battuta_marketing_create_search_campaign"
_FAMILY_PREFIX = "battuta_marketing_"
MIN_DAYS = 3
MAX_DAYS = 90
# AdLoop's default audit log. Tests point this at a temporary file.
AUDIT_LOG_FILE = SafetyConfig().log_file
_CREATED_STATUS = "PAUSED"
_CAMPAIGN_TYPE = "SEARCH"
_BIDDING_STRATEGY = "TARGET_SPEND"  # Google's name for Maximise clicks, the only strategy a create uses
_LOCATION_OPTION = "PRESENCE"  # people in the location, not people who only show interest in it
DEFAULT_LOCATION = ("2826",)  # United Kingdom
DEFAULT_LANGUAGE = "1000"  # English
_GEO_NAMES = {"2826": "United Kingdom"}
_LANGUAGE_NAMES = {"1000": "English"}
_NUMERIC_ID = re.compile(r"\d+")
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_FIELDS = frozenset(
    {
        "customer_id",
        "login_customer_id",
        "campaign_name",
        "total_budget",
        "start_date",
        "end_date",
        "max_cpc",
        "location",
        "language_id",
    }
)
_REQUIRED = ("customer_id", "campaign_name", "total_budget", "start_date", "end_date", "max_cpc")
_APPLY_FIELDS = frozenset({"plan_id", "owner_confirmed"})
_READ_CAMPAIGN = (
    "SELECT campaign.id, campaign.name, campaign.status, campaign.start_date_time, "
    "campaign.end_date_time, campaign.bidding_strategy_type, campaign.target_spend.cpc_bid_ceiling_micros, "
    "campaign.geo_target_type_setting.positive_geo_target_type, campaign_budget.total_amount_micros "
    "FROM campaign WHERE campaign.id = {campaign_id}"
)
_READ_AD_GROUPS = (
    "SELECT ad_group.id, ad_group.name, ad_group.status, ad_group.campaign FROM ad_group "
    "WHERE campaign.id = {campaign_id}"
)
_READ_CRITERIA = (
    "SELECT campaign_criterion.campaign, campaign_criterion.location.geo_target_constant, "
    "campaign_criterion.language.language_constant FROM campaign_criterion WHERE campaign.id = {campaign_id}"
)
_FIND_BY_NAME = "SELECT campaign.id, campaign.name, campaign.status FROM campaign WHERE campaign.name = '{name}'"


@dataclass(frozen=True)
class CreateRequest:
    customer_id: str
    login_customer_id: str
    campaign_name: str
    total_budget: float
    start_date: date
    end_date: date
    max_cpc: float
    location: tuple[str, ...]
    language_id: str


def parse_create_request(arguments: dict[str, Any]) -> CreateRequest:
    """Refuses a request before any Google call: a missing budget, date or CPC limit, a budget or CPC limit that is
    not positive, a window outside 3 to 90 days, an empty or invalid location or language, or a field this service
    does not know (it would be dropped)."""
    unknown = sorted(set(arguments) - _FIELDS)
    if unknown:
        raise ValueError(f"{', '.join(unknown)}: not a field of this request, refused rather than dropped")
    missing = [field for field in _REQUIRED if arguments.get(field) in (None, "")]
    if missing:
        raise ValueError(f"{', '.join(missing)} required: a campaign needs a total budget, an end date and a CPC limit")
    name = arguments["campaign_name"]
    if not isinstance(name, str) or not name.strip():
        raise ValueError("campaign_name must be a non-empty name")
    start = parse_day(arguments["start_date"], "start_date")
    end = parse_day(arguments["end_date"], "end_date")
    days = (end - start).days
    if not MIN_DAYS <= days <= MAX_DAYS:
        raise ValueError(f"end_date must be {MIN_DAYS} to {MAX_DAYS} days after start_date; it is {days} days after")
    return CreateRequest(
        customer_id=account_id(arguments["customer_id"], "customer_id"),
        login_customer_id=login_customer_id(arguments),
        campaign_name=name.strip(),
        total_budget=parse_total_budget(arguments["total_budget"]),
        start_date=start,
        end_date=end,
        max_cpc=parse_amount(arguments["max_cpc"], "max_cpc"),
        location=parse_location(arguments),
        language_id=parse_language_id(arguments),
    )


def parse_amount(value: object, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"{field} must be a positive amount in the account currency")
    return float(value)


def parse_total_budget(value: object) -> float:
    return parse_amount(value, "total_budget")


def parse_location(arguments: dict[str, Any]) -> tuple[str, ...]:
    """Omitted means the United Kingdom. Given, it must be a non-empty list of geo target IDs, so an empty one is refused."""
    if "location" not in arguments:
        return DEFAULT_LOCATION
    value = arguments["location"]
    if not isinstance(value, list) or not value:
        raise ValueError("location must be a non-empty list of geo target IDs; leave it out for the United Kingdom")
    return tuple(dict.fromkeys(parse_criterion_id(item, "location") for item in value))


def parse_language_id(arguments: dict[str, Any]) -> str:
    if "language_id" not in arguments:
        return DEFAULT_LANGUAGE
    return parse_criterion_id(arguments["language_id"], "language_id")


def parse_criterion_id(value: object, field: str) -> str:
    """A Google criterion ID, given as digits in a string or as a whole number."""
    if isinstance(value, bool) or not isinstance(value, (int, str)) or not _NUMERIC_ID.fullmatch(str(value)):
        raise ValueError(f"{field} must be a numeric ID")
    return str(value)


def parse_day(value: object, field: str) -> date:
    if not isinstance(value, str) or not _DAY.fullmatch(value):
        raise ValueError(f"{field} must be a date, YYYY-MM-DD")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{field} must be a date, YYYY-MM-DD") from exc


def ensure_audit_log(log_file: str) -> None:
    """Creates the audit log before AdLoop writes to it: its folder owner-only (0700), and the file (0600).

    AdLoop opens the file in append mode with the default umask, so a file created there would be readable by others.
    An existing file or folder keeps its mode; this creates, it does not change.
    """
    path = Path(log_file).expanduser()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.close(os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600))


def live_safety() -> SafetyConfig:
    # require_dry_run is off so the live apply can run at all; the owner's yes is an instruction-level rule.
    # two_phase_apply makes AdLoop refuse any apply that has no passed dry run for the same plan.
    ensure_audit_log(AUDIT_LOG_FILE)
    return SafetyConfig(require_dry_run=False, two_phase_apply=True, log_file=AUDIT_LOG_FILE)


def _plan_config(plan: ChangePlan) -> AdLoopConfig:
    return config_for(plan.customer_id, plan.apply_only_payload.get("login_customer_id", ""), live_safety())


def _create_request(client: Any, plan: ChangePlan) -> Any:
    """One atomic mutate: a budget, a paused Search campaign on it, its ad group and its location and language criteria."""
    customer = plan.customer_id
    changes = plan.changes
    budget_resource = f"customers/{customer}/campaignBudgets/-1"
    campaign_resource = f"customers/{customer}/campaigns/-2"

    budget_op = client.get_type("MutateOperation")
    budget = budget_op.campaign_budget_operation.create
    budget.resource_name = budget_resource
    budget.name = f"Budget - {changes['campaign_name']}"
    budget.total_amount_micros = to_micros(changes["total_budget"])
    budget.period = "CUSTOM_PERIOD"
    budget.delivery_method = "STANDARD"
    budget.explicitly_shared = False

    campaign_op = client.get_type("MutateOperation")
    campaign = campaign_op.campaign_operation.create
    campaign.resource_name = campaign_resource
    campaign.name = changes["campaign_name"]
    campaign.campaign_budget = budget_resource
    campaign.status = _CREATED_STATUS
    campaign.advertising_channel_type = _CAMPAIGN_TYPE
    campaign.target_spend.cpc_bid_ceiling_micros = to_micros(changes["max_cpc"])
    campaign.geo_target_type_setting.positive_geo_target_type = _LOCATION_OPTION
    campaign.network_settings.target_google_search = True
    campaign.network_settings.target_search_network = False
    campaign.network_settings.target_content_network = False
    campaign.start_date_time = f"{changes['start_date']} 00:00:00"
    campaign.end_date_time = f"{changes['end_date']} 23:59:59"
    campaign.contains_eu_political_advertising = "DOES_NOT_CONTAIN_EU_POLITICAL_ADVERTISING"

    ad_group_op = client.get_type("MutateOperation")
    ad_group = ad_group_op.ad_group_operation.create
    ad_group.resource_name = f"customers/{customer}/adGroups/-3"
    ad_group.name = changes["ad_group_name"]
    ad_group.campaign = campaign_resource
    ad_group.status = "ENABLED"
    ad_group.type_ = "SEARCH_STANDARD"

    operations = [budget_op, campaign_op, ad_group_op]
    for geo_id in changes["location"]:
        geo_op = client.get_type("MutateOperation")
        geo = geo_op.campaign_criterion_operation.create
        geo.campaign = campaign_resource
        geo.location.geo_target_constant = f"geoTargetConstants/{geo_id}"
        operations.append(geo_op)
    language_op = client.get_type("MutateOperation")
    language = language_op.campaign_criterion_operation.create
    language.campaign = campaign_resource
    language.language.language_constant = f"languageConstants/{changes['language_id']}"
    operations.append(language_op)

    request = client.get_type("MutateGoogleAdsRequest")
    request.customer_id = customer
    request.mutate_operations.extend(operations)
    return request


def _preflight(config: AdLoopConfig, plan: ChangePlan) -> dict[str, Any]:
    """Dry run: Google checks the exact mutate with validate_only and executes nothing."""
    from adloop.ads.client import get_ads_client
    from adloop.ads.validate_only import ValidateOnlyClient

    client = ValidateOnlyClient(get_ads_client(config))
    client.get_service("GoogleAdsService").mutate(request=_create_request(client, plan))
    return {"validated_calls": client.validated_calls}


def _apply(config: AdLoopConfig, plan: ChangePlan) -> dict[str, Any]:
    from adloop.ads.client import get_ads_client
    from adloop.safety.outcomes import PartialApplyError

    client = get_ads_client(config)
    request = _create_request(client, plan)
    try:
        response = client.get_service("GoogleAdsService").mutate(request=request)
    except Exception as exc:
        # The request may have reached Google before the call failed, so the outcome is unknown.
        raise PartialApplyError(f"Google Ads did not confirm the campaign: {exc}", unknown=True) from exc
    campaign_id = _created_id(response, "campaign_result")
    ad_group_id = _created_id(response, "ad_group_result")
    if campaign_id is None or ad_group_id is None:
        raise PartialApplyError("Google Ads answered without the campaign or ad group ID", unknown=True)
    return {"campaign_id": campaign_id, "ad_group_id": ad_group_id}


def _created_id(response: Any, field: str) -> int | None:
    for result in response.mutate_operation_responses:
        resource = getattr(result, field).resource_name
        if resource:
            return int(resource.rsplit("/", 1)[-1])
    return None


def register() -> None:
    register_plan_family(_FAMILY_PREFIX, label="Google Ads", preflight=_preflight, apply=_apply)


def _draft(request: CreateRequest) -> ChangePlan:
    plan = ChangePlan(
        operation=OPERATION,
        entity_type="campaign",
        customer_id=request.customer_id,
        changes={
            "campaign_name": request.campaign_name,
            "total_budget": request.total_budget,
            "start_date": request.start_date.isoformat(),
            "end_date": request.end_date.isoformat(),
            "max_cpc": request.max_cpc,
            "location": list(request.location),
            "language_id": request.language_id,
            # AdLoop's default for an ad group too: the ad group takes the campaign's name.
            "ad_group_name": request.campaign_name,
        },
        # The login account is needed to apply, but it is not part of what the preview shows.
        apply_only_payload={"login_customer_id": request.login_customer_id},
    )
    store_plan(plan)
    return plan


def _preview(plan: ChangePlan) -> dict[str, Any]:
    changes = plan.changes
    return {
        "customer_id": plan.customer_id,
        "campaign_name": changes["campaign_name"],
        "campaign_type": _CAMPAIGN_TYPE,
        "total_budget": changes["total_budget"],
        "start_date": changes["start_date"],
        "end_date": changes["end_date"],
        "bidding": {"strategy": _BIDDING_STRATEGY, "max_cpc": changes["max_cpc"]},
        "locations": [{"geo_target_id": geo_id, "name": _GEO_NAMES.get(geo_id)} for geo_id in changes["location"]],
        "location_option": _LOCATION_OPTION,
        "language": {"language_id": changes["language_id"], "name": _LANGUAGE_NAMES.get(changes["language_id"])},
        "ad_group_name": changes["ad_group_name"],
    }


def read_campaign(config: AdLoopConfig, customer_id: str, campaign_id: int) -> dict[str, Any] | None:
    rows = execute_query(config, customer_id, _READ_CAMPAIGN.format(campaign_id=campaign_id))
    if not rows:
        return None
    row = rows[0]
    # Each query's WHERE clause already names this campaign for Google. The check here keeps the read correct
    # for any rows the query returns, and it is what matches the ad group and criteria to this campaign.
    resource = f"customers/{customer_id}/campaigns/{campaign_id}"
    ad_groups = execute_query(config, customer_id, _READ_AD_GROUPS.format(campaign_id=campaign_id))
    criteria = execute_query(config, customer_id, _READ_CRITERIA.format(campaign_id=campaign_id))
    criteria = [criterion for criterion in criteria if criterion["campaign_criterion.campaign"] == resource]
    return {
        "campaign_id": row["campaign.id"],
        "name": row["campaign.name"],
        "status": row["campaign.status"],
        "start_date": str(row["campaign.start_date_time"])[:10],
        "end_date": str(row["campaign.end_date_time"])[:10],
        "total_budget_micros": row["campaign_budget.total_amount_micros"],
        "bidding_strategy": row["campaign.bidding_strategy_type"],
        "max_cpc_micros": row["campaign.target_spend.cpc_bid_ceiling_micros"],
        "location_option": row["campaign.geo_target_type_setting.positive_geo_target_type"],
        "location_ids": [
            criterion["campaign_criterion.location.geo_target_constant"].rsplit("/", 1)[-1]
            for criterion in criteria
            if criterion["campaign_criterion.location.geo_target_constant"]
        ],
        "language_ids": [
            criterion["campaign_criterion.language.language_constant"].rsplit("/", 1)[-1]
            for criterion in criteria
            if criterion["campaign_criterion.language.language_constant"]
        ],
        "ad_groups": [
            {"ad_group_id": group["ad_group.id"], "name": group["ad_group.name"], "status": group["ad_group.status"]}
            for group in ad_groups
            if group["ad_group.campaign"] == resource
        ],
    }


def _matches(changes: dict[str, Any], read: dict[str, Any] | None, ad_group_id: int) -> bool:
    if read is None:
        return False
    return (
        read["name"],
        read["status"],
        read["start_date"],
        read["end_date"],
        read["total_budget_micros"],
        read["bidding_strategy"],
        read["max_cpc_micros"],
        read["location_option"],
        sorted(read["location_ids"]),
        read["language_ids"],
        [(group["ad_group_id"], group["name"]) for group in read["ad_groups"]],
    ) == (
        changes["campaign_name"],
        _CREATED_STATUS,
        changes["start_date"],
        changes["end_date"],
        to_micros(changes["total_budget"]),
        _BIDDING_STRATEGY,
        to_micros(changes["max_cpc"]),
        _LOCATION_OPTION,
        sorted(changes["location"]),
        [changes["language_id"]],
        [(ad_group_id, changes["ad_group_name"])],
    )


def _find_by_name(config: AdLoopConfig, customer_id: str, name: str) -> list[dict[str, Any]]:
    escaped = name.replace("\\", "\\\\").replace("'", "\\'")
    return [
        {"id": row["campaign.id"], "name": row["campaign.name"], "status": row["campaign.status"]}
        for row in execute_query(config, customer_id, _FIND_BY_NAME.format(name=escaped))
    ]


def _already_in_place(config: AdLoopConfig, customer_id: str, name: str) -> dict[str, Any] | None:
    """A campaign of this name that is not removed is already in the account, so a create would duplicate it. Returns it
    with its id, name and status. Its settings are not compared with the request. None when there is no such campaign.
    A failed lookup raises, so nothing is created then."""
    campaigns = [found for found in _find_by_name(config, customer_id, name) if found["status"] != "REMOVED"]
    if not campaigns:
        return None
    return {
        "status": "ALREADY_IN_PLACE",
        "google_read": {"campaigns": campaigns},
        "message": (
            "A campaign with this name is already in the account, so nothing was created. Its settings were not "
            "compared with this request, so they may differ from what was asked. Show it to the owner before any "
            "create with this name."
        ),
    }


def create_search_campaign(arguments: dict[str, Any]) -> dict[str, Any]:
    """Preview: looks up the name, then validates, stores a plan and dry-runs it with Google. Creates nothing. Refusals
    raise ValueError. A campaign of the same name that is not removed is returned instead, with no plan."""
    request = parse_create_request(arguments)
    register()
    config = config_for(request.customer_id, request.login_customer_id, live_safety())
    existing = _already_in_place(config, request.customer_id, request.campaign_name)
    if existing is not None:
        return existing
    plan = _draft(request)

    checked = confirm_and_apply(_plan_config(plan), plan_id=plan.plan_id, dry_run=True)
    if checked["status"] != "DRY_RUN_SUCCESS":
        return checked
    return {
        "status": "READY_TO_APPLY",
        "plan_id": plan.plan_id,
        "preview": _preview(plan),
        "checks": checked.get("checks"),
        "message": (
            "Nothing was created. Show this preview to the owner. Only after the owner's yes in chat, "
            "call ads_apply_search_campaign with this plan_id and owner_confirmed true."
        ),
    }


def apply_search_campaign(arguments: dict[str, Any]) -> dict[str, Any]:
    """Live: creates the previewed campaign and its ad group. Refuses unless the owner confirmed, the plan exists and
    its dry run passed. A campaign of the same name that is not removed, found first, is returned instead."""
    unknown = sorted(set(arguments) - _APPLY_FIELDS)
    if unknown:
        raise ValueError(f"{', '.join(unknown)}: not a field of this request, refused rather than dropped")
    if arguments.get("owner_confirmed") is not True:
        raise ValueError("owner_confirmed must be true: a campaign is created only after the owner's yes in chat")
    plan_id = arguments.get("plan_id")
    plan = get_plan(plan_id) if isinstance(plan_id, str) and plan_id else None
    if plan is None or plan.operation != OPERATION:
        raise ValueError("no campaign plan with this plan_id is pending: preview it with ads_create_search_campaign first")
    if plan.dry_run_result is None:
        raise ValueError("the dry run for this plan has not passed: preview it again before applying")
    register()
    config = _plan_config(plan)
    existing = _already_in_place(config, plan.customer_id, plan.changes["campaign_name"])
    if existing is not None:
        remove_plan(plan.plan_id)
        return existing

    applied = confirm_and_apply(config, plan_id=plan.plan_id, dry_run=False)
    if applied["status"] == "APPLIED":
        campaign_id = applied["result"]["campaign_id"]
        ad_group_id = applied["result"]["ad_group_id"]
        read_back, read_error = read_or_error(lambda: read_campaign(config, plan.customer_id, campaign_id))
        if read_error is not None:
            return {
                "status": "APPLIED_NOT_READ_BACK",
                "plan_id": plan.plan_id,
                "campaign_id": campaign_id,
                "ad_group_id": ad_group_id,
                "read_error": read_error,
                "message": (
                    "The campaign was created, but Google could not be read back, so it is not confirmed. Do not create "
                    "it again; read the account before any further change."
                ),
            }
        return {
            "status": "CREATED",
            "plan_id": plan.plan_id,
            "campaign_id": campaign_id,
            "ad_group_id": ad_group_id,
            "read_back": read_back,
            "matches_request": _matches(plan.changes, read_back, ad_group_id),
        }
    if applied["status"] in ("UNKNOWN_OUTCOME", "PARTIAL_APPLY"):
        # Google may already hold the campaign. Read it here, before anything is retried. Nothing is retried here.
        google_read, read_error = read_or_error(
            lambda: {"campaigns": _find_by_name(config, plan.customer_id, plan.changes["campaign_name"])}
        )
        return {
            "status": unclear_if_unread(applied["status"], read_error),
            "plan_id": plan.plan_id,
            "error": applied.get("error"),
            "google_read": google_read,
            "read_error": read_error,
            "message": (
                _unread_message(read_error)
                if read_error is not None
                else "The change may already be in the account. Retry only when google_read lists no campaign with this name."
            ),
        }
    return applied


def _unread_message(read_error: str) -> str:
    return (
        f"The outcome is unknown: Google did not confirm the campaign, and Google could not be read ({read_error}). "
        "Nothing was retried. Do not create the campaign again until a read of Google shows no campaign with this name."
    )
