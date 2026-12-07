import logging

import numpy as np
import pytest

from battuta_studio.speech import phonemes
from battuta_studio.speech.phonemes import ARPABET, Guesser, Phonemizer, inflections, kokoro_phonemes, load_lexicon

ENGLISH = {"hello": "h ə l ˈ O", "cat": "k ˈ æ t", "g": "ʤ ˈ i", "p": "p ˈ i", "u": "j ˈ u", "s": "ˈ ɛ s", "nasa": "n ˈ æ s ə"}
CHINESE = {"你": "ㄋ ㄧ 3", "你好": "ㄋ ㄧ 2 ㄏ ㄠ 3", "好": "ㄏ ㄠ 3"}


def write_model(root, english=ENGLISH, chinese=CHINESE):
    symbols = {s for entries in (english, chinese) for value in entries.values() for s in value.split()}
    symbols |= set(",.!?;:") | {"ɡ", "ɛ", "s", "z", "ᵻ", "ʤ", "A", "ə", "n"}
    lines = [f"{symbol} {index}" for index, symbol in enumerate(sorted(symbols), start=1)] + [f"  {len(symbols) + 1}"]
    (root / "tokens.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (root / "lexicon-us-en.txt").write_text("".join(f"{w} {p}\n" for w, p in english.items()), encoding="utf-8")
    (root / "lexicon-zh.txt").write_text("".join(f"{w} {p}\n" for w, p in chinese.items()), encoding="utf-8")
    return root


@pytest.fixture
def guesses():
    return []


@pytest.fixture
def phonemizer(tmp_path, guesses):
    def guess(word):
        guesses.append(word)
        return [] if word == "zzz" else ["ɡ", "ˈ", "ɛ", "s"]

    return Phonemizer(write_model(tmp_path), guess)


def spoken(phonemizer, chunks):
    symbols = {index: symbol for symbol, index in phonemizer.tokens.items()}
    return ["".join(symbols[i] for i in chunk) for chunk in chunks]


def test_english_uses_lexicon_then_inflections_then_a_cached_guess(phonemizer, guesses):
    assert spoken(phonemizer, phonemizer("Hello cats kubernetes KUBERNETES")) == ["həlˈO kˈæts ɡˈɛs ɡˈɛs"]
    assert guesses == ["kubernetes"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("GPU", "ʤˈi pˈi jˈu"),
        ("GPUs", "ʤˈi pˈi jˈuz"),
        ("GPU's", "ʤˈi pˈi jˈuz"),
        ("PS's", "pˈi ˈɛsᵻz"),
        ("NASA", "nˈæsə"),
        ("JSON", "ʤˈAsən"),
        ("G", "ʤˈi"),
        ("GPUSPG", "ɡˈɛs"),
        ("Gpu", "ɡˈɛs"),
    ],
    ids=["spelled", "plural", "possessive-plural", "sibilant-plural", "spoken-from-lexicon", "spoken-given", "single-letter",
         "too-long", "not-all-caps"],
)
def test_short_all_caps_words_are_spelled(phonemizer, text, expected):
    assert spoken(phonemizer, phonemizer(text)) == [expected]


def test_chinese_runs_match_the_longest_lexicon_entry(phonemizer):
    assert spoken(phonemizer, phonemizer("你好你")) == ["ㄋㄧ2ㄏㄠ3ㄋㄧ3"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("你好，hello。", "ㄋㄧ2ㄏㄠ3, həlˈO."),
        ("hello你好", "həlˈO ㄋㄧ2ㄏㄠ3"),
        ("你好 你好", "ㄋㄧ2ㄏㄠ3ㄋㄧ2ㄏㄠ3"),
        ("hello, hello!", "həlˈO, həlˈO!"),
        ("hello # hello", "həlˈO həlˈO"),
        ("  hello  ", "həlˈO"),
    ],
    ids=["zh-en-punctuation", "en-zh", "zh-zh", "en-punctuation", "unknown-symbol", "edge-spaces"],
)
def test_words_spaces_and_punctuation(phonemizer, text, expected):
    assert spoken(phonemizer, phonemizer(text)) == [expected]


@pytest.mark.parametrize(("text", "skipped"), [("你喵", "喵"), ("hello zzz", "zzz"), ("hello ü", "ü")])
def test_unspeakable_parts_are_skipped_with_a_warning(phonemizer, text, skipped, caplog):
    assert spoken(phonemizer, phonemizer(text))[0] in ("ㄋㄧ3", "həlˈO")
    assert repr(skipped) in caplog.text and caplog.records[0].levelno == logging.WARNING


def test_nothing_speakable_gives_no_chunks(phonemizer):
    assert phonemizer("# !") == [[phonemizer.tokens["!"]]] and phonemizer("#  ") == []


@pytest.mark.parametrize(
    ("word", "unit"), [("hello, ", "həlˈO,"), ("hello ", "həlˈO"), ("你好", "ㄋㄧ2ㄏㄠ3")], ids=["breaks", "no-breaks", "chinese"],
)
def test_long_text_is_chunked_within_the_token_limit(phonemizer, word, unit):
    chunks = phonemizer(word * 300)
    assert len(chunks) > 1 and all(0 < len(chunk) <= phonemes.MAX_TOKENS for chunk in chunks)
    parts = spoken(phonemizer, chunks)
    assert "".join(parts).replace(" ", "") == unit * 300
    if unit.endswith(","):
        assert all(part.endswith(",") for part in parts[:-1])


