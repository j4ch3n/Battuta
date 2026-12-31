"""Search campaigns with a Google total budget and an end date 3 to 90 days after the start.

AdLoop's draft_campaign has no total budget, and it refuses an end date for a Search campaign, so this
module builds the create itself. It registers the create as a plan family with AdLoop, so the create
goes through AdLoop's plan store, validate-only dry run, two-phase apply and audit log.

Creating a campaign is two steps. Previewing stores a plan and dry-runs it with Google, and creates
nothing. Applying is the live change, and it needs the owner's yes in chat. Each apply is read back from
Google. An unclear outcome is read from Google by campaign name and is never retried here.
"""

import math
import re
from dataclasses import dataclass
from datetime import date
from typing import Any

from adloop.ads.currency import to_micros
from adloop.ads.gaql import execute_query
from adloop.ads.write import confirm_and_apply
from adloop.config import AdLoopConfig, SafetyConfig
from adloop.safety.extensions import register_plan_family
from adloop.safety.preview import ChangePlan, get_plan, store_plan

from battuta_marketing.accounts import account_id, config_for, login_customer_id

OPERATION = "battuta_marketing_create_search_campaign"
_FAMILY_PREFIX = "battuta_marketing_"
MIN_DAYS = 3
MAX_DAYS = 90
# AdLoop's default audit log. Tests point this at a temporary file.
AUDIT_LOG_FILE = SafetyConfig().log_file
_CREATED_STATUS = "PAUSED"
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_FIELDS = frozenset({"customer_id", "login_customer_id", "campaign_name", "total_budget", "start_date", "end_date"})
_REQUIRED = ("customer_id", "campaign_name", "total_budget", "start_date", "end_date")
_APPLY_FIELDS = frozenset({"plan_id", "owner_confirmed"})
_READ_CAMPAIGN = (
    "SELECT campaign.id, campaign.name, campaign.status, campaign.start_date_time, "
    "campaign.end_date_time, campaign_budget.total_amount_micros "
    "FROM campaign WHERE campaign.id = {campaign_id}"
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


def parse_create_request(arguments: dict[str, Any]) -> CreateRequest:
    """Refuses a request before any Google call: a missing budget or date, a budget that is not positive,
    a window outside 3 to 90 days, or a field this service does not know (it would be dropped)."""
    unknown = sorted(set(arguments) - _FIELDS)
    if unknown:
        raise ValueError(f"{', '.join(unknown)}: not a field of this request, refused rather than dropped")
    missing = [field for field in _REQUIRED if arguments.get(field) in (None, "")]
    if missing:
        raise ValueError(f"{', '.join(missing)} required: a campaign needs a total budget and an end date")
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
    )


def parse_total_budget(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise ValueError("total_budget must be a positive amount in the account currency")
    return float(value)


def parse_day(value: object, field: str) -> date:
    if not isinstance(value, str) or not _DAY.fullmatch(value):
        raise ValueError(f"{field} must be a date, YYYY-MM-DD")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{field} must be a date, YYYY-MM-DD") from exc


def live_safety() -> SafetyConfig:
    # require_dry_run is off so the live apply can run at all; the owner's yes is an instruction-level rule.
    # two_phase_apply makes AdLoop refuse any apply that has no passed dry run for the same plan.
    return SafetyConfig(require_dry_run=False, two_phase_apply=True, log_file=AUDIT_LOG_FILE)


def _plan_config(plan: ChangePlan) -> AdLoopConfig:
    return config_for(plan.customer_id, plan.apply_only_payload.get("login_customer_id", ""), live_safety())


def _create_request(client: Any, plan: ChangePlan) -> Any:
    """One atomic mutate: a budget with a total amount and a custom period, then a paused Search campaign on it."""
    customer = plan.customer_id
    changes = plan.changes
    budget_resource = f"customers/{customer}/campaignBudgets/-1"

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
    campaign.resource_name = f"customers/{customer}/campaigns/-2"
    campaign.name = changes["campaign_name"]
    campaign.campaign_budget = budget_resource
    campaign.status = _CREATED_STATUS
    campaign.advertising_channel_type = "SEARCH"
    campaign.network_settings.target_google_search = True
    campaign.network_settings.target_search_network = False
    campaign.network_settings.target_content_network = False
    campaign.start_date_time = f"{changes['start_date']} 00:00:00"
    campaign.end_date_time = f"{changes['end_date']} 23:59:59"
    campaign.contains_eu_political_advertising = "DOES_NOT_CONTAIN_EU_POLITICAL_ADVERTISING"

    request = client.get_type("MutateGoogleAdsRequest")
    request.customer_id = customer
    request.mutate_operations.extend([budget_op, campaign_op])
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
    if campaign_id is None:
        raise PartialApplyError("Google Ads answered without the campaign ID", unknown=True)
    return {"campaign_id": campaign_id}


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
        },
        # The login account is needed to apply, but it is not part of what the preview shows.
        apply_only_payload={"login_customer_id": request.login_customer_id},
    )
    store_plan(plan)
    return plan


