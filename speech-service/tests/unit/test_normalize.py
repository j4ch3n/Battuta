import logging

import pytest

from battuta_speech.normalize import Normalizer, load_lexicon, number_words

LETTERS = set("abcdefghijklmnopqrstuvwxyz")
WORDS = {"i", "use", "sherpa", "dollar", "dollars", "percent", "and", "plus", "at", "equals", "hello", "don't", "costs"}


@pytest.fixture
def normalizer():
    return Normalizer(LETTERS | WORDS)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Kubernetes", "k u b e r n e t e s"),
        ("onnx", "o n n x"),
        ("$5", "five dollars"),
        ("$1", "one dollar"),
        ("$1,250.50", "one thousand two hundred fifty point five zero dollars"),
        ("costs $", "costs dollars"),
        ("50%", "fifty percent"),
        ("hello&hello", "hello and hello"),
        ("hello+hello", "hello plus hello"),
        ("hello @ sherpa", "hello at sherpa"),
        ("i=5", "i equals five"),
        ("GPU-3", "g p u three"),
        ("sherpaOnnx", "sherpa o n n x"),
        ("Hello, I use sherpa. don't", "Hello, I use sherpa. don't"),
    ],
)
def test_normalizes_symbols_and_oov_tokens(normalizer, text, expected, caplog):
    caplog.set_level(logging.DEBUG)
    assert normalizer.normalize(text) == expected
    assert "skipped" not in caplog.text
    assert not [record for record in caplog.records if record.levelno >= logging.WARNING]


def test_rewrites_are_logged_at_debug(normalizer, caplog):
    caplog.set_level(logging.DEBUG)
    normalizer.normalize("Kubernetes")
    assert any(r.levelno == logging.DEBUG and "'Kubernetes' -> 'k u b e r n e t e s'" in r.getMessage() for r in caplog.records)


def test_mixed_chinese_english_keeps_chinese_and_rewrites_oov(normalizer, caplog):
    caplog.set_level(logging.DEBUG)
    assert normalizer.normalize("我们用onnx部署，价格$5。") == "我们用o n n x部署，价格 5 dollars 。"
    assert any("'onnx' -> 'o n n x'" in r.getMessage() for r in caplog.records)
    assert not [record for record in caplog.records if record.levelno >= logging.WARNING]


def test_missing_letter_uses_letter_name_table(caplog):
    assert Normalizer((LETTERS - {"x"}) | {"ex"}).normalize("onnx") == "o n n ex"
    assert not caplog.records


def test_unspeakable_token_is_kept_and_warned(caplog):
    normalizer = Normalizer(LETTERS - {"q"})
    assert normalizer.normalize("我 qq 你") == "我 qq 你"
    warnings = [record for record in caplog.records if record.levelno == logging.WARNING]
    assert len(warnings) == 1 and "'qq'" in warnings[0].getMessage()


def test_chinese_only_text_is_unchanged(normalizer, caplog):
    caplog.set_level(logging.DEBUG)
    text = "现在是3点30分，天气很好。"
    assert normalizer.normalize(text) == text
    assert not caplog.records


def test_thousands_separators_are_removed_everywhere(normalizer):
    assert normalizer.normalize("跑了 1,250 次，共 12,000,000 元") == "跑了 1250 次，共 12000000 元"
    assert normalizer.normalize("1, 2 和 3") == "1, 2 和 3"


@pytest.mark.parametrize(
    ("number", "expected"),
    [
        ("0", "zero"), ("13", "thirteen"), ("98", "ninety eight"), ("100", "one hundred"),
        ("1250.50", "one thousand two hundred fifty point five zero"),
        ("2024", "two thousand twenty four"),
        ("999999999", "nine hundred ninety nine million nine hundred ninety nine thousand nine hundred ninety nine"),
        ("1000000", "one million"), ("0142", "zero one four two"), ("1234567890", "one two three four five six seven eight nine zero"),
        ("1" * 16, " ".join(["one"] * 16)),
        ("1" * 5000, " ".join(["one"] * 5000)),
        ("1" * 5000 + ".5", " ".join(["one"] * 5000) + " point five"),
    ],
)
def test_number_words(number, expected):
    assert number_words(number) == expected


