"""Enable and pause a Google Ads campaign.

Enable reads the whole campaign first, then applies each item in order: the campaign, its PAUSED ad groups, then its
PAUSED ads. Each item is dry-run, applied and read back on its own. Without the owner's yes it only reads and previews.
Pause dry-runs, applies and reads back one campaign, and takes no owner_confirmed flag.
"""

from typing import Any

from adloop.ads.write import enable_entity, pause_entity
from adloop.config import AdLoopConfig

from battuta_marketing import rows
from battuta_marketing.outcomes import read_or_error
from battuta_marketing.plans import (
    APPLIED_NOT_READ_BACK_MESSAGE,
    drafted,
    live_context,
)
from battuta_marketing.results import (
    Changed,
    EnableAppliedNotReadBack,
    EnableChanged,
    EnableStepChanged,
    EnableStopped,
    NothingToEnable,
    Preview,
    Result,
    Status,
)
from battuta_marketing.rows import CampaignState
from battuta_marketing.values import parse_entity_id


def _read_whole_campaign(config: AdLoopConfig, customer_id: str, campaign_id: str) -> CampaignState | None:
    """What Google holds for the campaign now: its settings, and each ad group with its ads and keywords."""
    campaign = rows.campaign_state(config, customer_id, campaign_id)
    if campaign is None:
        return None
    groups = [
        group.model_copy(
            update={
                "ads": rows.ads(config, customer_id, group.ad_group_id, None),
                "keywords": rows.keywords(config, customer_id, group.ad_group_id, None),
            }
        )
        for group in campaign.ad_groups
    ]
    return campaign.model_copy(update={"ad_groups": groups})


def _enable_steps(campaign: CampaignState) -> list[dict[str, Any]]:
    """What enabling the campaign turns on, in order: the campaign, its PAUSED ad groups, then its PAUSED ads.

    Nothing already ENABLED is listed, and nothing REMOVED. An ad group that is REMOVED takes its ads with it, so none
    of its ads are listed either.
    """
    if campaign.status == "REMOVED":
        return []
    steps: list[dict[str, Any]] = []
    if campaign.status == "PAUSED":
        steps.append({"entity_type": "campaign", "entity_id": str(campaign.campaign_id), "name": campaign.name})
    live_groups = [group for group in campaign.ad_groups if group.status != "REMOVED"]
    steps.extend(
        {"entity_type": "ad_group", "entity_id": str(group.ad_group_id), "name": group.name}
        for group in live_groups
        if group.status == "PAUSED"
    )
    steps.extend(
        {"entity_type": "ad", "entity_id": _last_part(ad.resource_name), "ad_group_id": str(group.ad_group_id)}
        for group in live_groups
        for ad in group.ads or []
        if ad.status == "PAUSED"
    )
    return steps


def _last_part(resource: str) -> str:
    return resource.rsplit("/", 1)[-1]


def _enable_complete(found: CampaignState | None) -> bool:
    """True when the campaign is ENABLED and nothing the enable turns on is still PAUSED."""
    return found is not None and found.status == "ENABLED" and not _enable_steps(found)


def _enable_step(config: AdLoopConfig, customer_id: str, step: dict[str, Any]) -> Result:
    """Dry-run, apply and read back one item of the enable. Its read back is the item's own status in Google."""
    kind, item = step["entity_type"], step["entity_id"]
    if kind == "ad":
        ad_group_id = step["ad_group_id"]

        def read_state(result: dict[str, Any] | None) -> list[rows.AdRow]:
            names = None if result is None else [result["resource_name"]]
            return rows.ads(config, customer_id, ad_group_id, names)

        def matches(found: list[rows.AdRow]) -> bool:
            return len(found) == 1 and found[0].status == "ENABLED"

    else:
        read = rows.campaign_ref if kind == "campaign" else rows.ad_group_ref

        def read_state(_: dict[str, Any] | None) -> rows.CampaignRef | rows.AdGroupRef | None:
            return read(config, customer_id, item)

        def matches(found: rows.CampaignRef | rows.AdGroupRef | None) -> bool:
            return found is not None and found.status == "ENABLED"

    draft = enable_entity(config, customer_id=customer_id, entity_type=kind, entity_id=item)
    return drafted(config, draft, read_state, matches)


