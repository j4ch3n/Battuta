"""Deterministic text normalisation before Kokoro synthesis.

sherpa-onnx's Kokoro frontend silently skips English words missing from
lexicon-us-en.txt. This module rewrites the text so nothing is dropped:

1. Symbols become words: "$" -> "dollars" ("dollar" when the amount right after
   it is exactly "1"; the amount moves in front: "$1,250.50" -> "1,250.50 dollars"),
   "%" -> "percent", "&" -> "and", "+" -> "plus", "@" -> "at", and "=" -> "equals"
   between two tokens.
2. Latin-letter tokens missing from the lexicon are split on hyphens, camelCase
   and digit boundaries; parts in the lexicon are kept, digit runs are kept, and
   any other part is spelled letter by letter ("onnx" -> "o n n x"). Letters
   missing from the lexicon use LETTER_NAMES. Other text, including Chinese, is
   left unchanged.
3. Numbers: thousands separators are removed everywhere ("1,250" -> "1250").
   A number in English context (the text has no Chinese characters, or the
   word right before it is Latin, as in "version 2.0") is spoken as English
   words: "1250.50" -> "one thousand two hundred fifty point five zero"; a
   run with a leading zero
   or above 999,999,999 is read digit by digit ("0142" -> "zero one four two").
   Otherwise Kokoro's Chinese number rules read the digits.

Rewrites are logged at DEBUG; a part that still cannot be spoken is kept as-is
and logged as a WARNING, never dropped silently.
"""

import logging
import re
from pathlib import Path

logger = logging.getLogger(__name__)

# Fallback spoken names for letters missing from the lexicon.
LETTER_NAMES = {
    "a": "ay", "b": "bee", "c": "see", "d": "dee", "e": "ee", "f": "eff", "g": "gee",
    "h": "aitch", "i": "eye", "j": "jay", "k": "kay", "l": "el", "m": "em", "n": "en",
    "o": "oh", "p": "pee", "q": "cue", "r": "are", "s": "ess", "t": "tee", "u": "you",
    "v": "vee", "w": "double you", "x": "ex", "y": "why", "z": "zee",
}
SYMBOLS = {"%": "percent", "&": "and", "+": "plus", "@": "at"}

DOLLAR = re.compile(r"\$(\d[\d,]*(?:\.\d+)?)?")
SYMBOL = re.compile(r"[%&+@]")
EQUALS = re.compile(r"(?<=\w)\s*=\s*(?=\w)")
TOKEN = re.compile(r"[A-Za-z0-9]+(?:['-][A-Za-z0-9]+)*")
THOUSANDS = re.compile(r"(?<=\d),(?=\d{3}(?!\d))")
NUMBER = re.compile(r"(?<![\d.])\d+(?:\.\d+)?(?![\d.]*\d)")
CJK = re.compile(r"[\u4e00-\u9fff]")
LATIN_BEFORE = re.compile(r"[A-Za-z][^\S\n]*$")
DIGITS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"]
TEENS = ["ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"]
TENS = ["_", "_", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
PART = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+(?:'[a-z]+)*|[A-Z]+(?:'[A-Za-z]+)*|\d+")


def load_lexicon(path: Path) -> set[str]:
    """Return the lower-cased first column of a Kokoro lexicon ("word phonemes" lines)."""
    with open(path, encoding="utf-8") as lines:
        return {line.split(None, 1)[0].lower() for line in lines if line.strip()}


def _padded(match: re.Match, word: str) -> str:
    text, start, end = match.string, match.start(), match.end()
    left = " " if start > 0 and not text[start - 1].isspace() else ""
    right = " " if end < len(text) and not text[end].isspace() else ""
    return f"{left}{word}{right}"


def _dollar(match: re.Match) -> str:
    amount = match.group(1)
    if amount is None:
        return _padded(match, "dollars")
    return _padded(match, f"{amount} {'dollar' if amount == '1' else 'dollars'}")


def _below_thousand(n: int) -> list[str]:
    words = [DIGITS[n // 100], "hundred"] if n >= 100 else []
    n %= 100
    if n >= 20:
        words += [TENS[n // 10]] + ([DIGITS[n % 10]] if n % 10 else [])
    elif n >= 10:
        words.append(TEENS[n - 10])
    elif n:
        words.append(DIGITS[n])
    return words


def number_words(number: str) -> str:
    """Speak "1250.50" as English words; leading-zero or oversized runs digit by digit."""
    whole, _, fraction = number.partition(".")
    if (len(whole) > 1 and whole.startswith("0")) or int(whole) > 999_999_999:
        words = [DIGITS[int(d)] for d in whole]
    else:
        n, words = int(whole), []
        for scale, name in ((1_000_000, "million"), (1000, "thousand")):
            if n >= scale:
                words += _below_thousand(n // scale) + [name]
                n %= scale
        words += _below_thousand(n) or ([] if words else ["zero"])
    if fraction:
        words += ["point"] + [DIGITS[int(d)] for d in fraction]
    return " ".join(words)


def _english_numbers(text: str) -> str:
    english = not CJK.search(text)

    def speak(match: re.Match) -> str:
        if english or LATIN_BEFORE.search(text[:match.start()]):
            return number_words(match.group())
        return match.group()

    return NUMBER.sub(speak, text)


class Normalizer:
    def __init__(self, lexicon: set[str]):
        self.lexicon = {word.lower() for word in lexicon}

    def normalize(self, text: str) -> str:
        result = DOLLAR.sub(_dollar, THOUSANDS.sub("", text))
        result = SYMBOL.sub(lambda match: _padded(match, SYMBOLS[match.group()]), result)
        result = EQUALS.sub(" equals ", result)
        result = _english_numbers(TOKEN.sub(self._token, result))
        if result != text:
            logger.debug("TTS text normalised: %r -> %r", text, result)
        return result

    def _token(self, match: re.Match) -> str:
        token = match.group()
        if token.lower() in self.lexicon or token.isdigit():
            return token
        rewritten = " ".join(self._part(part, token) for piece in token.split("-") for part in PART.findall(piece))
        if rewritten != token:
            logger.debug("TTS OOV token rewritten: %r -> %r", token, rewritten)
        return rewritten

    def _part(self, part: str, token: str) -> str:
        if part.isdigit() or part.lower() in self.lexicon:
            return part
        letters = []
        for letter in part.lower().replace("'", ""):
            if letter in self.lexicon:
                letters.append(letter)
            elif all(word in self.lexicon for word in LETTER_NAMES.get(letter, "").split() or [None]):
                letters.append(LETTER_NAMES[letter])
            else:
                logger.warning("TTS cannot speak %r in token %r; Kokoro may skip it", part, token)
                return part
        return " ".join(letters)