def test_very_long_digit_run_is_read_without_error():
    assert Normalizer(LETTERS | {"call"}).normalize("Call " + "1" * 5000) == "Call " + " ".join(["one"] * 5000)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("The deadline is 11/28.", "The deadline is November twenty eighth."),
        ("11/28/2024", "November twenty eighth two thousand twenty four"),
        ("1/1", "January first"),
        ("12/31/24", "December thirty first twenty four"),
        ("3/20", "March twentieth"),
        ("10/13", "October thirteenth"),
    ],
)
def test_slash_dates_in_english_context(text, expected):
    assert Normalizer(LETTERS | {"the", "deadline", "is"}).normalize(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("24/7", "twenty four slash seven"),
        ("13/5", "thirteen slash five"),
        ("2024/11/28", "two thousand twenty four slash eleven slash twenty eight"),
        ("11/28/123", "eleven slash twenty eight slash one hundred twenty three"),
    ],
)
def test_slash_between_non_date_numbers_is_spoken_as_a_word(normalizer, text, expected):
    result = normalizer.normalize(text)
    assert result == expected
    assert not [token for token in result.split() if "/" in token]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("截止 11/28", "截止 11月28日"),
        ("截止 11/28/2024", "截止 2024年11月28日"),
        ("比例 24/7", "比例 24/7"),
    ],
)
def test_slash_date_in_chinese_context(normalizer, text, expected):
    assert normalizer.normalize(text) == expected


def test_slash_next_to_latin_word_in_chinese_text():
    assert Normalizer(LETTERS | {"deadline"}).normalize("会议 deadline 11/28") == "会议 deadline November twenty eighth"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("a\x00b\x07c", "a b c"),
        ("hello\u200bhello", "hello hello"),
        ("hello \u200b hello", "hello hello"),
        ("hello\u2060hello", "hello hello"),
        ("\ufeffhello", "hello"),
        ("hel\u00adlo", "hello"),
        ("hel\u200dlo\u200c", "hello"),
        ("\u202ehello\u202c", "hello"),
        ("你\u200b好", "你 好"),
        ("hello\x85hello\x1fhello", "hello hello hello"),
        ("hello\nhello\thello\r\n", "hello\nhello\thello\r\n"),
        ("hello  hello", "hello  hello"),
    ],
)
def test_control_and_format_characters_are_stripped(normalizer, text, expected, caplog):
    caplog.set_level(logging.DEBUG)
    assert normalizer.normalize(text) == expected
    assert any(r.levelno == logging.DEBUG for r in caplog.records) == (text != expected)


def test_english_context_numbers_become_words():
    normalizer = Normalizer(LETTERS | WORDS | {"in", "the", "score", "was", "call", "now", "of", "units"})
    assert normalizer.normalize("In 2024 the score was 98%.") == "In two thousand twenty four the score was ninety eight percent ."
    assert normalizer.normalize("Call 555-0142 now.") == "Call five hundred fifty five zero one four two now."
    assert normalizer.normalize("3.5% of 12,000 units") == "three point five percent of twelve thousand units"


def test_number_next_to_latin_word_in_chinese_text_becomes_english():
    assert Normalizer(LETTERS | {"version"}).normalize("更新到 version 2.0，跑了 500 次") == "更新到 version two point zero，跑了 500 次"


def test_chinese_context_digits_are_left_to_kokoro(normalizer):
    text = "我们在 2024 年 98% 的测试中跑了 1250 次，电话 010-8888-1234。"
    assert normalizer.normalize(text) == "我们在 2024 年 98 percent 的测试中跑了 1250 次，电话 010 8888 1234。"


def test_load_lexicon_reads_first_column_case_insensitively(tmp_path):
    path = tmp_path / "lexicon-us-en.txt"
    path.write_text("Kokoro k ˈ O k ə ɹ O\nn ˈ ɛ n\n\nhello\th ə l ˈ O\n", encoding="utf-8")
    assert load_lexicon(path) == {"kokoro", "n", "hello"}
