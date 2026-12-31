"""One request model per tool. Each model is the tool's input contract: call_tool validates through it, and the tool's
advertised input schema is generated from it (tools.py).

The contract is the schema the tools have always declared. Extra fields are refused, a required field must be present,
an optional field may be left out, and null is refused. Types are strict: a number is never read from a string, a
boolean is never read as a number, and a date is YYYY-MM-DD text. A whole number may be given as a float with no
fraction, as JSON Schema's integer allows; that is checked here and nowhere else, and the tool still receives the
arguments as they were given.
"""

from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field
from pydantic.json_schema import GenerateJsonSchema

from battuta_marketing.values import ACCOUNT_ID_PATTERN, MatchType

CONTRACT = ConfigDict(extra="forbid", strict=True)
# An optional field is declared with a default and no None in its type, so a null given for it is refused: pydantic does
# not validate a default, so the default covers only the field being left out.


def _whole(value: object) -> object:
    """A float with no fraction counts as a whole number, as JSON Schema's integer does. Only the check uses the
    converted value; the request is handled with the value as it was given."""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


AccountIdInput = Annotated[str, Field(pattern=ACCOUNT_ID_PATTERN)]
DayInput = Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$")]
TextInput = Annotated[str, Field(min_length=1)]
WholeNumberInput = Annotated[int, BeforeValidator(_whole)]
EntityIdInput = Annotated[WholeNumberInput | str, Field()]


def _above_zero(value: float) -> float:
    """JSON Schema's exclusiveMinimum 0: refuses only a value that is not above 0, so NaN is not refused by it."""
    if value <= 0:
        raise ValueError("must be above 0")
    return value


def _at_least_one(value: int) -> int:
    if value < 1:
        raise ValueError("must be 1 or more")
    return value


def _not_below_zero(value: float) -> float:
    """JSON Schema's minimum 0: refuses only a value below 0, so NaN is not refused by it."""
    if value < 0:
        raise ValueError("must be 0 or more")
    return value


MoneyInput = Annotated[
    float, Field(json_schema_extra={"exclusiveMinimum": 0}), AfterValidator(_above_zero)
]
AmountInput = Annotated[float, Field(json_schema_extra={"minimum": 0}), AfterValidator(_not_below_zero)]
DayCountInput = Annotated[WholeNumberInput, Field(json_schema_extra={"minimum": 1}), AfterValidator(_at_least_one)]


class _ContractSchema(GenerateJsonSchema):
    """Titles and defaults are not part of the contract, so they are not emitted. An optional field is one that may be
    left out; a null is refused for it, as for any other field, because the default is not validated."""

    def default_schema(self, schema: Any) -> Any:
        return self.generate_inner(schema["schema"])

    def field_title_should_be_set(self, schema: Any) -> bool:
        return False


def tool_schema(model: type[BaseModel]) -> dict[str, Any]:
    schema = model.model_json_schema(schema_generator=_ContractSchema)
    schema.pop("title", None)
    return schema


class CampaignStatusInput(BaseModel):
    model_config = CONTRACT
    customer_id: AccountIdInput
    login_customer_id: AccountIdInput = None


class CreateSearchCampaignInput(BaseModel):
    model_config = CONTRACT
    customer_id: AccountIdInput
    login_customer_id: AccountIdInput = None
    campaign_name: TextInput
    total_budget: MoneyInput
    start_date: DayInput
    end_date: DayInput
    max_cpc: MoneyInput
    location: Annotated[list[EntityIdInput], Field(min_length=1)] = None
    language_id: EntityIdInput = None


class ApplySearchCampaignInput(BaseModel):
    model_config = CONTRACT
    plan_id: TextInput
    owner_confirmed: bool


class SpendInput(BaseModel):
    model_config = CONTRACT
    customer_id: AccountIdInput
    login_customer_id: AccountIdInput = None
    date_range_start: DayInput
    date_range_end: DayInput


class SearchTermsInput(BaseModel):
    model_config = CONTRACT
    customer_id: AccountIdInput
    login_customer_id: AccountIdInput = None
    date_range_start: DayInput
    date_range_end: DayInput


class SignUpCountInput(BaseModel):
    model_config = CONTRACT
    customer_id: AccountIdInput
    login_customer_id: AccountIdInput = None
    date_range_start: DayInput
    date_range_end: DayInput
    landing_page_start_date: DayInput = None


class KeywordIdeasInput(BaseModel):
    model_config = CONTRACT
    customer_id: AccountIdInput
    login_customer_id: AccountIdInput = None
    seed_keywords: list[TextInput] = None
    url: str = None
    geo_target_id: str = None
    language_id: str = None


class EstimateKeyword(BaseModel):
    model_config = CONTRACT
    text: TextInput
    match_type: MatchType = None
    max_cpc: AmountInput = None


class EstimateInput(BaseModel):
    model_config = CONTRACT
    customer_id: AccountIdInput
    login_customer_id: AccountIdInput = None
    keywords: Annotated[list[EstimateKeyword], Field(min_length=1)]
    daily_budget: AmountInput = None
    geo_target_id: str = None
    language_id: str = None
    forecast_days: DayCountInput = None


class EnableCampaignInput(BaseModel):
    model_config = CONTRACT
    customer_id: AccountIdInput
    login_customer_id: AccountIdInput = None
    campaign_id: EntityIdInput
    owner_confirmed: bool


class PauseCampaignInput(BaseModel):
    model_config = CONTRACT
    customer_id: AccountIdInput
    login_customer_id: AccountIdInput = None
    campaign_id: EntityIdInput


class RaiseTotalBudgetInput(BaseModel):
    model_config = CONTRACT
    customer_id: AccountIdInput
    login_customer_id: AccountIdInput = None
    campaign_id: EntityIdInput
    total_budget: MoneyInput
    owner_confirmed: bool


class AddAdsInput(BaseModel):
    model_config = CONTRACT
    customer_id: AccountIdInput
    login_customer_id: AccountIdInput = None
    ad_group_id: EntityIdInput
    headlines: list[TextInput]
    descriptions: list[TextInput]
    final_url: TextInput
    path1: str = None
    path2: str = None
    owner_confirmed: bool


class AddKeyword(BaseModel):
    model_config = CONTRACT
    text: TextInput
    match_type: MatchType


class AddKeywordsInput(BaseModel):
    model_config = CONTRACT
    customer_id: AccountIdInput
    login_customer_id: AccountIdInput = None
    ad_group_id: EntityIdInput
    keywords: Annotated[list[AddKeyword], Field(min_length=1)]
    owner_confirmed: bool


class AddNegativeKeywordsInput(BaseModel):
    model_config = CONTRACT
    customer_id: AccountIdInput
    login_customer_id: AccountIdInput = None
    campaign_id: EntityIdInput
    keywords: Annotated[list[TextInput], Field(min_length=1)]
    match_type: MatchType = None
    owner_confirmed: bool
