"""Fake Google Ads client for tests: stands in for the google-ads client at AdLoop's client boundary.

No account, network call or credential is involved. Requests and rows use the google-ads v25 proto
types AdLoop pins, so a field the real client would reject is rejected here too. Of a query's WHERE
clause, only campaign.id and campaign.name equality are evaluated; the rest is returned unfiltered.
"""

import itertools
import re
from types import SimpleNamespace

from google.ads.googleads.v25.services.types import google_ads_service as gas

_ID_CLAUSE = re.compile(r"campaign\.id = (\d+)")
_NAME_CLAUSE = re.compile(r"campaign\.name = '((?:[^'\\]|\\.)*)'")


def _unescape(text: str) -> str:
    return re.sub(r"\\(.)", r"\1", text)


def _row(campaign: dict) -> gas.GoogleAdsRow:
    row = gas.GoogleAdsRow()
    row.campaign.id = campaign["id"]
    row.campaign.name = campaign["name"]
    row.campaign.status = campaign["status"]
    row.campaign.start_date_time = campaign["start_date_time"]
    row.campaign.end_date_time = campaign["end_date_time"]
    row.campaign_budget.total_amount_micros = campaign["total_amount_micros"]
    return row


class _GoogleAdsService:
    def __init__(self, owner: "FakeGoogleAds"):
        self._owner = owner

    def search(self, customer_id: str, query: str):
        self._owner.searches.append((customer_id, query))
        self._owner.calls.append("search")
        if self._owner.error is not None:
            raise self._owner.error
        return iter(list(self._owner.rows) + self._owner.matching_rows(query))

    def mutate(self, request=None, **kwargs):
        owner = self._owner
        if request.validate_only:
            owner.calls.append("validate")
            if owner.reject_validation is not None:
                raise owner.reject_validation
            return gas.MutateGoogleAdsResponse()
        owner.calls.append("apply")
        response = owner.create_from_request(request)
        if owner.lose_response_after_apply:
            raise RuntimeError("DEADLINE_EXCEEDED: the response was lost after the change was applied")
        return response


class FakeGoogleAds:
    def __init__(self):
        self.rows: list = []
        self.error: Exception | None = None
        self.searches: list[tuple[str, str]] = []
        self.configs: list = []
        # Ordered Google calls: "search" (a read), "validate" (a dry run), "apply" (a live mutate).
        self.calls: list[str] = []
        # Campaigns the live mutates created, as Google would hold them.
        self.campaigns: list[dict] = []
        self.reject_validation: Exception | None = None
        self.lose_response_after_apply = False
        self._ids = itertools.count(1001)
        self._budgets: dict[str, int] = {}

    def client_factory(self, config):
        self.configs.append(config)
        return self

    def get_service(self, name: str):
        assert name == "GoogleAdsService"
        return _GoogleAdsService(self)

    def get_type(self, name: str):
        return getattr(gas, name)()

    def matching_rows(self, query: str) -> list[gas.GoogleAdsRow]:
        id_clause, name_clause = _ID_CLAUSE.search(query), _NAME_CLAUSE.search(query)
        return [
            _row(campaign)
            for campaign in self.campaigns
            if (id_clause is None or str(campaign["id"]) == id_clause.group(1))
            and (name_clause is None or campaign["name"] == _unescape(name_clause.group(1)))
        ]

    def create_from_request(self, request) -> gas.MutateGoogleAdsResponse:
        """Creates what a live mutate asks for; a budget must come before the campaign that uses it."""
        customer_id = request.customer_id
        budgets: dict[str, str] = {}
        responses = []
        for operation in request.mutate_operations:
            kind = type(operation).pb(operation).WhichOneof("operation")
            if kind == "campaign_budget_operation":
                budget = operation.campaign_budget_operation.create
                resource = f"customers/{customer_id}/campaignBudgets/{next(self._ids)}"
                budgets[budget.resource_name] = resource
                self._budgets[resource] = budget.total_amount_micros
                responses.append(("campaign_budget_result", resource))
            elif kind == "campaign_operation":
                campaign = operation.campaign_operation.create
                if campaign.campaign_budget not in budgets:
                    raise ValueError(f"campaign_budget {campaign.campaign_budget} is not created earlier in the request")
                campaign_id = next(self._ids)
                resource = f"customers/{customer_id}/campaigns/{campaign_id}"
                self.campaigns.append(
                    {
                        "id": campaign_id,
                        "name": campaign.name,
                        "status": campaign.status.name,
                        "start_date_time": campaign.start_date_time,
                        "end_date_time": campaign.end_date_time,
                        "total_amount_micros": self._budgets[budgets[campaign.campaign_budget]],
                    }
                )
                responses.append(("campaign_result", resource))
            else:
                raise ValueError(f"the fake does not create {kind}")
        response = gas.MutateGoogleAdsResponse()
        for field, resource in responses:
            result = gas.MutateOperationResponse()
            getattr(result, field).resource_name = resource
            response.mutate_operation_responses.append(result)
        return response


def campaign_row(campaign_id: int, name: str, status: str) -> SimpleNamespace:
    return SimpleNamespace(campaign=SimpleNamespace(id=campaign_id, name=name, status=status))
