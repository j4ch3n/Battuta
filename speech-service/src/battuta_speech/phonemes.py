"""Turn normalised text into Kokoro phoneme ids, in place of sherpa-onnx's Kokoro frontend.

The text has already been normalised by wetext, so numbers and symbols are words. An all-caps
word of two to five letters is spelled letter by letter ("GPU", and "GPUs"/"GPU's" with a plural
ending), except SPOKEN_ACRONYMS. Other English words are looked up in lexicon-us-en.txt, then in
-s/-es, -ed and -ing forms derived from their base words (see inflections()), and any other word
is guessed from its spelling by g2p_en's neural model (see Guesser). Chinese runs are matched longest-first against
lexicon-zh.txt. Punctuation maps to Kokoro's punctuation tokens. Text longer than Kokoro's
510-token window is cut into chunks, preferring the last punctuation mark before the limit.
"""

import logging
import re
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path

import numpy as np

MAX_TOKENS = 510
VOWELS = "aeiou"
# Kokoro (misaki) phonemes that choose the -s and -ed endings.
SIBILANTS = {"s", "z", "ʃ", "ʒ", "ʧ", "ʤ"}
VOICELESS = {"p", "t", "k", "f", "θ", "s", "ʃ", "ʧ"}
ACRONYM = re.compile(r"([A-Z]{2,5})('?s)?")
# Acronyms said as words; JSON is missing from the lexicon, so its phonemes are given here.
SPOKEN_ACRONYMS = {"NASA": None, "SQL": None, "REST": None, "CRUD": None, "JSON": "ʤ ˈ A s ə n"}
PIECE = re.compile(r"[\u4e00-\u9fff]+|[A-Za-z0-9]+(?:'[A-Za-z]+)*|\S")
PUNCTUATION = {"，": ",", "。": ".", "！": "!", "？": "?", "；": ";", "：": ":", "、": ",", "-": ","}
# Chunk boundaries, after mapping.
BREAKS = set(",.!?;:—…")
# g2p_en 2.1.0's vocabularies, in checkpoint order.
GRAPHEMES = ["<pad>", "<unk>", "</s>", *"abcdefghijklmnopqrstuvwxyz"]
ARPABET = ["<pad>", "<unk>", "<s>", "</s>"] + (
    "AA0 AA1 AA2 AE0 AE1 AE2 AH0 AH1 AH2 AO0 AO1 AO2 AW0 AW1 AW2 AY0 AY1 AY2 B CH D DH EH0 EH1 EH2 "
    "ER0 ER1 ER2 EY0 EY1 EY2 F G HH IH0 IH1 IH2 IY0 IY1 IY2 JH K L M N NG OW0 OW1 OW2 OY0 OY1 OY2 "
    "P R S SH T TH UH0 UH1 UH2 UW UW0 UW1 UW2 V W Y Z ZH").split()
# ARPAbet to Kokoro (misaki, US) phonemes; AH and ER depend on stress.
KOKORO = {"AA": "ɑ", "AE": "æ", "AO": "ɔ", "AW": "W", "AY": "I", "EH": "ɛ", "EY": "A", "IH": "ɪ", "IY": "i",
          "OW": "O", "OY": "Y", "UH": "ʊ", "UW": "u", "B": "b", "CH": "ʧ", "D": "d", "DH": "ð", "F": "f",
          "G": "ɡ", "HH": "h", "JH": "ʤ", "K": "k", "L": "l", "M": "m", "N": "n", "NG": "ŋ", "P": "p",
          "R": "ɹ", "S": "s", "SH": "ʃ", "T": "t", "TH": "θ", "V": "v", "W": "w", "Y": "j", "Z": "z", "ZH": "ʒ"}

logger = logging.getLogger(__name__)


def load_lexicon(path: Path) -> dict[str, str]:
    """Map each lower-cased word of a Kokoro lexicon ("word phonemes" lines) to its phonemes; first entry wins."""
    lexicon = {}
    with open(path, encoding="utf-8") as lines:
        for word, *phonemes in (line.split(None, 1) for line in lines if line.strip()):
            lexicon.setdefault(word.lower(), " ".join(phonemes).strip())
    return lexicon


