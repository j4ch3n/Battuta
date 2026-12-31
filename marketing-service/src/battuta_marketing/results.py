"""What the tools return. Each outcome is a model with its status set explicitly.

call_tool serialises a result with exclude_unset, so a field the outcome does not set is absent from the JSON. The keys
are the ones the tools have always returned. A status default would be left out for the same reason, so every outcome
passes its status.

AdLoop's own dicts (draft refusals, dry-run failures, applied results) keep the keys AdLoop returned. They are carried by
models that allow extra keys, because their key sets belong to AdLoop and vary by family.
"""

from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from battuta_marketing.rows import (
    AdContentRow,
    AdGroupRef,
    AdRow,
    BudgetRow,
    CampaignRef,
    CampaignState,
    CampaignStatusRow,
    CampaignsByName,
    KeywordRow,
    NegativeRow,
)

# What Google held, as the service read it: the row models the reads build, or None when nothing was read.
Snapshot = (
    CampaignState
    | BudgetRow
    | CampaignRef
    | AdGroupRef
    | CampaignsByName
    | list[AdRow]
    | list[AdContentRow]
    | list[KeywordRow]
    | list[NegativeRow]
    | None
)


class Status(StrEnum):
    """Each status string the service returns or compares. AdLoop sets the DRY_RUN_SUCCESS, APPLIED, PARTIAL_APPLY and
    UNKNOWN_OUTCOME ones; the service passes its own statuses through when AdLoop sets others."""

    ALREADY_IN_PLACE = "ALREADY_IN_PLACE"
    APPLIED = "APPLIED"
    APPLIED_NOT_READ_BACK = "APPLIED_NOT_READ_BACK"
    CHANGED = "CHANGED"
    CREATED = "CREATED"
    DRY_RUN_SUCCESS = "DRY_RUN_SUCCESS"
    NOT_CONFIGURED = "NOT_CONFIGURED"
    NOTHING_TO_ENABLE = "NOTHING_TO_ENABLE"
    PARTIAL_APPLY = "PARTIAL_APPLY"
    PREVIEW = "PREVIEW"
    READ = "READ"
    READY_TO_APPLY = "READY_TO_APPLY"
    REFUSED = "REFUSED"
    UNCLEAR = "UNCLEAR"
    UNKNOWN_OUTCOME = "UNKNOWN_OUTCOME"
    UNREADABLE = "UNREADABLE"


class KeywordRef(BaseModel):
    """A keyword, or a negative keyword, that an add reports as missing from Google: its text and match type."""

    model_config = ConfigDict(extra="forbid")

    text: str
    match_type: str


class Result(BaseModel):
    """The write results. The envelope fields are set only by the tools that return them: google_before and content by
    the adds, enables and budget raises, and missing_keywords by the keyword adds."""

    model_config = ConfigDict(extra="forbid")

    google_before: Snapshot = None
    content: Any = None
    missing_keywords: list[KeywordRef] = []


class AdLoopResult(Result):
    """An AdLoop dict returned as AdLoop gave it: a draft refusal or a dry-run failure."""

    model_config = ConfigDict(extra="allow")


class AdLoopReport(BaseModel):
    """An AdLoop read returned as AdLoop gave it, with the keys AdLoop gave."""

    model_config = ConfigDict(extra="allow")


class AlreadyInPlace(Result):
    status: Literal[Status.ALREADY_IN_PLACE]
    google_read: Snapshot
    message: str


class Preview(Result):
    status: Literal[Status.PREVIEW]
    message: str


class NothingToEnable(Result):
    status: Literal[Status.NOTHING_TO_ENABLE]
    read_back: Snapshot
    message: str


class Changed(Result):
    status: Literal[Status.CHANGED]
    plan_id: str
    result: Any
    read_back: Snapshot
    matches_request: bool


class AppliedNotReadBack(Result):
    status: Literal[Status.APPLIED_NOT_READ_BACK]
    plan_id: str
    result: Any
    read_error: str
    message: str


class Unconfirmed(Result):
    """An apply that did not confirm its change. AdLoop's keys from the apply (error, created, operation) are kept."""

    model_config = ConfigDict(extra="allow")

    status: Literal[Status.UNCLEAR, Status.UNKNOWN_OUTCOME, Status.PARTIAL_APPLY]
    plan_id: str
    google_read: Snapshot
    read_error: str | None
    message: str


class EnableItemStep(BaseModel):
    """An enable step for the campaign or one of its ad groups."""

    model_config = ConfigDict(extra="forbid")

    entity_type: Literal["campaign", "ad_group"]
    entity_id: str
    name: str


class EnableAdStep(BaseModel):
    """An enable step for one ad, with the ad group it is in."""

    model_config = ConfigDict(extra="forbid")

    entity_type: Literal["ad"]
    entity_id: str
    ad_group_id: str


EnableStep = EnableItemStep | EnableAdStep


class EnableStepChanged(Changed):
    """One item of an enable that changed: the campaign, an ad group or an ad."""

    step: EnableStep


class EnableChanged(Result):
    status: Literal[Status.CHANGED]
    steps: list[EnableStepChanged]
    read_back: Snapshot
    matches_request: bool


class EnableAppliedNotReadBack(Result):
    status: Literal[Status.APPLIED_NOT_READ_BACK]
    steps: list[EnableStepChanged]
    read_error: str
    message: str