def _stopped(
    config: AdLoopConfig,
    customer_id: str,
    before: CampaignState,
    done: list[EnableStepChanged],
    step: dict[str, Any],
    outcome: dict[str, Any],
) -> EnableStopped:
    """The enable stopped at this step. Google is read so the caller sees the whole campaign as it stands now."""
    google_read, read_error = read_or_error(
        lambda: _read_whole_campaign(config, customer_id, str(before.campaign_id))
    )
    return EnableStopped.model_validate(
        {
            **outcome,
            "status": outcome.get("status", Status.REFUSED),
            "failed_step": step,
            "steps_done": done,
            "google_before": before,
            "google_read": google_read,
            "read_error": read_error,
        }
    )


def _enable_all(
    config: AdLoopConfig, customer_id: str, before: CampaignState, steps: list[dict[str, Any]]
) -> Result:
    """Enables each step in order. The first step that does not complete stops the sequence."""
    done: list[EnableStepChanged] = []
    for step in steps:
        result = _enable_step(config, customer_id, step)
        if not isinstance(result, Changed):
            return _stopped(config, customer_id, before, done, step, result.model_dump(exclude_unset=True))
        if result.matches_request is not True:
            unclear = {
                **result.model_dump(exclude_unset=True),
                "status": Status.UNCLEAR,
                "message": (
                    "Google's read after the apply does not show this item ENABLED. Nothing was retried. Read "
                    "google_read before enabling again."
                ),
            }
            return _stopped(config, customer_id, before, done, step, unclear)
        done.append(EnableStepChanged(step=step, **result.model_dump(exclude_unset=True)))
    after, read_error = read_or_error(lambda: _read_whole_campaign(config, customer_id, str(before.campaign_id)))
    if read_error is not None:
        return EnableAppliedNotReadBack(
            status=Status.APPLIED_NOT_READ_BACK,
            steps=done,
            google_before=before,
            read_error=read_error,
            message=APPLIED_NOT_READ_BACK_MESSAGE,
        )
    return EnableChanged(
        status=Status.CHANGED,
        steps=done,
        google_before=before,
        read_back=after,
        matches_request=_enable_complete(after),
    )


def enable_campaign(arguments: dict[str, Any]) -> Result:
    """Enables the campaign and what it holds that is PAUSED. Without the owner's yes it only reads and previews."""
    owner_yes: bool = arguments["owner_confirmed"]
    customer_id, config = live_context(arguments)
    campaign_id = parse_entity_id(arguments.get("campaign_id"), "campaign_id")
    before = _read_whole_campaign(config, customer_id, campaign_id)
    if before is None:
        raise ValueError("no campaign with this campaign_id in the account")
    if before.status == "REMOVED":
        raise ValueError("this campaign is REMOVED, so it cannot be enabled")
    steps = _enable_steps(before)
    if not owner_yes:
        return Preview(
            status=Status.PREVIEW,
            google_before=before,
            content=steps,
            message=(
                "Nothing was enabled. Show this content to the owner. Only after the owner's yes in chat, call this "
                "tool again with owner_confirmed true."
            ),
        )
    if not steps:
        return NothingToEnable(
            status=Status.NOTHING_TO_ENABLE,
            google_before=before,
            read_back=before,
            message="Nothing is PAUSED in the campaign, so nothing was applied.",
        )
    return _enable_all(config, customer_id, before, steps)


def pause_campaign(arguments: dict[str, Any]) -> Result:
    """Pauses the campaign: dry-run, apply and read back, with the campaign's status as Google holds it."""
    customer_id, config = live_context(arguments)
    campaign_id = parse_entity_id(arguments.get("campaign_id"), "campaign_id")

    def read() -> rows.CampaignRef | None:
        return rows.campaign_ref(config, customer_id, campaign_id)

    def is_paused(found: rows.CampaignRef | None) -> bool:
        return found is not None and found.status == "PAUSED"

    draft = pause_entity(config, customer_id=customer_id, entity_type="campaign", entity_id=campaign_id)
    return drafted(config, draft, lambda _: read(), is_paused)
