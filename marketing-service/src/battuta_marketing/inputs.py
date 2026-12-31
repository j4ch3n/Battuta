"""One request model per tool. Each model is the tool's input contract: call_tool validates through it, hands the validated
model to the tool, and the tool's advertised input schema is generated from it (tools.py).

The contract is the schema the tools have always declared. Extra fields are refused, a required field must be present,
and an optional field may be left out. Types are strict: a number is never read from a string, a boolean is never read as
a number, and a null is refused by pydantic for any field that is given. The rules for IDs, dates, money and names are in
values.py. A whole number may be given as a float with no fraction, as JSON Schema's integer allows; it is checked here
and passed on as it was given.
"""

from datetime import date
from typing import Annotated, Any, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    ValidationInfo,
    ValidatorFunctionWrapHandler,
    WrapValidator,
    field_validator,
    model_validator,
)
from pydantic.json_schema import GenerateJsonSchema

from battuta_marketing import settings
from battuta_marketing.values import AccountId, Amount, CampaignName, CriterionId, Day, EntityId, MatchType, Money

CONTRACT = ConfigDict(extra="forbid", strict=True)


def _whole_as_given(value: object, handler: ValidatorFunctionWrapHandler) -> Any:
    """A float with no fraction counts as a whole number, as JSON Schema's integer does. It is passed on as it was given,
    so the check is the only thing that uses it as a whole number."""
    if isinstance(value, float) and value.is_integer():
        return value
    return handler(value)


def _at_least_one(value: int) -> int:
    if value < 1:
        raise ValueError("must be 1 or more")
    return value


def _has_items(values: list[str]) -> list[str]:
    if not values:
        raise ValueError("must have at least one item")
    return values


def _unique(values: list[str]) -> list[str]:
    return list(dict.fromkeys(values))


TextInput = Annotated[str, Field(min_length=1)]
DayCountInput = Annotated[
    int, WrapValidator(_whole_as_given), Field(json_schema_extra={"minimum": 1}), AfterValidator(_at_least_one)
]


class _ContractSchema(GenerateJsonSchema):
    """Titles and defaults are not part of the contract, so they are not emitted. An optional field is one that may be
    left out; a null is refused for it, as for any other field."""

    def default_schema(self, schema: Any) -> Any:
        return self.generate_inner(schema["schema"])

    def field_title_should_be_set(self, schema: Any) -> bool:
        return False


def tool_schema(model: type[BaseModel]) -> dict[str, Any]:
    schema = model.model_json_schema(schema_generator=_ContractSchema)
    schema.pop("title", None)
    return schema


class ContractModel(BaseModel):
    """The base of every request model: strict types and no extra fields. An optional field is typed without None, with
    a default of None, so pydantic refuses an explicit null for it and the default covers only the field being left out."""

    model_config = CONTRACT


class AccountRequest(ContractModel):
    """The account a tool names: its customer ID, and the login account when the call goes through one. Omitted, the
    login account is the empty string, which is how AdLoop is told there is none."""

    customer_id: AccountId
    login_customer_id: AccountId = ""


class CampaignRequest(AccountRequest):
    """A tool that names one campaign of the account."""

    campaign_id: EntityId


class WindowRequest(AccountRequest):
    """A tool that reads an account over a window of days, both ends included."""

    date_range_start: Day
    date_range_end: Day

    @field_validator("date_range_end")
    @classmethod
    def _ordered(cls, value: str, info: ValidationInfo) -> str:
        start = info.data.get("date_range_start")
        if start is not None and date.fromisoformat(value) < date.fromisoformat(start):
            raise ValueError("date_range_end must not be before date_range_start")
        return value


class CampaignStatusInput(AccountRequest):
    pass


class BudgetCheckInput(CampaignRequest):
    pass


class AdTestResultInput(CampaignRequest):
    pass


class CreateSearchCampaignInput(AccountRequest):
    campaign_name: CampaignName
    total_budget: Money
    start_date: Day
    end_date: Day
    max_cpc: Money
    location: Annotated[
        list[CriterionId],
        Field(min_length=1, default_factory=lambda: list(settings.load().default_location)),
        AfterValidator(_unique),
    ]
    language_id: CriterionId = Field(default_factory=lambda: settings.load().default_language_id)

    @field_validator("end_date")
    @classmethod
    def _campaign_length(cls, value: str, info: ValidationInfo) -> str:
        start = info.data.get("start_date")
        if start is None:
            return value
        limits = settings.load()
        days = (date.fromisoformat(value) - date.fromisoformat(start)).days
        if not limits.min_campaign_days <= days <= limits.max_campaign_days:
            raise ValueError(
                f"end_date must be {limits.min_campaign_days} to {limits.max_campaign_days} days after start_date; "
                f"it is {days} days after"
            )
        return value


class ApplySearchCampaignInput(ContractModel):
    plan_id: TextInput
    owner_confirmed: bool

    @field_validator("owner_confirmed")
    @classmethod
    def _owner_said_yes(cls, value: bool) -> bool:
        if not value:
            raise ValueError("must be true: a campaign is created only after the owner's yes in chat")
        return value


class SpendInput(WindowRequest):
    pass


class SearchTermsInput(WindowRequest):
    pass


class SignUpCountInput(WindowRequest):
    landing_page_start_date: Day = None


class KeywordIdeasInput(AccountRequest):
    seed_keywords: list[TextInput] = []
    url: str = ""
    geo_target_id: str = None
    language_id: str = None

    @model_validator(mode="after")
    def _seed_or_url(self) -> Self:
        if not any(text.strip() for text in self.seed_keywords) and not self.url:
            raise ValueError("seed_keywords or url required: keyword ideas start from keywords, a web address, or both")
        return self


class EstimateKeyword(ContractModel):
    text: TextInput
    match_type: MatchType = None
    max_cpc: Amount = None


class EstimateInput(AccountRequest):
    keywords: Annotated[list[EstimateKeyword], Field(min_length=1)]
    daily_budget: Amount = None
    geo_target_id: str = None
    language_id: str = None
    forecast_days: DayCountInput = None


class EnableCampaignInput(CampaignRequest):
    owner_confirmed: bool


class PauseCampaignInput(CampaignRequest):
    pass


class RaiseTotalBudgetInput(CampaignRequest):
    total_budget: Money
    owner_confirmed: bool


class AddAdsInput(AccountRequest):
    ad_group_id: EntityId
    headlines: Annotated[list[TextInput], AfterValidator(_has_items)]
    descriptions: Annotated[list[TextInput], AfterValidator(_has_items)]
    final_url: TextInput
    path1: str = ""
    path2: str = ""
    owner_confirmed: bool


class AddKeyword(ContractModel):
    text: TextInput
    match_type: MatchType


class AddKeywordsInput(AccountRequest):
    ad_group_id: EntityId
    keywords: Annotated[list[AddKeyword], Field(min_length=1)]
    owner_confirmed: bool


class AddNegativeKeywordsInput(AccountRequest):
    campaign_id: EntityId
    keywords: Annotated[list[TextInput], Field(min_length=1)]
    match_type: MatchType = "EXACT"
    owner_confirmed: bool
