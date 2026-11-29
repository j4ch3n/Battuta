import pytest
from wetext import Normalizer

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Shipped on 2024-03-15 at 10:30.", "Shipped on the fifteenth of march twenty twenty four at ten thirty."),
        ("发布日期是2024-03-15，上午10:30开始。", "发布日期是二零二四年三月十五日，上午十点三十分开始。"),
    ],
    ids=["english", "chinese"],
)
def test_wetext_speaks_iso_dates_and_times(text, expected):
    """The speech engine relies on wetext's configuration reading ISO dates and clock times as words."""
    assert Normalizer(lang="auto", operator="tn").normalize(text) == expected
