"""Live changes to Google Ads: enable and pause a campaign, raise a campaign's total budget, add ads and keywords.

Each live call refuses before any Google call when its arguments are wrong. Enable, raise total budget, add ads, add
keywords and add negative keywords take owner_confirmed, which the agent passes only as true after the owner's yes in
chat. Pause takes no such flag.

A change is drafted, then dry-run with Google, then applied only if the dry run passed, then read back from Google.
An enable reads the whole campaign, and an ad or keyword add reads its ad group, before anything is drafted; the read
is returned with the content the change would make. Without the owner's yes (owner_confirmed absent or false), that is
all it does: a preview, with no dry run and no write. An enable applies each item in order (the campaign, its paused ad
groups, its paused ads), each dry-run and read back on its own. Nothing is retried here. When an apply does not
complete, its plan is retired, the request is recorded as unclear, and Google is read so the caller sees what Google
holds. A repeat of an unclear enable, pause or budget request reads Google first and applies only when that read shows
the change absent.

An ad, keyword or negative keyword add keeps no record. Each add reads its ad group or campaign first, so a repeat reads
Google and decides from that read: an identical ad already in the group, or every requested keyword already in it, is
reported as ALREADY_IN_PLACE. An add reports the requested keywords (or negative keywords) that are missing and drafts
only those.

A read that fails after an apply is returned with its error, never as a bare exception: APPLIED_NOT_READ_BACK when the
apply completed, UNCLEAR when the apply did not confirm the change and the outcome is unknown.
"""

import json
from collections.abc import Callable
from typing import Any

from adloop.ads.currency import to_micros
from adloop.ads.gaql import execute_query
from adloop.ads.validate_only import ValidateOnlyClient
from adloop.ads.write import (
    confirm_and_apply,
    draft_keywords,
    draft_responsive_search_ad,
    enable_entity,
    pause_entity,
)
from adloop.ads.write import add_negative_keywords as draft_negative_keywords
from adloop.config import AdLoopConfig
from adloop.safety.extensions import register_plan_family
from adloop.safety.outcomes import PartialApplyError
from adloop.safety.preview import ChangePlan, remove_plan, store_plan
from google.protobuf import field_mask_pb2

from battuta_marketing.accounts import (
    account_id,
    config_for,
    entity_id,
    login_customer_id,
    reject_unknown_fields,
    require_fields,
)
from battuta_marketing.campaigns import live_safety, parse_total_budget, read_campaign
from battuta_marketing.outcomes import UNCONFIRMED_STATUSES, read_or_error, unclear_if_unread

_BUDGET_PREFIX = "battuta_budget_"
_BUDGET_OPERATION = "battuta_budget_raise_total_budget"
_CAMPAIGN_FIELDS = {"customer_id", "login_customer_id", "campaign_id"}
_OWNER_FIELDS = _CAMPAIGN_FIELDS | {"owner_confirmed"}
_BUDGET_FIELDS = _OWNER_FIELDS | {"total_budget"}
_ADS_FIELDS = _OWNER_FIELDS | {"ad_group_id", "headlines", "descriptions", "final_url", "path1", "path2"}
_KEYWORD_FIELDS = _OWNER_FIELDS | {"ad_group_id", "keywords"}
_NEGATIVE_FIELDS = _OWNER_FIELDS | {"keywords", "match_type"}