class EnableStopped(Result):
    """An enable that stopped at one item. Its status is AdLoop's for that item, or REFUSED when AdLoop gave none, so
    it is a string. The keys of the item's own result are kept."""

    model_config = ConfigDict(extra="allow")

    status: str
    failed_step: EnableStep
    steps_done: list[EnableStepChanged]
    google_read: Snapshot
    read_error: str | None


class PreviewBidding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    strategy: str
    max_cpc: float


class PreviewLocation(BaseModel):
    """A location the campaign targets. The name is null for a geo target ID the service does not name."""

    model_config = ConfigDict(extra="forbid")

    geo_target_id: str
    name: str | None


class PreviewLanguage(BaseModel):
    """The campaign's language. The name is null for a language ID the service does not name."""

    model_config = ConfigDict(extra="forbid")

    language_id: str
    name: str | None


class CampaignPreview(BaseModel):
    """The campaign a create would make, as the owner is shown it before the apply."""

    model_config = ConfigDict(extra="forbid")

    customer_id: str
    campaign_name: str
    campaign_type: str
    total_budget: float
    start_date: str
    end_date: str
    bidding: PreviewBidding
    locations: list[PreviewLocation]
    location_option: str
    language: PreviewLanguage
    ad_group_name: str


class CreateChecked(Result):
    """A campaign preview that Google's dry run passed, with the checks it ran. Nothing is created until the owner's yes."""

    status: Literal[Status.READY_TO_APPLY]
    preview: CampaignPreview
    checks: Any
    message: str


class Created(Result):
    status: Literal[Status.CREATED]
    campaign_id: int
    ad_group_id: int
    read_back: Snapshot
    matches_request: bool


class CreatedNotReadBack(Result):
    status: Literal[Status.APPLIED_NOT_READ_BACK]
    campaign_id: int
    ad_group_id: int
    read_error: str
    message: str


class CampaignUnconfirmed(Result):
    """A campaign create that did not confirm. AdLoop's error for the apply is kept as it is."""

    status: Literal[Status.UNCLEAR, Status.UNKNOWN_OUTCOME, Status.PARTIAL_APPLY]
    error: Any
    google_read: Snapshot
    read_error: str | None
    message: str


class CampaignStatusReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    customer_id: str
    campaigns: list[CampaignStatusRow]


class CampaignSpend(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int | str
    name: str
    spend: float
    clicks: int


class SpendReport(BaseModel):
    """Spend and clicks per campaign for a window. A window with no rows totals 0, an int, as it always has."""

    model_config = ConfigDict(extra="forbid")

    customer_id: str
    campaigns: list[CampaignSpend]
    total_spend: int | float
    total_clicks: int


class SearchTerm(BaseModel):
    model_config = ConfigDict(extra="forbid")

    search_term: str
    status: str
    campaign_id: int | str
    campaign_name: str
    ad_group_id: int | str
    ad_group_name: str
    clicks: int
    impressions: int
    spend: float
    google_recorded_conversions: float


class SearchTermsReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    customer_id: str
    search_terms: list[SearchTerm]


class ConversionCampaign(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int | str
    name: str
    google_recorded_conversions: float


class LandingSignUps(BaseModel):
    """The landing page's own sign-up count. read_error is set only when the page could not be read."""

    model_config = ConfigDict(extra="forbid")

    status: Literal[Status.NOT_CONFIGURED, Status.READ, Status.UNREADABLE]
    sign_ups: int | None
    window: str
    message: str
    read_error: str | None = None


class SignUpReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    customer_id: str
    campaigns: list[ConversionCampaign]
    total_google_recorded_conversions: int | float
    landing_page_sign_ups: LandingSignUps


class BudgetVerdict(StrEnum):
    """The budget check's verdict on spend against the total budget. UNREADABLE gives no verdict."""

    OK = "OK"
    WARN = "WARN"
    PAUSE = "PAUSE"
    UNREADABLE = "UNREADABLE"


class AdTestVerdict(StrEnum):
    """The test check's verdict on clicks and sign-ups. UNREADABLE gives no verdict."""

    NOT_ENOUGH_CLICKS = "NOT_ENOUGH_CLICKS"
    CONTINUE = "CONTINUE"
    OWNER_DECIDES = "OWNER_DECIDES"
    STOP_OR_CHANGE = "STOP_OR_CHANGE"
    UNREADABLE = "UNREADABLE"


class BudgetCheck(BaseModel):
    """A campaign's spend over its run so far, against its total budget. The ratio is null when there is no ratio: the
    total is 0 or missing, or the campaign could not be read, and read_error then names the failure. The status is
    Google's status for the campaign (ENABLED, PAUSED, ...), null when the campaign could not be read."""

    model_config = ConfigDict(extra="forbid")

    customer_id: str
    campaign_id: str
    status: str | None
    verdict: BudgetVerdict
    spend: float | None
    total_budget: float | None
    ratio: float | None
    message: str
    read_error: str | None


class AdTestResult(BaseModel):
    """A campaign's clicks from Google and sign-ups from the landing page's own count, over the campaign's run so far.
    The landing page's read is set when it was made; read_error names a Google failure."""

    model_config = ConfigDict(extra="forbid")

    customer_id: str
    campaign_id: str
    verdict: AdTestVerdict
    clicks: int | None
    rate: float | None
    landing_page_sign_ups: LandingSignUps | None
    message: str
    read_error: str | None