@pytest.mark.parametrize(
    ("arpabet", "expected"),
    [
        (["K", "AH0", "B", "ER1", "N", "AH0", "T", "S"], "kəbˈɜɹnəts"),
        (["AH1", "P"], "ˈʌp"),
        (["ER0"], "əɹ"),
        (["P", "AA2", "R"], "pˌɑɹ"),
        (["<unk>", "<s>", "HH", "IY1"], "hˈi"),
    ],
    ids=["stressed-er", "stressed-ah", "unstressed-er", "secondary", "specials-dropped"],
)
def test_arpabet_maps_to_kokoro_phonemes(arpabet, expected):
    assert "".join(kokoro_phonemes(arpabet)) == expected


def write_weights(path, favourite):
    hidden, embedding = 4, 3
    weights = {
        "enc_emb": np.zeros((29, embedding)), "dec_emb": np.zeros((len(ARPABET), embedding)),
        "fc_w": np.zeros((len(ARPABET), hidden)), "fc_b": np.eye(len(ARPABET))[ARPABET.index(favourite)],
    }
    for side in ("enc", "dec"):
        weights |= {f"{side}_w_ih": np.zeros((3 * hidden, embedding)), f"{side}_w_hh": np.zeros((3 * hidden, hidden)),
                    f"{side}_b_ih": np.zeros(3 * hidden), f"{side}_b_hh": np.zeros(3 * hidden)}
    np.savez(path, **{name: value.astype(np.float32) for name, value in weights.items()})
    return path


@pytest.mark.parametrize(("favourite", "expected"), [("</s>", []), ("K", ["k"] * 20)], ids=["ends", "capped"])
def test_guesser_decodes_until_end_or_twenty_phonemes(tmp_path, favourite, expected):
    assert Guesser(write_weights(tmp_path / "weights.npz", favourite))("kubé-rnetes") == expected


def test_load_lexicon_reads_first_column_case_insensitively(tmp_path):
    path = tmp_path / "lexicon-us-en.txt"
    path.write_text("Kokoro k ˈ O k ə ɹ O\nn ˈ ɛ n\n\nhello\th ə l ˈ O\n", encoding="utf-8")
    assert load_lexicon(path) == {"kokoro": "k ˈ O k ə ɹ O", "n": "ˈ ɛ n", "hello": "h ə l ˈ O"}


def test_load_lexicon_keeps_the_first_entry_of_a_repeated_word(tmp_path):
    path = tmp_path / "lexicon-us-en.txt"
    path.write_text("read ɹ ˈ i d\nRead ɹ ˈ ɛ d\n", encoding="utf-8")
    assert load_lexicon(path) == {"read": "ɹ ˈ i d"}


@pytest.mark.parametrize(
    ("base", "phonemes", "word", "expected"),
    [
        ("cat", "k ˈ æ t", "cats", "k ˈ æ t s"),
        ("dog", "d ˈ ɔ ɡ", "dogs", "d ˈ ɔ ɡ z"),
        ("bus", "b ˈ ʌ s", "buses", "b ˈ ʌ s ᵻ z"),
        ("judge", "ʤ ˈ ʌ ʤ", "judges", "ʤ ˈ ʌ ʤ ᵻ z"),
        ("try", "t ɹ ˈ I", "tries", "t ɹ ˈ I z"),
        ("walk", "w ˈ ɔ k", "walked", "w ˈ ɔ k t"),
        ("play", "p l ˈ A", "played", "p l ˈ A d"),
        ("want", "w ˈ ɑ n t", "wanted", "w ˈ ɑ n t ᵻ d"),
        ("save", "s ˈ A v", "saved", "s ˈ A v d"),
        ("try", "t ɹ ˈ I", "tried", "t ɹ ˈ I d"),
        ("stop", "s t ˈ ɑ p", "stopped", "s t ˈ ɑ p t"),
        ("stop", "s t ˈ ɑ p", "stopping", "s t ˈ ɑ p ɪ ŋ"),
        ("make", "m ˌ A k", "making", "m ˈ A k ɪ ŋ"),
        ("make", "m ˌ A k", "makes", "m ˈ A k s"),
        ("see", "s ˈ i", "seeing", "s ˈ i ɪ ŋ"),
    ],
    ids=lambda value: value if " " not in value else None,
)
def test_inflections_derive_endings_from_the_base_word(base, phonemes, word, expected):
    assert inflections({base: phonemes})[word] == expected


def test_inflections_keep_lexicon_entries_and_skip_non_words():
    derived = inflections({"go": "ɡ ˌ O", "goes": "ɡ ˈ O z", "a": "A", "don't": "d ˈ O n t", "3d": "θ ɹ ˈ i d ˈ i"})
    assert "goes" not in derived and derived["going"] == "ɡ ˈ O ɪ ŋ"
    assert not any(word.startswith(("a", "don", "3d")) for word in derived)