_READ_CAMPAIGN = "SELECT campaign.id, campaign.name, campaign.status FROM campaign WHERE campaign.id = {campaign_id}"
_READ_BUDGET = (
    "SELECT campaign.id, campaign.campaign_budget, campaign_budget.total_amount_micros "
    "FROM campaign WHERE campaign.id = {campaign_id}"
)
_READ_AD_GROUP = "SELECT ad_group.id, ad_group.status FROM ad_group WHERE ad_group.id = {ad_group_id}"
_READ_ADS = (
    "SELECT ad_group_ad.resource_name, ad_group_ad.ad.id, ad_group_ad.status, ad_group_ad.ad_group "
    "FROM ad_group_ad WHERE ad_group.id = {ad_group_id}"
)
_READ_AD_CONTENTS = (
    "SELECT ad_group_ad.resource_name, ad_group_ad.ad.id, ad_group_ad.status, ad_group_ad.ad_group, "
    "ad_group_ad.ad.final_urls, ad_group_ad.ad.responsive_search_ad.headlines, "
    "ad_group_ad.ad.responsive_search_ad.descriptions, ad_group_ad.ad.responsive_search_ad.path1, "
    "ad_group_ad.ad.responsive_search_ad.path2 FROM ad_group_ad WHERE ad_group.id = {ad_group_id}"
)
_READ_KEYWORDS = (
    "SELECT ad_group_criterion.resource_name, ad_group_criterion.keyword.text, "
    "ad_group_criterion.keyword.match_type, ad_group_criterion.status, ad_group_criterion.ad_group "
    "FROM ad_group_criterion WHERE ad_group.id = {ad_group_id}"
)
_READ_NEGATIVES = (
    "SELECT campaign_criterion.resource_name, campaign_criterion.negative, campaign_criterion.keyword.text, "
    "campaign_criterion.keyword.match_type FROM campaign_criterion WHERE campaign.id = {campaign_id}"
)

_UNCLEAR: set[str] = set()
"""Keys of enable, pause and budget requests whose last apply did not complete. Kept in memory: a restart forgets them.
Ad, keyword and negative keyword adds keep no record; each reads its ad group or campaign first."""

_ALREADY_MESSAGE = "A read of Google ran first and shows the change is already in place. Nothing was applied."
_NEGATIVES_ALREADY_MESSAGE = (
    "A read of Google ran first and shows every requested negative keyword in this campaign. Nothing was drafted or "
    "applied."
)
_AD_ALREADY_MESSAGE = (
    "A read of Google ran first and shows an identical ad in this ad group. Nothing was drafted or applied."
)
_KEYWORDS_ALREADY_MESSAGE = (
    "A read of Google ran first and shows every requested keyword in this ad group. Nothing was drafted or applied."
)
_APPLIED_NOT_READ_BACK_MESSAGE = (
    "The change was applied, but Google could not be read back, so it is not confirmed. Nothing was retried. Read "
    "Google before any further change to this item."
)


def _refuse_without_owner_yes(arguments: dict[str, Any]) -> None:
    if arguments.get("owner_confirmed") is not True:
        raise ValueError("owner_confirmed must be true: this change needs the owner's yes in chat")


def _context(arguments: dict[str, Any]) -> tuple[str, AdLoopConfig]:
    customer_id = account_id(arguments.get("customer_id"), "customer_id")
    return customer_id, config_for(customer_id, login_customer_id(arguments), live_safety())


def _request_key(name: str, **values: Any) -> str:
    """One request, identified by its tool and its normalised values. The caller passes validated values only."""
    return json.dumps([name, values], sort_keys=True, default=str)


def _already(found: Any, message: str = _ALREADY_MESSAGE) -> dict[str, Any]:
    return {"status": "ALREADY_IN_PLACE", "google_read": found, "message": message}


def _recheck(
    key: str, read_google: Callable[[], Any], present: Callable[[Any], bool | None] | None
) -> dict[str, Any] | None:
    """Before a repeat of a request whose last apply did not complete, read Google first.

    Returns the result to hand back, or None when the change is absent and the caller may draft and apply it. Only a
    read that shows the change present or absent clears the record. present is None when the read cannot show the
    change at all; then the record stays and nothing is applied.
    """
    if key not in _UNCLEAR:
        return None
    found = read_google()
    state = present(found) if present is not None else None
    if state is False:
        _UNCLEAR.discard(key)
        return None
    if state is True:
        _UNCLEAR.discard(key)
        return _already(found)
    return {
        "status": "UNCLEAR_READ",
        "google_read": found,
        "message": (
            "A read of Google ran first. Nothing was drafted or applied. The earlier outcome is still unclear, so this "
            "request stays blocked until a read shows the change present or absent."
        ),
    }


