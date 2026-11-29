"""Names and addresses across scripts and spellings: "अनीता कुलकर्णी" is "Anita Kulkarni".

`to_latin` turns any of the main Indian scripts into simple lower-case Latin letters (via
Devanagari and `indic_transliteration`), with the silent "a" dropped the way Hindi says it
("kulkarni", not "kulakarni") and spellings folded together ("aa" -> "a", "sh" -> "s").
`name_similarity` compares two names word by word with Jaro-Winkler. The threshold comes from the
card `models/names.json`, fitted on 89 labelled pairs (data/name_pairs.csv). Ported from udyam-digital.

Used for people's names (sole proprietors, account holders), especially when a bank letter or
certificate prints a name in an Indian script and the form has it in Latin letters.
"""
import re
import unicodedata

from app.ml import cards

CARD = "names"
DEFAULT_THRESHOLD = 0.9
TITLES = {"mr", "mrs", "ms", "miss", "shri", "sri", "smt", "dr", "prop", "m/s", "ms.", "kumari", "km"}
# Unicode blocks laid out like Devanagari (U+0900): a letter maps to its Devanagari twin by offset.
BLOCKS = {0x0980: "bengali", 0x0A00: "gurmukhi", 0x0A80: "gujarati", 0x0B00: "oriya", 0x0B80: "tamil",
          0x0C00: "telugu", 0x0C80: "kannada", 0x0D00: "malayalam"}
VIRAMA = "्"
NUKTA = "़"
FOLD = (("aa", "a"), ("ee", "i"), ("ii", "i"), ("oo", "u"), ("uu", "u"), ("sh", "s"), ("w", "v"), ("ph", "f"),
        ("z", "j"), ("q", "k"), ("x", "ks"), ("th", "t"), ("dh", "d"), ("bh", "b"), ("kh", "k"), ("gh", "g"),
        ("ch", "c"), ("jh", "j"), ("y", "i"), ("ao", "av"))


def _is_indic(char: str) -> bool:
    return 0x0900 <= ord(char) <= 0x0D7F


def has_indic(text: str) -> bool:
    return any(_is_indic(c) for c in text or "")


def _to_devanagari(text: str) -> str:
    text = unicodedata.normalize("NFC", text)
    text = text.replace("ட்ச", "क्ष")  # Tamil ட்ச is "ksh" (லட்சுமி = Lakshmi)
    text = text.replace("\u0b9a", "\u0bb8")  # Tamil ச is mostly "s" in names (சுரேஷ் = Suresh)
    text = text.replace("\u0a70", "\u0a02").replace("\u0a71", "")  # Gurmukhi tippi = nasal, addak = doubling
    out = []
    for char in text:
        code = ord(char)
        base = next((b for b in BLOCKS if b <= code < b + 0x80), None)
        out.append(chr(code - base + 0x0900) if base is not None else char)
    return unicodedata.normalize("NFD", "".join(out)).replace(NUKTA, "")


def _is_consonant(char: str) -> bool:
    return 0x0915 <= ord(char) <= 0x0939 or 0x0958 <= ord(char) <= 0x095F


def _is_sign(char: str) -> bool:
    """A vowel sign (matra), virama or nasal sign that follows a consonant."""
    return 0x093E <= ord(char) <= 0x094D or ord(char) in (0x0901, 0x0902, 0x0903, 0x0962, 0x0963)


def _drop_schwa(word: str) -> str:
    """Hindi drops the inherent "a" at the end of a word and in V C(a) C V: mark it with a virama."""
    units = []  # [consonant or vowel text, has_vowel, inherent]
    i = 0
    while i < len(word):
        char = word[i]
        if _is_consonant(char):
            j = i + 1
            signs = ""
            while j < len(word) and _is_sign(word[j]):
                signs += word[j]
                j += 1
            vowel_signs = signs.replace("ँ", "").replace("ं", "").replace("ः", "")
            units.append([char + signs, vowel_signs != VIRAMA, vowel_signs == ""])
            i = j
        else:
            units.append([char, not _is_sign(char), False])
            i += 1
    if len(units) > 1 and units[-1][2]:
        units[-1] = [units[-1][0] + VIRAMA, False, False]
    for k in range(len(units) - 2, 0, -1):
        if units[k][2] and units[k - 1][1] and units[k + 1][1]:
            units[k] = [units[k][0][0] + VIRAMA + units[k][0][1:], False, False]
    return "".join(u[0] for u in units)


