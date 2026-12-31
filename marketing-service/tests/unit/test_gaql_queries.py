"""The GAQL in gaql_queries is well formed, names fields that exist in Google's typed classes, and lives nowhere else.

It checks field names, the FROM resource and clause order only. It does not check GAQL grammar or that fields are
compatible with each other; validate_only covers that when a query runs.
"""

import importlib
import pathlib
import re

import pytest
from adloop.ads.client import GOOGLE_ADS_API_VERSION

import battuta_marketing
from battuta_marketing import gaql_queries

_ROW = importlib.import_module(
    f"google.ads.googleads.{GOOGLE_ADS_API_VERSION}.services.types.google_ads_service"
).GoogleAdsRow.pb()
_FIELD = r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+"
_CLAUSE = re.compile(r"\b(SELECT|FROM|WHERE|ORDER\s+BY|LIMIT)\b")
_CLAUSE_ORDER = re.compile(r"SELECT FROM( WHERE)?( ORDER BY)?( LIMIT)?")
# The Google Ads resources a GAQL query reads from: the ones gaql_queries uses, plus the others a query could name. A SELECT
# that reads from one of these outside gaql_queries is GAQL text in the wrong place. Other SQL, such as the D1 sign-up
# count, names other tables and is not matched.
_GOOGLE_RESOURCES = (
    "ad_group",
    "ad_group_ad",
    "ad_group_criterion",
    "campaign",
    "campaign_budget",
    "campaign_criterion",
    "customer",
    "keyword_plan",
    "keyword_view",
    "search_term_view",
)
_GAQL_TEXT = re.compile(r"\bSELECT\b.{0,400}?\bFROM\s+(?:" + "|".join(_GOOGLE_RESOURCES) + r")\b", re.DOTALL)
_SOURCE = pathlib.Path(battuta_marketing.__file__).parent


def _gaql_outside(text: str) -> bool:
    return _GAQL_TEXT.search(text) is not None


@pytest.mark.parametrize(
    ("text", "leaks"),
    [
        ("SELECT campaign.id, campaign.name FROM campaign WHERE campaign.id = 1", True),
        ("query = 'SELECT ad_group.id FROM ad_group'", True),
        ("SELECT COUNT(*) AS total FROM sign_ups", False),
        ("SELECT COUNT(*) AS total FROM sign_ups WHERE created_at >= ?", False),
    ],
)
def test_the_leak_check_flags_google_ads_query_text_and_not_other_sql(text, leaks):
    assert _gaql_outside(text) is leaks


def test_the_leak_check_covers_every_resource_gaql_queries_reads_from():
    used = {
        resource
        for name, value in vars(gaql_queries).items()
        if not name.startswith("_") and isinstance(value, str)
        for resource in re.findall(r"\bFROM\s+(\w+)", value)
    }

    assert used <= set(_GOOGLE_RESOURCES)


def _field_exists(path: list[str]) -> bool:
    descriptor = _ROW.DESCRIPTOR
    for depth, part in enumerate(path):
        field = descriptor.fields_by_name.get(part)
        if field is None:
            return False
        if depth < len(path) - 1:
            if field.message_type is None:
                return False
            descriptor = field.message_type
    return True


def _problems(query: str) -> list[str]:
    filled = re.sub(r"\{\w+\}", "1", query)
    if re.search(r"[{}]", filled):
        return ["placeholder left over"]
    text = re.sub(r"'[^']*'", "''", filled)
    problems = []
    clauses = [" ".join(word.split()) for word in _CLAUSE.findall(text)]
    if not _CLAUSE_ORDER.fullmatch(" ".join(clauses)):
        problems.append(f"clauses out of order: {' '.join(clauses)}")
    select = re.search(r"\bSELECT\b(.*?)\bFROM\b", text, re.DOTALL)
    resource = re.search(r"\bFROM\s+(\w+)", text)
    if select is None or resource is None:
        return problems + ["no SELECT list or FROM resource"]
    for item in select.group(1).split(","):
        if not re.fullmatch(_FIELD, item.strip()):
            problems.append(f"not a field name in SELECT: {item.strip()!r}")
    if not _field_exists([resource.group(1)]):
        problems.append(f"unknown FROM resource: {resource.group(1)}")
    for field in re.findall(rf"\b{_FIELD}\b", text):
        if not _field_exists(field.split(".")):
            problems.append(f"unknown field: {field}")
    return problems


def test_gaql_queries_are_well_formed_and_only_in_gaql_queries():
    public = {name: value for name, value in vars(gaql_queries).items() if not name.startswith("_")}
    assert public, "gaql_queries has no public constants"
    print(f"GAQL constants checked: {', '.join(sorted(public))}")
    for name, value in public.items():
        assert isinstance(value, str), f"{name} is not a query string"
        assert value.strip(), f"{name} is empty"
        assert _problems(value) == [], f"{name}: {_problems(value)}"
    sources = [path for path in _SOURCE.rglob("*.py") if path.name != "gaql_queries.py"]
    assert sources, "found no source modules to scan"
    leaks = [path.name for path in sources if _GAQL_TEXT.search(path.read_text())]
    assert leaks == [], f"GAQL text outside gaql_queries.py: {leaks}"


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("SELECT campaign.id, campaign.nmae FROM campaign WHERE campaign.id = {campaign_id}", "campaign.nmae"),
        ("SELECT campaign.id, campaign.name FROM campaigns WHERE campaign.id = {campaign_id}", "campaigns"),
        ("SELECT campaign.id WHERE campaign.id = {campaign_id} FROM campaign", "clauses out of order"),
    ],
)
def test_checks_reject_bad_queries(query, expected):
    assert any(expected in problem for problem in _problems(query))
