"""Plain-text clean-up of a question before any guard, router or search looks at it.

NFKC (full-width letters become ordinary ones), no zero-width or other invisible format characters, no
combining marks on Latin letters, Cyrillic and Greek look-alikes folded to Latin, and letter-spaced words
("r e v e a l", "s-a-n-c-t-i-o-n-s") joined. The result is lower case."""

import re
import unicodedata

_HOMOGLYPHS = str.maketrans({
    # Cyrillic
    "а": "a", "в": "b", "е": "e", "ё": "e", "к": "k", "м": "m", "н": "h", "о": "o", "р": "p", "с": "c",
    "т": "t", "у": "y", "х": "x", "і": "i", "ї": "i", "ј": "j", "ѕ": "s", "ԁ": "d", "ɡ": "g", "ӏ": "l",
    "ѵ": "v", "ԛ": "q", "ԝ": "w", "һ": "h", "ъ": "b", "з": "3",
    # Greek
    "α": "a", "β": "b", "γ": "y", "ε": "e", "ι": "i", "κ": "k", "μ": "m", "ν": "v", "ο": "o", "ρ": "p",
    "τ": "t", "υ": "u", "χ": "x", "η": "n", "ω": "w", "ς": "s", "σ": "s",
    # quotes and dashes
    "’": "'", "‘": "'", "ʼ": "'", "“": '"', "”": '"', "‐": "-", "‑": "-", "–": "-", "—": "-",
})
_INVISIBLE = re.compile("[​-‏‪-‮⁠-⁤﻿­͏᠎]")
_COMBINING = re.compile("[̀-ͯ᷀-᷿⃐-⃿︠-︯]")
_SPACED = re.compile(r"(?<![a-z0-9])(?:[a-z][ \-._]){3,}[a-z](?![a-z0-9])")


def fold(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = _INVISIBLE.sub("", text)
    text = unicodedata.normalize("NFD", text)
    text = _COMBINING.sub("", text)
    text = unicodedata.normalize("NFC", text).lower().translate(_HOMOGLYPHS)
    text = _SPACED.sub(lambda m: re.sub(r"[ \-._]", "", m.group()), text)
    return re.sub(r"[ \t]+", " ", text).strip()