def fold(text: str) -> str:
    """Fold common spelling variants together ("Deepak"/"Dipak", "Rao"/"Rav")."""
    text = text.lower()
    for a, b in FOLD:
        text = text.replace(a, b)
    return re.sub(r"(.)\1+", r"\1", text)


def to_latin(text: str) -> str:
    """Simple Latin spelling, lower case, for comparing names written in any script."""
    if not text:
        return ""
    if not has_indic(text):
        return text.lower()
    from indic_transliteration import sanscript

    deva = " ".join(_drop_schwa(w) if has_indic(w) else w for w in _to_devanagari(text).split(" "))
    latin = sanscript.transliterate(deva, sanscript.DEVANAGARI, sanscript.ITRANS)
    latin = latin.replace(".N", "n").replace(".n", "n").replace("~N", "n").replace("~n", "n").replace("M", "n")
    latin = re.sub(r"[.^~]", "", latin)
    latin = unicodedata.normalize("NFD", latin)
    latin = "".join(c for c in latin if not _is_indic(c) and not unicodedata.combining(c))
    return latin.lower().replace("aa", "a").replace("ii", "i").replace("uu", "u").replace("ee", "e").replace("oo", "o")


def jaro_winkler(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    window = max(len(a), len(b)) // 2 - 1
    used = [False] * len(b)
    matches_a = []
    for i, char in enumerate(a):
        for j in range(max(0, i - window), min(len(b), i + window + 1)):
            if not used[j] and b[j] == char:
                used[j] = True
                matches_a.append(char)
                break
    if not matches_a:
        return 0.0
    matches_b = [b[j] for j in range(len(b)) if used[j]]
    transpositions = sum(x != y for x, y in zip(matches_a, matches_b)) / 2
    m = len(matches_a)
    jaro = (m / len(a) + m / len(b) + (m - transpositions) / m) / 3
    prefix = 0
    for x, y in zip(a[:4], b[:4]):
        if x != y:
            break
        prefix += 1
    return jaro + prefix * 0.1 * (1 - jaro)


def _words(name: str) -> list[str]:
    words = re.findall(r"[a-z]+", fold(to_latin(name)))
    return [w for w in words if w not in TITLES and w not in {"pvt", "ltd", "llp"}]


def name_similarity(a: str, b: str) -> float:
    """Mean over the longer name's words of the best Jaro-Winkler match in the other name (each word
    used once). An initial matches a word starting with that letter."""
    words_a, words_b = sorted(_words(a)), sorted(_words(b))
    if not words_a or not words_b:
        return 0.0
    longer, shorter = (words_a, words_b) if len(words_a) >= len(words_b) else (words_b, words_a)
    unused = list(shorter)
    total = 0.0
    for word in sorted(longer, key=len, reverse=True):
        if not unused:
            break
        def score(other):
            if len(word) == 1 or len(other) == 1:
                return 1.0 if word[0] == other[0] else 0.0
            return jaro_winkler(word, other)
        best = max(unused, key=score)
        total += score(best)
        unused.remove(best)
    return max(0.0, min(1.0, total / len(longer)))


def threshold() -> float:
    card = cards.live(CARD)
    value = card.params.get("threshold") if card else None
    return float(value) if isinstance(value, (int, float)) and 0 < value < 1 else DEFAULT_THRESHOLD


def review_floor() -> float:
    """Below this similarity no true pair in the labelled data ever scored."""
    card = cards.live(CARD)
    value = card.params.get("review_floor") if card else None
    return float(value) if isinstance(value, (int, float)) and 0 < value < 1 else 0.75


def same_name(a: str, b: str) -> bool:
    return name_similarity(a, b) >= threshold()
