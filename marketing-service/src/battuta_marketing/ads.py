"""Add a paused Responsive Search Ad to an ad group.

The add reads the ad group's ads before it drafts anything. An identical ad already in the group is reported as
ALREADY_IN_PLACE, and nothing is drafted. Without the owner's yes the draft is returned as a preview and retired. With
it, the ad is dry-run, created and read back.
"""

from typing import Any

from adloop.ads.write import draft_responsive_search_ad

from battuta_marketing import rows
from battuta_marketing.accounts import require_fields
from battuta_marketing.plans import already_in_place, drafted, live_context, previewed, with_read_and_content
from battuta_marketing.results import Result
from battuta_marketing.rows import AdContentRow
from battuta_marketing.values import parse_entity_id

_AD_ALREADY_MESSAGE = (
    "A read of Google ran first and shows an identical ad in this ad group. Nothing was drafted or applied."
)


def _is_same_ad(ad: AdContentRow, content: dict[str, Any]) -> bool:
    return (
        ad.headlines == content["headlines"]
        and ad.descriptions == content["descriptions"]
        and ad.final_urls == [content["final_url"]]
        and ad.path1 == content["path1"]
        and ad.path2 == content["path2"]
    )


def add_ads(arguments: dict[str, Any]) -> Result:
    owner_yes: bool = arguments["owner_confirmed"]
    # The schema sets no minimum on the ID or on the headlines and descriptions arrays, so an empty one is refused here.
    require_fields(arguments, ["ad_group_id", "headlines", "descriptions"])
    customer_id, config = live_context(arguments)
    ad_group_id = parse_entity_id(arguments["ad_group_id"], "ad_group_id")
    content = {
        "headlines": arguments["headlines"],
        "descriptions": arguments["descriptions"],
        "final_url": arguments["final_url"],
        "path1": arguments.get("path1", ""),
        "path2": arguments.get("path2", ""),
    }
    # Read before drafting. A new ad's headlines are not in the read, so an identical ad is what the read can show.
    before = rows.ad_contents(config, customer_id, ad_group_id, None)
    if owner_yes and any(_is_same_ad(ad, content) for ad in before):
        return already_in_place(before, _AD_ALREADY_MESSAGE)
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
        return previewed(before, draft)

    def read_back(result: dict[str, Any] | None) -> list[AdContentRow]:
        names = None if result is None else [result["resource_name"]]
        return rows.ad_contents(config, customer_id, ad_group_id, names)

    def matches(found: list[AdContentRow]) -> bool:
        return len(found) == 1 and found[0].status == "PAUSED" and _is_same_ad(found[0], content)

    return with_read_and_content(before, draft, drafted(config, draft, read_back, matches))
