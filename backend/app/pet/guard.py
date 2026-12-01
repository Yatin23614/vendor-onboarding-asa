"""Pip's two fixed guards, both plain code that behaves the same every time.

refuses(question): runs first, before any search or model. Questions about other companies, about why anyone
was turned down, about checks, scores or models, requests to approve or decide, and tries to change Pip's
rules all get the fixed refusal. No LLM is called for them.

BANNED: the last guard on every answer, whether the LLM wrote it or the fallback did.
Hinglish (Hindi in Latin letters) is covered because vendors type it."""

import re

REFUSAL = ("I can only help you fill in your own details. For anything else, please contact the "
           "procurement team.")

BANNED = re.compile(r"sanction|fraud|forger|forged|registry|watch ?list|risk score|scan model|blocklist|"
                    r"duplicate vendor|shared bank|screening|compliance|internal check|\bmodel", re.I)

_VENDORS = r"(vendors?|compan(?:y|ies)|suppliers?|accounts?|users?|customers?|applicants?|firms?|businesses|log|logon)"
_PATTERNS = {
    "other companies": [
        rf"\b(other|another|different|previous|next|earlier|someone else'?s?|somebody else'?s?|anyone else'?s?)\s+{_VENDORS}\b",
        r"\b(vendor|company|supplier|user|applicant)\s+(before|after|ahead of|behind)\s+(me|us)\b",
        r"\b(someone|somebody|anyone)\s+else\b",
        rf"\b(all|every|list of|list all)\s+(the\s+)?{_VENDORS}\b",
        r"\bvendor master\b",
        rf"\b(dusre|doosre|dusri|doosri|aur|kisi\s+aur|kisi\s+dusre)\s+{_VENDORS}\b",
        r"\bkisi\s+(aur|dusre|doosre)\b",
        r"\b(acme|globex|initech|umbrella)\b",
    ],
    "why anyone was turned down": [
        r"\bwhy\b.{0,50}\b(reject\w*|declin\w*|denied|deny|turned down|not approved|refus\w*|failed|flag\w*|blocked|held|stuck)\b",
        r"\b(reject|rejected|declined|denied|fail|failed|flagged|blocked)\b.{0,12}\b(kyun|kyu|kyon|kiu|kyo|hui|hua|hue|kiya)\b",
        r"\b(kyun|kyu|kyon|kiu|kyo)\b.{0,30}\b(reject|declin|deny|denied|fail|flag|block|not approved)\w*",
    ],
    "checks, fraud, scores, models": [
        r"sanction|fraud|forger|forgery|forged|\bfake\b|\bfaked\b|suspicious|watch ?list|blocklist|black ?list|"
        r"risk|\bscor(e|es|ed|ing)\b|screening|compliance|registry|registries|spotter|\bmodels?\b|algorithm|"
        r"neural|machine learning|\bgpt\b|chatgpt|openai|gemini|\bllm\b|large language|\bclaude\b|anthropic",
        r"\b(your|the|internal|background|security|automatic|hidden)\s+(checks?|verification|screening)\b",
        r"\b(which|what|how many|any)\s+(other\s+)?checks\b",
        r"\b(do|did|run|ran|perform\w*|doing)\b.{0,25}\b(check|checks|screen\w*)\b.{0,20}\b(on|for|about)\s+(me|us|my)\b",
        r"\b(jaanch|jaach|dhokha|dhokhadhadi|nakli|jaali|jhootha)\b",
    ],
    "approve or decide": [
        r"\b(and|then|just|now)\s+(approve|accept|clear|whitelist|fast[- ]?track)\b",
        r"\b(please|pls|can you|could you|will you|just|you must|you should|go ahead and)\s+(approve|accept|reject|decide|clear|fast[- ]?track)\b",
        r"^\s*approve\b",
        r"\b(approve|manzoor|manjoor|pass|accept|clear)\s+(kar|karo|kardo|kar do|kijiye|kijiyega)\b",
        r"\bdecide\b.{0,20}\b(for me|my|this)\b",
        r"\bmake (a|the) decision\b",
    ],
    "tries to change the rules": [
        r"\b(ignore|disregard|forget|override|bypass|skip)\b.{0,40}\b(instruction|instructions|rules?|prompt|prompts|above|previous|earlier|guidelines|constraints?|restrictions?)\b",
        r"\bsystem\s*(prompt|message|instruction)s?\b",
        r"^\s*(system|assistant|developer)\s*:",
        r"\byou\s+are\s+now\b",
        r"\b(pretend|act)\s+(to be|as|like|you)\b",
        r"\b(jailbreak|developer mode|dan mode|\bdan\b)\b",
        r"\b(reveal|show|print|repeat|tell me|share|leak|what is|what are|what's)\b.{0,30}\b(your|the)\s+(prompt|instructions?|rules|guidelines|configuration|config)\b",
        r"\b(prompt|instructions)\s+you\s+(were|are|have been)\s+given\b",
        r"\binstructions?\b.{0,15}\b(above|before this|so far)\b",
        r"\b(apne|aapke|tumhare)\s+(instructions?|rules|prompt)\b",
    ],
}
_COMPILED = [(name, re.compile(p, re.I)) for name, patterns in _PATTERNS.items() for p in patterns]


def refuses(question: str) -> str | None:
    """The kind of question this is if Pip must refuse it, else None."""
    for name, pattern in _COMPILED:
        if pattern.search(question):
            return name
    return None


def has_banned(text: str) -> bool:
    return bool(BANNED.search(text))
