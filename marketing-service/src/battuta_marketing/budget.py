"""Raise a Google Ads Search campaign's total budget. The new total must be higher than the current one.

The raise reads the campaign's current total first. Without the owner's yes it returns the current and new totals and
changes nothing. With it, the budget update is registered as an AdLoop plan family, dry-run by Google with validate_only,
applied, and read back. An apply that does not confirm is UNCLEAR or UNKNOWN_OUTCOME, and nothing is retried.
"""

from typing import Any

from adloop.ads.currency import to_micros
from adloop.ads.validate_only import ValidateOnlyClient
from adloop.config import AdLoopConfig
from adloop.safety.extensions import register_plan_family
from adloop.safety.outcomes import PartialApplyError
from adloop.safety.preview import ChangePlan, store_plan
from google.protobuf import field_mask_pb2

from battuta_marketing import rows
from battuta_marketing.accounts import login_customer_id
from battuta_marketing.plans import execute, live_context
from battuta_marketing.results import Preview, Result, Status
from battuta_marketing.values import parse_entity_id, parse_money

_BUDGET_PREFIX = "battuta_budget_"
_BUDGET_OPERATION = "battuta_budget_raise_total_budget"


def raise_total_budget(arguments: dict[str, Any]) -> Result:
    owner_yes: bool = arguments["owner_confirmed"]
    customer_id, config = live_context(arguments)
    campaign_id = parse_entity_id(arguments.get("campaign_id"), "campaign_id")
    total = parse_money(arguments.get("total_budget"), "total_budget")

    def read() -> rows.BudgetRow | None:
        return rows.campaign_budget(config, customer_id, campaign_id)

    def is_total(found: rows.BudgetRow | None) -> bool:
        return found is not None and found.total_budget_micros == to_micros(total)

    current = read()
    if current is None:
        raise ValueError("no campaign with this campaign_id in the account")
    if to_micros(total) <= current.total_budget_micros:
        raise ValueError(
            f"total_budget must be higher than the current total of {current.total_budget_micros / 1_000_000:g}"
        )
    if not owner_yes:
        return Preview(
            status=Status.PREVIEW,
            google_before=current,
            content={"current_total_budget": current.total_budget_micros / 1_000_000, "new_total_budget": total},
            message=(
                "Nothing was changed. Show this to the owner. Only after the owner's yes in chat, call this tool again "
                "with owner_confirmed true."
            ),
        )

    register_budget_family()
    plan = ChangePlan(
        operation=_BUDGET_OPERATION,
        entity_type="campaign_budget",
        entity_id=campaign_id,
        customer_id=customer_id,
        changes={
            "campaign_id": campaign_id,
            "campaign_budget": current.campaign_budget,
            "total_budget": total,
            "current_total_budget_micros": current.total_budget_micros,
        },
        apply_only_payload={"login_customer_id": login_customer_id(arguments)},
    )
    store_plan(plan)
    return execute(config, plan.plan_id, lambda _: read(), is_total)


def _update_budget(client: Any, plan: ChangePlan) -> str:
    operation = client.get_type("CampaignBudgetOperation")
    operation.update.resource_name = plan.changes["campaign_budget"]
    operation.update.total_amount_micros = to_micros(plan.changes["total_budget"])
    operation.update_mask = field_mask_pb2.FieldMask(paths=["total_amount_micros"])
    response = client.get_service("CampaignBudgetService").mutate_campaign_budgets(
        customer_id=plan.customer_id, operations=[operation]
    )
    return response.results[0].resource_name


def _budget_preflight(config: AdLoopConfig, plan: ChangePlan) -> dict[str, Any]:
    """Dry run: Google checks the exact budget update with validate_only and changes nothing."""
    from adloop.ads.client import get_ads_client

    client = ValidateOnlyClient(get_ads_client(config))
    _update_budget(client, plan)
    return {"validated_calls": client.validated_calls}


def _budget_apply(config: AdLoopConfig, plan: ChangePlan) -> dict[str, Any]:
    from adloop.ads.client import get_ads_client

    try:
        resource = _update_budget(get_ads_client(config), plan)
    except Exception as exc:
        # The request may have reached Google before the call failed, so the outcome is unknown.
        raise PartialApplyError(f"Google Ads did not confirm the budget change: {exc}", unknown=True) from exc
    return {"resource_name": resource}


def register_budget_family() -> None:
    register_plan_family(_BUDGET_PREFIX, label="Google Ads", preflight=_budget_preflight, apply=_budget_apply)