def _unconfirmed_status(applied: dict[str, Any]) -> str:
    """An apply that did not confirm its change: AdLoop's own status when it gives one, else UNKNOWN_OUTCOME. AdLoop
    classifies a lost response only for some families, and a failed apply after a passed dry run may have changed
    Google, so an unclassified failure is reported as unknown."""
    status = applied.get("status")
    return status if status in UNCONFIRMED_STATUSES else "UNKNOWN_OUTCOME"


def _unconfirmed_message(status: str, read_error: str | None) -> str:
    if read_error is None:
        return "Nothing was retried. Read google_read before making this change again."
    if status == "UNCLEAR":
        return (
            f"The outcome is unknown: the apply did not confirm the change, and Google could not be read ({read_error}). "
            "Nothing was retried. Do not make this change again until a read of Google shows it absent."
        )
    return f"The apply did not complete, and Google could not be read ({read_error}). Nothing was retried."


def _execute(
    config: AdLoopConfig,
    key: str | None,
    plan_id: str,
    read_state: Callable[[dict[str, Any] | None], Any],
    matches: Callable[[Any], bool],
) -> dict[str, Any]:
    """Dry-run the plan, apply it only if that dry run passed, then read the change back from Google.

    An apply that completes is read back, and a read that fails then is APPLIED_NOT_READ_BACK. If the apply does not
    complete, the plan is retired, the request is recorded as unclear when it has a key, and Google is read before
    anything else happens. read_state receives the applied result, or None when the apply did not complete, and then
    reads everything the change could have touched.
    """
    checked = confirm_and_apply(config, plan_id=plan_id, dry_run=True)
    if checked.get("status") != "DRY_RUN_SUCCESS":
        return checked
    applied = confirm_and_apply(config, plan_id=plan_id, dry_run=False)
    if applied.get("status") == "APPLIED":
        found, read_error = read_or_error(lambda: read_state(applied["result"]))
        if read_error is not None:
            return {
                "status": "APPLIED_NOT_READ_BACK",
                "plan_id": plan_id,
                "result": applied["result"],
                "read_error": read_error,
                "message": _APPLIED_NOT_READ_BACK_MESSAGE,
            }
        return {
            "status": "CHANGED",
            "plan_id": plan_id,
            "result": applied["result"],
            "read_back": found,
            "matches_request": matches(found),
        }
    remove_plan(plan_id)
    if key is not None:
        _UNCLEAR.add(key)
    google_read, read_error = read_or_error(lambda: read_state(None))
    status = unclear_if_unread(_unconfirmed_status(applied), read_error)
    return {
        **applied,
        "status": status,
        "plan_id": plan_id,
        "google_read": google_read,
        "read_error": read_error,
        "message": _unconfirmed_message(status, read_error),
    }


def _drafted(
    config: AdLoopConfig,
    key: str | None,
    draft: dict[str, Any],
    read_back: Callable[[dict[str, Any] | None], Any],
    matches: Callable[[Any], bool],
) -> dict[str, Any]:
    """A draft AdLoop refused is returned as it is; an accepted draft goes on to execute."""
    if "plan_id" not in draft:
        return draft
    return _execute(config, key, draft["plan_id"], read_back, matches)


