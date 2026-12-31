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


class EnableStepChanged(Changed):
    """One item of an enable that changed: the campaign, an ad group or an ad."""

    step: dict[str, Any]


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
    failed_step: dict[str, Any]
    steps_done: list[EnableStepChanged]
    google_read: Snapshot
    read_error: str | None


class CreateChecked(Result):
    """A campaign preview that is ready to apply, with the checks Google ran in its dry run."""

    status: Literal[Status.READY_TO_APPLY]
    plan_id: str
    preview: dict[str, Any]
    checks: Any
    message: str


class Created(Result):
    status: Literal[Status.CREATED]
    plan_id: str
    campaign_id: int
    ad_group_id: int
    read_back: Snapshot
    matches_request: bool


class CreatedNotReadBack(Result):
    status: Literal[Status.APPLIED_NOT_READ_BACK]
    plan_id: str
    campaign_id: int
    ad_group_id: int
    read_error: str
    message: str


class CampaignUnconfirmed(Result):
    """A campaign create that did not confirm. AdLoop's error for the apply is kept as it is."""

    status: Literal[Status.UNCLEAR, Status.UNKNOWN_OUTCOME, Status.PARTIAL_APPLY]
    plan_id: str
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