def _cvc(word: str) -> bool:
    """Short consonant-vowel-consonant ending whose final consonant doubles ("stop" -> "stopped")."""
    return (len(word) >= 3 and word[-1] not in VOWELS + "wxy" and word[-2] in VOWELS and word[-3] not in VOWELS)


def _plural(last: str) -> str:
    return "ᵻ z" if last in SIBILANTS else "s" if last in VOICELESS else "z"


def _inflected(word: str, last: str) -> list[tuple[str, str]]:
    plural = _plural(last)
    past = "ᵻ d" if last in ("t", "d") else "t" if last in VOICELESS else "d"
    consonant_y = word.endswith("y") and word[-2] not in VOWELS
    forms = [(word[:-1] + "ies" if consonant_y else word + "es" if word.endswith(("s", "x", "z", "ch", "sh", "o"))
              else word + "s", plural),
             (word[:-1] + "ied" if consonant_y else word + "d" if word.endswith("e") else word + "ed", past),
             (word[:-1] + "ing" if word.endswith("e") and not word.endswith(("ee", "ye", "oe")) else word + "ing", "ɪ ŋ")]
    if _cvc(word):
        forms += [(word + word[-1] + "ed", past), (word + word[-1] + "ing", "ɪ ŋ")]
    return forms


def inflections(lexicon: dict[str, str]) -> dict[str, str]:
    """Derive -s/-es, -ed and -ing forms missing from an English Kokoro lexicon from their base words.

    The ending follows the base word's last phoneme ("cats" s, "dogs" z, "buses" ᵻ z; "walked" t,
    "played" d, "wanted" ᵻ d), and a base word with only secondary stress gets primary stress,
    as the lexicon's own inflected entries do ("make" m ˌ A k -> "making" m ˈ A k ɪ ŋ).
    """
    derived = {}
    for word, phonemes in lexicon.items():
        if len(word) < 2 or not (word.isascii() and word.isalpha()) or not phonemes:
            continue
        stem = phonemes if "ˈ" in phonemes else phonemes.replace("ˌ", "ˈ", 1)
        for spelling, ending in _inflected(word, phonemes.split()[-1]):
            if spelling not in lexicon:
                derived.setdefault(spelling, f"{stem} {ending}")
    return derived


def kokoro_phonemes(arpabet: list[str]) -> list[str]:
    """Map ARPAbet ("K", "AH0", "B", "ER1") to Kokoro phonemes with the stress mark before the vowel."""
    result = []
    for phone in arpabet:
        base, stress = phone.rstrip("012"), phone[len(phone.rstrip("012")):]
        stressed = stress in ("1", "2")
        if base == "AH":
            vowel = ["ʌ" if stressed else "ə"]
        elif base == "ER":
            vowel = ["ɜ" if stressed else "ə", "ɹ"]
        elif base in KOKORO:
            vowel = [KOKORO[base]]
        else:
            continue
        result += ({"1": ["ˈ"], "2": ["ˌ"]}.get(stress, [])) + vowel
    return result


def _gru(x, h, w_ih, w_hh, b_ih, b_hh):
    rzn_ih, rzn_hh = x @ w_ih.T + b_ih, h @ w_hh.T + b_hh
    third = rzn_ih.shape[-1] // 3
    r, z = np.split(1 / (1 + np.exp(-(rzn_ih[:, :2 * third] + rzn_hh[:, :2 * third]))), 2, -1)
    n = np.tanh(rzn_ih[:, 2 * third:] + r * rzn_hh[:, 2 * third:])
    return (1 - z) * n + z * h


class Guesser:
    """Guess a word's Kokoro phonemes with g2p_en 2.1.0's character model (Apache-2.0, Kyubyong Park).

    This reruns g2p_en's numpy greedy decoder on its checkpoint20.npz weights without importing
    g2p_en, whose import downloads nltk data.
    """

    def __init__(self, weights: Path):
        with np.load(weights) as variables:
            self.w = {name: variables[name] for name in variables.files}

    def __call__(self, word: str) -> list[str]:
        w = self.w
        h = np.zeros((1, w["enc_w_hh"].shape[1]), np.float32)
        for char in [*word.lower(), "</s>"]:
            index = GRAPHEMES.index(char) if char in GRAPHEMES else 1
            h = _gru(w["enc_emb"][[index]], h, w["enc_w_ih"], w["enc_w_hh"], w["enc_b_ih"], w["enc_b_hh"])
        previous, arpabet = 2, []
        for _ in range(20):
            h = _gru(w["dec_emb"][[previous]], h, w["dec_w_ih"], w["dec_w_hh"], w["dec_b_ih"], w["dec_b_hh"])
            previous = int((h @ w["fc_w"].T + w["fc_b"]).argmax())
            if previous == 3:
                break
            arpabet.append(ARPABET[previous])
        return kokoro_phonemes(arpabet)