def _read_campaign(config: AdLoopConfig, customer_id: str, campaign_id: int) -> dict[str, Any] | None:
    rows = execute_query(config, customer_id, _READ_CAMPAIGN.format(campaign_id=campaign_id))
    if not rows:
        return None
    row = rows[0]
    return {
        "campaign_id": row["campaign.id"],
        "name": row["campaign.name"],
        "status": row["campaign.status"],
        "start_date": str(row["campaign.start_date_time"])[:10],
        "end_date": str(row["campaign.end_date_time"])[:10],
        "total_budget_micros": row["campaign_budget.total_amount_micros"],
    }


def _matches(changes: dict[str, Any], read: dict[str, Any] | None) -> bool:
    return read is not None and (
        read["name"],
        read["status"],
        read["start_date"],
        read["end_date"],
        read["total_budget_micros"],
    ) == (
        changes["campaign_name"],
        _CREATED_STATUS,
        changes["start_date"],
        changes["end_date"],
        to_micros(changes["total_budget"]),
    )


def _find_by_name(config: AdLoopConfig, customer_id: str, name: str) -> list[dict[str, Any]]:
    escaped = name.replace("\\", "\\\\").replace("'", "\\'")
    return [
        {"id": row["campaign.id"], "name": row["campaign.name"], "status": row["campaign.status"]}
        for row in execute_query(config, customer_id, _FIND_BY_NAME.format(name=escaped))
    ]


def create_search_campaign(arguments: dict[str, Any]) -> dict[str, Any]:
    """Preview: validate, store a plan and dry-run it with Google. Creates nothing. Refusals raise ValueError."""
    request = parse_create_request(arguments)
    register()
    plan = _draft(request)

    checked = confirm_and_apply(_plan_config(plan), plan_id=plan.plan_id, dry_run=True)
    if checked["status"] != "DRY_RUN_SUCCESS":
        return checked
    return {
        "status": "READY_TO_APPLY",
        "plan_id": plan.plan_id,
        "preview": {"customer_id": plan.customer_id, **plan.changes},
        "checks": checked.get("checks"),
        "message": (
            "Nothing was created. Show this preview to the owner. Only after the owner's yes in chat, "
            "call ads_apply_search_campaign with this plan_id and owner_confirmed true."
        ),
    }


def apply_search_campaign(arguments: dict[str, Any]) -> dict[str, Any]:
    """Live: creates the previewed campaign. Refuses unless the owner confirmed, the plan exists and its dry run passed."""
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

    applied = confirm_and_apply(config, plan_id=plan.plan_id, dry_run=False)
    if applied["status"] == "APPLIED":
        campaign_id = applied["result"]["campaign_id"]
        read_back = _read_campaign(config, plan.customer_id, campaign_id)
        return {
            "status": "CREATED",
            "plan_id": plan.plan_id,
            "campaign_id": campaign_id,
            "read_back": read_back,
            "matches_request": _matches(plan.changes, read_back),
        }
    if applied["status"] in ("UNKNOWN_OUTCOME", "PARTIAL_APPLY"):
        # Google may already hold the campaign. Read it here, before anything is retried. Nothing is retried here.
        return {
            "status": "UNKNOWN_OUTCOME",
            "plan_id": plan.plan_id,
            "error": applied.get("error"),
            "google_read": {
                "campaigns": _find_by_name(config, plan.customer_id, plan.changes["campaign_name"]),
            },
            "message": "The change may already be in the account. Retry only when google_read lists no campaign with this name.",
        }
    return applied
