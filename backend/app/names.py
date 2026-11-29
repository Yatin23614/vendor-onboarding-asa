"""Comparing company and person names the way a careful reviewer would.

"Brightline Logistics Pvt. Ltd." and "BRIGHTLINE LOGISTICS PRIVATE LIMITED" are the same company.
"Sahyadri Components" and "Sahyadri Castings" are not, even though they look alike, so close
calls are never passed silently: they come back as "almost" and a person looks.
"""

import difflib
import re

from app import person_names

SUFFIXES = [
    (r"\bprivate limited\b|\bpvt\.? ?ltd\.?|\bpvt\.? limited\b|\bprivate ltd\.?", "private limited"),
    (r"\bpublic limited company\b|\bplc\b", "plc"),
    (r"\blimited liability partnership\b|\bllp\b", "llp"),
    (r"\blimited liability company\b|\bl\.l\.c\.?|\bllc\b", "llc"),
    (r"\blimited\b|\bltd\.?", "limited"),
    (r"\bincorporated\b|\binc\.?", "inc"),
    (r"\bcorporation\b|\bcorp\.?", "corporation"),
    (r"\bgesellschaft mit beschränkter haftung\b|\bgmbh\b", "gmbh"),
    (r"\bcompany\b|\bco\.(?=\s|$)", "company"),
]
LEGAL_FORMS = {"private limited", "plc", "llp", "llc", "limited", "inc", "corporation", "gmbh", "company"}
SAME_ENOUGH = 0.92


def canonical(name: str | None) -> str:
    text = (name or "").lower().replace("&", " and ")
    text = re.sub(r"^m/s\.?\s+", "", text)
    for pattern, replacement in SUFFIXES:
        text = re.sub(pattern, replacement, text)
    text = re.sub(r"[^a-z0-9äöüß ]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def split_form(name: str | None) -> tuple[str, str | None]:
    """('brightline logistics', 'private limited')."""
    text = canonical(name)
    for form in sorted(LEGAL_FORMS, key=len, reverse=True):
        if text.endswith(" " + form):
            return text[: -len(form) - 1].strip(), form
    return text, None


def compare(a: str | None, b: str | None) -> str:
    """'same', 'almost' (a person should look) or 'different'."""
    if not a or not b:
        return "different"
    if person_names.has_indic(a) or person_names.has_indic(b):
        # "मीरा अय्यर" vs "Meera Iyer": transliterate and compare word by word. A match across scripts
        # is only ever "almost", so a person confirms it; "different" only below any true pair's score.
        similar = person_names.name_similarity(a, b) >= person_names.review_floor()
        return "almost" if similar else "different"
    ca, cb = canonical(a), canonical(b)
    if ca == cb:
        return "same"
    core_a, form_a = split_form(a)
    core_b, form_b = split_form(b)
    if core_a == core_b and (form_a is None or form_b is None):
        return "same"  # "Acme" on a bank letter vs "Acme Ltd" on the form
    if core_a == core_b:
        return "almost"  # same words, different legal form: possibly a different entity
    # Fuzzy-compare without the legal form, which would otherwise inflate the score.
    if difflib.SequenceMatcher(None, core_a.replace(" ", ""), core_b.replace(" ", "")).ratio() >= SAME_ENOUGH:
        return "almost"
    return "different"


def looks_like_person(name: str | None) -> bool:
    """A bank account holder with no legal form and 2-3 short words reads as an individual."""
    if person_names.has_indic(name or ""):
        name = person_names.to_latin(name)
    core, form = split_form(name)
    words = core.split()
    return form is None and 1 < len(words) <= 3 and all(len(w) <= 12 for w in words)


def similarity(a: str | None, b: str | None) -> float:
    return difflib.SequenceMatcher(None, canonical(a), canonical(b)).ratio()
