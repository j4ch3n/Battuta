"""Add keywords to an ad group, and negative keywords to a campaign.

An add reads what Google holds before it drafts anything. A requested keyword Google already holds is not drafted; an add
where every requested keyword is already there is reported as ALREADY_IN_PLACE, or as a preview with nothing to add. An
add reports the keywords that are missing (missing_keywords) and drafts only those. Without the owner's yes the draft
is returned as a preview and retired. With it, the keywords are dry-run, added and read back.
"""

from typing import Any

from adloop.ads.write import add_negative_keywords as draft_negative_keywords
from adloop.ads.write import draft_keywords

from battuta_marketing import rows
from battuta_marketing.accounts import require_fields
from battuta_marketing.plans import already_in_place, drafted, live_context, previewed, with_read_and_content
from battuta_marketing.results import KeywordRef, Preview, Result, Status
from battuta_marketing.rows import KeywordRow, NegativeRow
from battuta_marketing.values import parse_entity_id

_NEGATIVES_ALREADY_MESSAGE = (
    "A read of Google ran first and shows every requested negative keyword in this campaign. Nothing was drafted or "
    "applied."
)
_KEYWORDS_ALREADY_MESSAGE = (
    "A read of Google ran first and shows every requested keyword in this ad group. Nothing was drafted or applied."
)


def _not_removed(keyword_rows: list[KeywordRow]) -> list[KeywordRow]:
    return [row for row in keyword_rows if row.status != "REMOVED"]


def add_keywords(arguments: dict[str, Any]) -> Result:
    owner_yes: bool = arguments["owner_confirmed"]
    # The schema sets no minimum on the ID, so an empty one is refused here.
    require_fields(arguments, ["ad_group_id"])
    customer_id, config = live_context(arguments)
    ad_group_id = parse_entity_id(arguments["ad_group_id"], "ad_group_id")
    keywords = arguments["keywords"]

    before = _not_removed(rows.keywords(config, customer_id, ad_group_id, None))
    present = {(row.text, row.match_type) for row in before}
    missing_keywords = [
        keyword for keyword in keywords if (keyword["text"], keyword["match_type"]) not in present
    ]
    # The report: each requested keyword Google does not hold in this ad group. Only these are drafted.
    report = [KeywordRef(text=keyword["text"], match_type=keyword["match_type"]) for keyword in missing_keywords]
    if not missing_keywords:
        if owner_yes:
            return already_in_place(before, _KEYWORDS_ALREADY_MESSAGE).model_copy(update={"missing_keywords": []})
        return Preview(
            status=Status.PREVIEW,
            google_before=before,
            content={"keywords": []},
            missing_keywords=[],
            message="Nothing would be added: every requested keyword is already in this ad group. Nothing was created.",
        )
    requested = sorted((item.text, item.match_type) for item in report)
    draft = draft_keywords(config, customer_id=customer_id, ad_group_id=ad_group_id, keywords=missing_keywords)
    if not owner_yes:
        return previewed(before, draft).model_copy(update={"missing_keywords": report})

    def read_back(result: dict[str, Any] | None) -> list[KeywordRow]:
        names = None if result is None else result["resource_names"]
        return rows.keywords(config, customer_id, ad_group_id, names)

    def matches(found: list[KeywordRow]) -> bool:
        return sorted((row.text, row.match_type) for row in found) == requested

    result = drafted(config, draft, read_back, matches)
    return with_read_and_content(before, draft, result).model_copy(update={"missing_keywords": report})


def add_negative_keywords(arguments: dict[str, Any]) -> Result:
    owner_yes: bool = arguments["owner_confirmed"]
    # The schema sets no minimum on the ID, so an empty one is refused here.
    require_fields(arguments, ["campaign_id"])
    customer_id, config = live_context(arguments)
    campaign_id = parse_entity_id(arguments["campaign_id"], "campaign_id")
    match_type = arguments.get("match_type", "EXACT")
    keywords = arguments["keywords"]

    # Read before drafting, every time: Google, not process memory, decides a repeat.
    before = rows.negatives(config, customer_id, campaign_id, None)
    present = {(row.text, row.match_type) for row in before if row.negative}
    missing_keywords = [text for text in keywords if (text, match_type) not in present]
    # The report: each requested negative keyword the campaign does not hold. Only these are drafted.
    report = [KeywordRef(text=text, match_type=match_type) for text in missing_keywords]
    if not missing_keywords:
        if owner_yes:
            return already_in_place(before, _NEGATIVES_ALREADY_MESSAGE).model_copy(update={"missing_keywords": []})
        return Preview(
            status=Status.PREVIEW,
            google_before=before,
            content={"keywords": []},
            missing_keywords=[],
            message=(
                "Nothing would be added: every requested negative keyword is already in this campaign. Nothing was "
                "created."
            ),
        )
    requested = sorted((text, match_type) for text in missing_keywords)
    draft = draft_negative_keywords(
        config, customer_id=customer_id, campaign_id=campaign_id, keywords=missing_keywords, match_type=match_type
    )
    if not owner_yes:
        return previewed(before, draft).model_copy(update={"missing_keywords": report})

    def read_back(result: dict[str, Any] | None) -> list[NegativeRow]:
        names = None if result is None else result["resource_names"]
        return rows.negatives(config, customer_id, campaign_id, names)

    def matches(found: list[NegativeRow]) -> bool:
        return all(row.negative for row in found) and sorted(
            (row.text, row.match_type) for row in found
        ) == requested

    result = drafted(config, draft, read_back, matches)
    return with_read_and_content(before, draft, result).model_copy(update={"missing_keywords": report})