class Phonemizer:
    def __init__(self, model: Path, guess: Callable[[str], list[str]]):
        self.tokens = {}
        for line in (model / "tokens.txt").read_text(encoding="utf-8").splitlines():
            symbol, _, index = line.rpartition(" ")
            self.tokens[symbol or " "] = int(index)
        english = load_lexicon(model / "lexicon-us-en.txt")
        self.english = english | inflections(english)
        self.chinese = {}
        with open(model / "lexicon-zh.txt", encoding="utf-8") as lines:
            for word, *phonemes in (line.split() for line in lines if line.strip()):
                self.chinese.setdefault(word, phonemes)
        self.longest = max(map(len, self.chinese), default=1)
        self.guess = lru_cache(maxsize=4096)(guess)

    def __call__(self, text: str) -> list[list[int]]:
        """Phoneme ids of normalised text, in chunks of at most MAX_TOKENS ids."""
        units, previous = [], None
        for piece in PIECE.findall(text):
            if "\u4e00" <= piece[0] <= "\u9fff":
                units += [[" "]] * (previous == "en") + self._chinese(piece)
                previous = "zh"
            elif piece.isascii() and piece[0].isalnum():
                units += [[" "]] * (previous is not None) + [self._english(piece)]
                previous = "en"
            elif symbol := PUNCTUATION.get(piece, piece if piece in self.tokens else None):
                units.append([symbol])
                previous = "punct"
            elif piece.isalnum():
                logger.warning("TTS has no pronunciation for %r; it is skipped", piece)
        return self._chunks([[self.tokens[s] for s in unit if s in self.tokens] for unit in units])

    def _english(self, word: str) -> list[str]:
        acronym = ACRONYM.fullmatch(word)
        if acronym and acronym.group(1) not in SPOKEN_ACRONYMS:
            letters = [self._english(letter) for letter in acronym.group(1).lower()]
            if acronym.group(2) and letters[-1]:
                letters[-1] = letters[-1] + _plural(letters[-1][-1]).split()
            return [symbol for spelled in letters for symbol in [" ", *spelled]][1:]
        if phonemes := SPOKEN_ACRONYMS.get(word) or self.english.get(word.lower()):
            return phonemes.split()
        guessed = self.guess(word.lower())
        if not guessed:
            logger.warning("TTS could not guess a pronunciation for %r; it is skipped", word)
        return guessed

    def _chinese(self, run: str) -> list[list[str]]:
        units, start = [], 0
        while start < len(run):
            for end in range(min(len(run), start + self.longest), start, -1):
                if run[start:end] in self.chinese:
                    units.append(self.chinese[run[start:end]])
                    break
            else:
                logger.warning("TTS has no pronunciation for %r; it is skipped", run[start])
                end = start + 1
            start = end
        return units

    def _chunks(self, units: list[list[int]]) -> list[list[int]]:
        space, breaks = self.tokens[" "], {self.tokens[s] for s in BREAKS if s in self.tokens}
        chunks, current, cut = [], [], 0
        for ids in units:
            ids = ids[:MAX_TOKENS]
            while len(current) + len(ids) > MAX_TOKENS:
                split = cut or len(current)
                chunks.append(current[:split])
                current, cut = current[split:], 0
            current += ids
            if ids and ids[-1] in breaks:
                cut = len(current)
        chunks.append(current)
        trimmed = []
        for chunk in chunks:
            while chunk and chunk[0] == space:
                chunk = chunk[1:]
            while chunk and chunk[-1] == space:
                chunk = chunk[:-1]
            if chunk:
                trimmed.append(chunk)
        return trimmed
