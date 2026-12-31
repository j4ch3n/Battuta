"""The D1 sign-up count queries: one COUNT of the sign-ups table, with the created_at filter only when a start date is given,
and nothing that names an email. The module holds only these constants."""

import re

import pytest

from battuta_marketing import d1_queries

COUNT_QUERY = re.compile(r"SELECT COUNT\(\*\) AS total FROM sign_ups( WHERE created_at >= \?)?")


def _query_constants() -> dict[str, str]:
    return {name: value for name, value in vars(d1_queries).items() if name.isupper()}


def test_the_module_holds_the_all_time_and_since_count_queries_and_nothing_else():
    assert sorted(_query_constants()) == ["ALL_TIME_SQL", "SINCE_SQL"]


@pytest.mark.parametrize("name", ["ALL_TIME_SQL", "SINCE_SQL"])
def test_each_query_is_the_one_count_of_the_sign_ups_table(name):
    assert COUNT_QUERY.fullmatch(_query_constants()[name])


def test_only_the_since_query_filters_by_start_date():
    assert "WHERE" not in d1_queries.ALL_TIME_SQL
    assert d1_queries.SINCE_SQL.endswith("WHERE created_at >= ?")


@pytest.mark.parametrize("name", ["ALL_TIME_SQL", "SINCE_SQL"])
def test_no_query_names_an_email(name):
    assert "email" not in _query_constants()[name].lower()