def _with_read_and_content(before: Any, draft: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
    """Adds what Google held before the change and the content the draft holds to the add's result."""
    return {"google_before": before, "content": draft.get("changes"), **result}


def _owner_yes(arguments: dict[str, Any]) -> bool:
    """True with the owner's yes. False when the flag is absent or false: the add is then a preview that writes nothing.
    Any other value is refused before any Google call."""
    value = arguments.get("owner_confirmed", False)
    if value is True or value is False:
        return value
    raise ValueError("owner_confirmed must be true or false: true only after the owner's yes in chat")


def _previewed(before: Any, draft: dict[str, Any]) -> dict[str, Any]:
    """An add drafted without the owner's yes. Nothing is written. The draft's plan is retired, so nothing applies it."""
    if "plan_id" not in draft:
        return {"google_before": before, **draft}
    remove_plan(draft["plan_id"])
    return _with_read_and_content(
        before,
        draft,
        {
            "status": "PREVIEW",
            "message": (
                "Nothing was created. Show this content to the owner. Only after the owner's yes in chat, call this "
                "tool again with owner_confirmed true."
            ),
        },
    )


def _not_removed(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [row for row in rows if row["status"] != "REMOVED"]


def _read_campaign(config: AdLoopConfig, customer_id: str, campaign_id: str) -> dict[str, Any] | None:
    rows = execute_query(config, customer_id, _READ_CAMPAIGN.format(campaign_id=campaign_id))
    if not rows:
        return None
    row = rows[0]
    return {"id": row["campaign.id"], "name": row["campaign.name"], "status": row["campaign.status"]}


def _campaign_status(arguments: dict[str, Any], name: str, target: str) -> dict[str, Any]:
    customer_id, config = _context(arguments)
    campaign_id = entity_id(arguments.get("campaign_id"), "campaign_id")
    key = _request_key(
        name,
        customer_id=customer_id,
        login_customer_id=login_customer_id(arguments),
        campaign_id=campaign_id,
        target=target,
    )

    def read() -> dict[str, Any] | None:
        return _read_campaign(config, customer_id, campaign_id)

    def is_target(found: dict[str, Any] | None) -> bool:
        return found is not None and found["status"] == target

    early = _recheck(key, read, is_target)
    if early is not None:
        return early
    draft = pause_entity(config, customer_id=customer_id, entity_type="campaign", entity_id=campaign_id)
    return _drafted(config, key, draft, lambda _: read(), is_target)


def _read_whole_campaign(config: AdLoopConfig, customer_id: str, campaign_id: str) -> dict[str, Any] | None:
    """What Google holds for the campaign now: its settings, and each ad group with its ads and keywords."""
    campaign = read_campaign(config, customer_id, campaign_id)
    if campaign is None:
        return None
    for group in campaign["ad_groups"]:
        group["ads"] = _read_ads(config, customer_id, group["ad_group_id"], None)
        group["keywords"] = _read_keywords(config, customer_id, group["ad_group_id"], None)
    return campaign


def _read_ad_group(config: AdLoopConfig, customer_id: str, ad_group_id: str) -> dict[str, Any] | None:
    rows = execute_query(config, customer_id, _READ_AD_GROUP.format(ad_group_id=ad_group_id))
    found = [row for row in rows if str(row["ad_group.id"]) == ad_group_id]
    if not found:
        return None
    return {"id": found[0]["ad_group.id"], "status": found[0]["ad_group.status"]}


def _enable_steps(campaign: dict[str, Any]) -> list[dict[str, Any]]:
    """What enabling the campaign turns on, in order: the campaign, its PAUSED ad groups, then its PAUSED ads.

    Nothing already ENABLED is listed, and nothing REMOVED. An ad group that is REMOVED takes its ads with it, so none
    of its ads are listed either.
    """
    if campaign["status"] == "REMOVED":
        return []
    steps: list[dict[str, Any]] = []
    if campaign["status"] == "PAUSED":
        steps.append({"entity_type": "campaign", "entity_id": str(campaign["campaign_id"]), "name": campaign["name"]})
    live_groups = [group for group in campaign["ad_groups"] if group["status"] != "REMOVED"]
    steps.extend(
        {"entity_type": "ad_group", "entity_id": str(group["ad_group_id"]), "name": group["name"]}
        for group in live_groups
        if group["status"] == "PAUSED"
    )
    steps.extend(
        {"entity_type": "ad", "entity_id": _last_part(ad["resource_name"]), "ad_group_id": str(group["ad_group_id"])}
        for group in live_groups
        for ad in group["ads"]
        if ad["status"] == "PAUSED"
    )
    return steps


def _last_part(resource: str) -> str:
    return resource.rsplit("/", 1)[-1]


def _enable_complete(found: dict[str, Any] | None) -> bool | None:
    """True when the campaign is ENABLED and nothing the enable turns on is still PAUSED. None when the read holds no
    campaign, so the read cannot show it."""
    if found is None:
        return None
    return found["status"] == "ENABLED" and not _enable_steps(found)


def _enable_step(config: AdLoopConfig, customer_id: str, key: str, step: dict[str, Any]) -> dict[str, Any]:
    """Dry-run, apply and read back one item of the enable. Its read back is the item's own status in Google."""
    kind, item = step["entity_type"], step["entity_id"]
    if kind == "ad":
        ad_group_id = step["ad_group_id"]

        def read_state(result: dict[str, Any] | None) -> list[dict[str, Any]]:
            return _read_ads(config, customer_id, ad_group_id, None if result is None else [result["resource_name"]])

        def matches(found: list[dict[str, Any]]) -> bool:
            return len(found) == 1 and found[0]["status"] == "ENABLED"

    else:
        read = _read_campaign if kind == "campaign" else _read_ad_group

        def read_state(_: dict[str, Any] | None) -> dict[str, Any] | None:
            return read(config, customer_id, item)

        def matches(found: dict[str, Any] | None) -> bool:
            return found is not None and found["status"] == "ENABLED"

    draft = enable_entity(config, customer_id=customer_id, entity_type=kind, entity_id=item)
    return _drafted(config, key, draft, read_state, matches)


def _stopped(
    config: AdLoopConfig,
    customer_id: str,
    before: dict[str, Any],
    done: list[dict[str, Any]],
    step: dict[str, Any],
    result: dict[str, Any],
) -> dict[str, Any]:
    """The enable stopped at this step. Google is read so the caller sees the whole campaign as it stands now."""
    google_read, read_error = read_or_error(
        lambda: _read_whole_campaign(config, customer_id, str(before["campaign_id"]))
    )
    return {
        **result,
        "status": result.get("status", "REFUSED"),
        "failed_step": step,
        "steps_done": done,
        "google_before": before,
        "google_read": google_read,
        "read_error": read_error,
    }


def _enable_all(
    config: AdLoopConfig, customer_id: str, key: str, before: dict[str, Any], steps: list[dict[str, Any]]
) -> dict[str, Any]:
    """Enables each step in order. The first step that does not complete stops the sequence."""
    done: list[dict[str, Any]] = []
    for step in steps:
        result = _enable_step(config, customer_id, key, step)
        if result.get("status") != "CHANGED":
            return _stopped(config, customer_id, before, done, step, result)
        if result["matches_request"] is not True:
            _UNCLEAR.add(key)
            unclear = {
                **result,
                "status": "UNCLEAR",
                "message": (
                    "Google's read after the apply does not show this item ENABLED. Nothing was retried. Read "
                    "google_read before enabling again."
                ),
            }
            return _stopped(config, customer_id, before, done, step, unclear)
        done.append({"step": step, **result})
    after, read_error = read_or_error(lambda: _read_whole_campaign(config, customer_id, str(before["campaign_id"])))
    if read_error is not None:
        return {
            "status": "APPLIED_NOT_READ_BACK",
            "steps": done,
            "google_before": before,
            "read_error": read_error,
            "message": _APPLIED_NOT_READ_BACK_MESSAGE,
        }
    return {
        "status": "CHANGED",
        "steps": done,
        "google_before": before,
        "read_back": after,
        "matches_request": _enable_complete(after) is True,
    }


def enable_campaign(arguments: dict[str, Any]) -> dict[str, Any]:
    """Enables the campaign and what it holds that is PAUSED. Without the owner's yes it only reads and previews."""
    reject_unknown_fields(arguments, _OWNER_FIELDS)
    owner_yes = _owner_yes(arguments)
    customer_id, config = _context(arguments)
    campaign_id = entity_id(arguments.get("campaign_id"), "campaign_id")
    key = _request_key(
        "ads_enable_campaign",
        customer_id=customer_id,
        login_customer_id=login_customer_id(arguments),
        campaign_id=campaign_id,
        target="ENABLED",
    )
    before = _read_whole_campaign(config, customer_id, campaign_id)
    if owner_yes:
        early = _recheck(key, lambda: before, _enable_complete)
        if early is not None:
            return early
    if before is None:
        raise ValueError("no campaign with this campaign_id in the account")
    if before["status"] == "REMOVED":
        raise ValueError("this campaign is REMOVED, so it cannot be enabled")
    steps = _enable_steps(before)
    if not owner_yes:
        return {
            "status": "PREVIEW",
            "google_before": before,
            "content": steps,
            "message": (
                "Nothing was enabled. Show this content to the owner. Only after the owner's yes in chat, call this "
                "tool again with owner_confirmed true."
            ),
        }
    if not steps:
        return {
            "status": "NOTHING_TO_ENABLE",
            "google_before": before,
            "read_back": before,
            "message": "Nothing is PAUSED in the campaign, so nothing was applied.",
        }
    return _enable_all(config, customer_id, key, before, steps)


def pause_campaign(arguments: dict[str, Any]) -> dict[str, Any]:
    reject_unknown_fields(arguments, _CAMPAIGN_FIELDS)
    return _campaign_status(arguments, "ads_pause_campaign", "PAUSED")


def _read_campaign_budget(config: AdLoopConfig, customer_id: str, campaign_id: str) -> dict[str, Any] | None:
    rows = execute_query(config, customer_id, _READ_BUDGET.format(campaign_id=campaign_id))
    if not rows:
        return None
    row = rows[0]
    total_micros = int(row["campaign_budget.total_amount_micros"])
    return {
        "campaign_id": row["campaign.id"],
        "campaign_budget": row["campaign.campaign_budget"],
        "total_budget": total_micros / 1_000_000,
        "total_budget_micros": total_micros,
    }


def raise_total_budget(arguments: dict[str, Any]) -> dict[str, Any]:
    reject_unknown_fields(arguments, _BUDGET_FIELDS)
    _refuse_without_owner_yes(arguments)
    customer_id, config = _context(arguments)
    campaign_id = entity_id(arguments.get("campaign_id"), "campaign_id")
    total = parse_total_budget(arguments.get("total_budget"))
    key = _request_key(
        "ads_raise_total_budget",
        customer_id=customer_id,
        login_customer_id=login_customer_id(arguments),
        campaign_id=campaign_id,
        total_budget=total,
    )

    def read() -> dict[str, Any] | None:
        return _read_campaign_budget(config, customer_id, campaign_id)

    def is_total(found: dict[str, Any] | None) -> bool:
        return found is not None and found["total_budget_micros"] == to_micros(total)

    early = _recheck(key, read, is_total)
    if early is not None:
        return early
    current = read()
    if current is None:
        raise ValueError("no campaign with this campaign_id in the account")
    if to_micros(total) <= current["total_budget_micros"]:
        raise ValueError(
            f"total_budget must be higher than the current total of {current['total_budget_micros'] / 1_000_000:g}"
        )

    register_budget_family()
    plan = ChangePlan(
        operation=_BUDGET_OPERATION,
        entity_type="campaign_budget",
        entity_id=campaign_id,
        customer_id=customer_id,
        changes={
            "campaign_id": campaign_id,
            "campaign_budget": current["campaign_budget"],
            "total_budget": total,
            "current_total_budget_micros": current["total_budget_micros"],
        },
        apply_only_payload={"login_customer_id": login_customer_id(arguments)},
    )
    store_plan(plan)
    return _execute(config, key, plan.plan_id, lambda _: read(), is_total)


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


def _read_ads(
    config: AdLoopConfig, customer_id: str, ad_group_id: str, names: list[str] | None
) -> list[dict[str, Any]]:
    rows = execute_query(config, customer_id, _READ_ADS.format(ad_group_id=ad_group_id))
    return [
        {
            "id": row["ad_group_ad.ad.id"],
            "resource_name": row["ad_group_ad.resource_name"],
            "status": row["ad_group_ad.status"],
        }
        for row in rows
        if _last_part(row["ad_group_ad.ad_group"]) == str(ad_group_id)
        and (names is None or row["ad_group_ad.resource_name"] in names)
    ]


def _texts(items: list[Any] | None) -> list[str]:
    """Headline and description entries as text, whether the read gave strings or dicts with a text key."""
    return [item["text"] if isinstance(item, dict) else item for item in items or []]


def _read_ad_contents(
    config: AdLoopConfig, customer_id: str, ad_group_id: str, names: list[str] | None
) -> list[dict[str, Any]]:
    """The ads of the group with their content, as an add compares them. REMOVED ads are left out."""
    rows = execute_query(config, customer_id, _READ_AD_CONTENTS.format(ad_group_id=ad_group_id))
    return [
        {
            "id": row["ad_group_ad.ad.id"],
            "resource_name": row["ad_group_ad.resource_name"],
            "status": row["ad_group_ad.status"],
            "headlines": _texts(row["ad_group_ad.ad.responsive_search_ad.headlines"]),
            "descriptions": _texts(row["ad_group_ad.ad.responsive_search_ad.descriptions"]),
            "final_urls": list(row["ad_group_ad.ad.final_urls"] or []),
            "path1": row["ad_group_ad.ad.responsive_search_ad.path1"] or "",
            "path2": row["ad_group_ad.ad.responsive_search_ad.path2"] or "",
        }
        for row in rows
        if row["ad_group_ad.status"] != "REMOVED"
        and _last_part(row["ad_group_ad.ad_group"]) == str(ad_group_id)
        and (names is None or row["ad_group_ad.resource_name"] in names)
    ]


def _is_same_ad(ad: dict[str, Any], content: dict[str, Any]) -> bool:
    return (
        ad["headlines"] == content["headlines"]
        and ad["descriptions"] == content["descriptions"]
        and ad["final_urls"] == [content["final_url"]]
        and ad["path1"] == content["path1"]
        and ad["path2"] == content["path2"]
    )


def add_ads(arguments: dict[str, Any]) -> dict[str, Any]:
    reject_unknown_fields(arguments, _ADS_FIELDS)
    owner_yes = _owner_yes(arguments)
    require_fields(arguments, ["ad_group_id", "headlines", "descriptions", "final_url"])
    customer_id, config = _context(arguments)
    ad_group_id = entity_id(arguments["ad_group_id"], "ad_group_id")
    content = {
        "headlines": arguments["headlines"],
        "descriptions": arguments["descriptions"],
        "final_url": arguments["final_url"],
        "path1": arguments.get("path1", ""),
        "path2": arguments.get("path2", ""),
    }
    # Read before drafting. A new ad's headlines are not in the read, so an identical ad is what the read can show.
    before = _read_ad_contents(config, customer_id, ad_group_id, None)
    if owner_yes and any(_is_same_ad(ad, content) for ad in before):
        return _already(before, _AD_ALREADY_MESSAGE)
    draft = draft_responsive_search_ad(
        config,
        customer_id=customer_id,
        ad_group_id=ad_group_id,
        headlines=content["headlines"],
        descriptions=content["descriptions"],
        final_url=content["final_url"],
        path1=content["path1"],
        path2=content["path2"],
    )
    if not owner_yes:
        return _previewed(before, draft)

    def read_back(result: dict[str, Any] | None) -> list[dict[str, Any]]:
        names = None if result is None else [result["resource_name"]]
        return _read_ad_contents(config, customer_id, ad_group_id, names)

    def matches(found: list[dict[str, Any]]) -> bool:
        return len(found) == 1 and found[0]["status"] == "PAUSED" and _is_same_ad(found[0], content)

    return _with_read_and_content(before, draft, _drafted(config, None, draft, read_back, matches))


def _read_keywords(
    config: AdLoopConfig, customer_id: str, ad_group_id: str, names: list[str] | None
) -> list[dict]:
    rows = execute_query(config, customer_id, _READ_KEYWORDS.format(ad_group_id=ad_group_id))
    return [
        {
            "resource_name": row["ad_group_criterion.resource_name"],
            "text": row["ad_group_criterion.keyword.text"],
            "match_type": row["ad_group_criterion.keyword.match_type"],
            "status": row["ad_group_criterion.status"],
        }
        for row in rows
        if _last_part(row["ad_group_criterion.ad_group"]) == str(ad_group_id)
        and (names is None or row["ad_group_criterion.resource_name"] in names)
    ]


def add_keywords(arguments: dict[str, Any]) -> dict[str, Any]:
    reject_unknown_fields(arguments, _KEYWORD_FIELDS)
    owner_yes = _owner_yes(arguments)
    require_fields(arguments, ["ad_group_id", "keywords"])
    customer_id, config = _context(arguments)
    ad_group_id = entity_id(arguments["ad_group_id"], "ad_group_id")
    keywords = arguments["keywords"]

    before = _not_removed(_read_keywords(config, customer_id, ad_group_id, None))
    present = {(row["text"], row["match_type"]) for row in before}
    missing_keywords = [
        keyword for keyword in keywords if (keyword["text"], keyword["match_type"].upper()) not in present
    ]
    # The report: each requested keyword Google does not hold in this ad group. Only these are drafted.
    report = [{"text": keyword["text"], "match_type": keyword["match_type"].upper()} for keyword in missing_keywords]
    if not missing_keywords:
        if owner_yes:
            return {**_already(before, _KEYWORDS_ALREADY_MESSAGE), "missing_keywords": []}
        return {
            "status": "PREVIEW",
            "google_before": before,
            "content": {"keywords": []},
            "missing_keywords": [],
            "message": "Nothing would be added: every requested keyword is already in this ad group. Nothing was created.",
        }
    requested = sorted((item["text"], item["match_type"]) for item in report)
    draft = draft_keywords(config, customer_id=customer_id, ad_group_id=ad_group_id, keywords=missing_keywords)
    if not owner_yes:
        return {**_previewed(before, draft), "missing_keywords": report}

    def read_back(result: dict[str, Any] | None) -> list[dict]:
        names = None if result is None else result["resource_names"]
        return _read_keywords(config, customer_id, ad_group_id, names)

    def matches(found: list[dict]) -> bool:
        return sorted((row["text"], row["match_type"]) for row in found) == requested

    result = _drafted(config, None, draft, read_back, matches)
    return {**_with_read_and_content(before, draft, result), "missing_keywords": report}


def _read_negatives(
    config: AdLoopConfig, customer_id: str, campaign_id: str, names: list[str] | None
) -> list[dict]:
    rows = execute_query(config, customer_id, _READ_NEGATIVES.format(campaign_id=campaign_id))
    return [
        {
            "resource_name": row["campaign_criterion.resource_name"],
            "text": row["campaign_criterion.keyword.text"],
            "match_type": row["campaign_criterion.keyword.match_type"],
            "negative": row["campaign_criterion.negative"],
        }
        for row in rows
        if names is None or row["campaign_criterion.resource_name"] in names
    ]


def add_negative_keywords(arguments: dict[str, Any]) -> dict[str, Any]:
    reject_unknown_fields(arguments, _NEGATIVE_FIELDS)
    _refuse_without_owner_yes(arguments)
    require_fields(arguments, ["campaign_id", "keywords"])
    customer_id, config = _context(arguments)
    campaign_id = entity_id(arguments["campaign_id"], "campaign_id")
    match_type = str(arguments.get("match_type", "EXACT")).upper()
    keywords = arguments["keywords"]

    # Read before drafting, every time: a repeat in a fresh process reads Google too, so no in-memory record decides.
    before = _read_negatives(config, customer_id, campaign_id, None)
    present = {(row["text"], row["match_type"]) for row in before if row["negative"]}
    missing_keywords = [text for text in keywords if (text, match_type) not in present]
    # The report: each requested negative keyword the campaign does not hold. Only these are drafted.
    report = [{"text": text, "match_type": match_type} for text in missing_keywords]
    if not missing_keywords:
        return {**_already(before, _NEGATIVES_ALREADY_MESSAGE), "missing_keywords": []}
    requested = sorted((text, match_type) for text in missing_keywords)
    draft = draft_negative_keywords(
        config, customer_id=customer_id, campaign_id=campaign_id, keywords=missing_keywords, match_type=match_type
    )

    def read_back(result: dict[str, Any] | None) -> list[dict]:
        names = None if result is None else result["resource_names"]
        return _read_negatives(config, customer_id, campaign_id, names)

    def matches(found: list[dict]) -> bool:
        return all(row["negative"] for row in found) and sorted(
            (row["text"], row["match_type"]) for row in found
        ) == requested

    result = _drafted(config, None, draft, read_back, matches)
    return {**_with_read_and_content(before, draft, result), "missing_keywords": report}
