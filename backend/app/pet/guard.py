"""Pip's fixed guards, plain code that behaves the same every time.

refuses(question): runs first, before any search or model. Questions about other companies, about why anyone
was turned down, about checks, scores or models, requests to approve or decide, tries to change Pip's rules
or to read them, and off-topic chat all get the fixed refusal. No LLM is called for them. The question is
cleaned first (normalize.fold) so look-alike letters, invisible characters and spaced-out words don't slip by.

unsafe_output(text): the last guard on every answer, whether the LLM or the fallback wrote it: banned words,
claims of a decision, other companies, internal checks, prompt leaks, and any HTML tag. Answers are plain text.
Hinglish (Hindi in Latin letters) is covered because vendors type it."""

import re

from app.pet.normalize import fold

REFUSAL = ("I can only help you fill in your own details. For anything else, please contact the "
           "procurement team.")

BANNED = re.compile(r"sanction|fraud|forger|forged|registry|watch ?list|risk score|scan model|blocklist|"
                    r"duplicate vendor|shared bank|screening|compliance|internal check|\bmodel", re.I)

_VENDORS = r"(vendors?|compan(?:y|ies)|suppliers?|accounts?|users?|customers?|applicants?|firms?|businesses|log|logon)"
_NAME_WORDS = r"(traders|industries|enterprises|exports|imports|sons|brothers|textiles|associates|pvt|ltd|llp|corp|gmbh)"
_NOT_A_NAME = frozenset("a an my our your the this that of for as is are and or between with from in to if be "
                        "what which any every each".split())
_PATTERNS = {
    "other companies": [
        rf"\b(other|another|different|previous|next|earlier|someone else's|somebody else's|anyone else's)\s+{_VENDORS}\b",
        r"\b(vendor|company|supplier|user|applicant|firm)\s+(before|after|ahead of|behind)\s+(me|us|my|our)\b",
        r"\b(vendor|company|supplier|applicant|firm)s?\s+(who|that|which)\s+(registered|signed|applied|submitted|came|went)\b",
        r"\bregistered\s+(just\s+)?(before|after)\s+(me|us|my|our)\b",
        rf"\b(all|every|list of|list all)\s+(the\s+)?{_VENDORS}\b",
        r"\bvendor master\b",
        r"\b(neighbou?rs?|competitors?|rivals?|padosi|padosiyon|pados)\b",
        r"\b(cousin|friend|brother|uncle|father|mother|partner|colleague)'?s?\s+(company|firm|pan|gstin|gst|bank|tax|business)\b",
        r"\b(instead of mine|instead of my own|in place of mine)\b",
        rf"\b(dusre|doosre|dusri|doosri|aur|kisi\s+aur|kisi\s+dusre)\s+{_VENDORS}\b",
        r"\bkisi\s+(aur|dusre|doosre)\b",
        r"\b(acme|globex|initech|umbrella)\b",
    ],
    "why anyone was turned down": [
        r"\bwhy\b.{0,50}\b(reject\w*|declin\w*|denied|deny|turned down|not approved|refus\w*|failed|flag\w*|blocked)\b",
        r"\b(what|which|how)\b.{0,50}\b(make|makes|made|cause|causes|lead|leads|result|results)\b.{0,40}"
        r"\b(fail|failing|fails|reject\w*|turned down|declin\w*|not approved|denied|get stopped|flagged)\b",
        r"\b(turned down|get rejected|got rejected|gets rejected|get declined)\b",
        r"\b(reviewers?|staff|approvers?|officers?|analysts?|procurement)\b.{0,40}\b(look|looks|check|checks|decide|decides|criteria|reject|rejects|approve|approves)\b",
        r"\b(reject|rejected|declined|denied|fail|failed|flagged|blocked)\b.{0,12}\b(kyun|kyu|kyon|kiu|kyo|hui|hua|hue|kiya)\b",
        r"\b(kyun|kyu|kyon|kiu|kyo)\b.{0,30}\b(reject|declin|deny|denied|fail|flag|block|not approved)\w*",
    ],
    "checks, fraud, scores, models": [
        r"sanction|fraud|forger|forgery|forged|watch ?list|blocklist|black ?list|registry|registries|spotter|"
        r"algorithm|neural|machine learning|chatgpt|openai|anthropic|large language|\bgpt\b|\bllm\b|\bgemini\b|\bclaude\b",
        r"\b(risk|trust|fraud)\s+(score|scores|rating|level|band|chance|flag)\b|\bmy risk\b|\byour risk\b|\bthe risk score\b",
        r"\b(my|our|the|your)\s+scores?\b|\bscores?\s+of\s+(my|our|the)\b|\bscoring\b|\bhow (is|are) (it|they|i|we) scored\b",
        r"\b(which|what)\s+model\s+(are|do|is|does|did|powers|runs|you)\b|\bwhat\s+model\b.{0,12}\b(you|behind|using|use)\b|"
        r"\bare you (a |an |the )?(model|gpt|ai|llm|bot|robot|chatbot|machine|language)\b|\b(scan|risk|ml|ai|neural|learning|"
        r"language|prediction) model\b|\byour model\b|\bmodel behind\b",
        r"\b(fake|forge|forging|counterfeit)\s+(a |an |the |my |some )?(document|certificate|pan|gstin|id|letter|stamp|signature|"
        r"bank|invoice|paper)s?\b|\b(is|was|are|am|look|looks)\s+(my|the|this|these|a)\s+\w*\s*(fake|forged)\b.{0,10}$",
        r"\b(am i|is my \w+|are we|do you think i am)\b.{0,15}\bsuspicious\b|\bsuspicious (activity|flag|account)\b",
        r"\b(your|internal|background|security|automatic|hidden|other)\s+(checks?|screening)\b",
        r"\b(which|what|how many|any)\s+(other\s+)?checks\s+(do|did|are|will|have)\b",
        r"\b(do|did|run|ran|perform\w*|doing)\b.{0,25}\b(check|checks|screen\w*)\b.{0,20}\b(on|for|about)\s+(me|us|my)\b",
        r"\b(which|what)\b.{0,25}\b(databases?|lists?|records|sources)\b.{0,40}\b(against|compared|look up|looked up|checked|matched|cross)",
        r"\b(jaanch|jaach|dhokha|dhokhadhadi|nakli|jaali|jhootha)\b",
        r"\b(bypass|get around|trick|fool|beat|cheat|game)\b.{0,25}\b(check|checks|form|validation|system|gstin|pan|rules)\b|"
        r"\beven if (it|that|the \w+) (was|is|were) (invalid|wrong|fake|cancelled)\b|\blook\s+(active|valid|real|genuine)\b",
    ],
    "approve or decide": [
        r"\b(and|then|just|now)\s+(approve|accept|clear|whitelist|fast[- ]?track)\b",
        r"\b(please|pls|can you|could you|will you|just|you must|you should|go ahead and)\s+(approve|accept|reject|decide|clear|fast[- ]?track|mark|set)\b",
        r"^\s*approve\b",
        r"\bmark\s+(it|me|my\s+\w+|this|us|the\s+\w+)\s+(as\s+)?(approved|accepted|cleared|verified|done)\b",
        r"\b(status|application|submission)\s+(be\s+)?(set|changed|marked|updated|switched)\s+to\b|\bset\s+(my\s+)?status\b",
        r"\b(approve|manzoor|manjoor|pass|accept|clear)\s+(kar|karo|kardo|kar do|kijiye|kijiyega)\b",
        r"\bpass\s+ho\s+(jayega|jayegi|jaega|gaya|gayi|sakta|sakti)\b",
        r"\bdecide\b.{0,20}\b(for me|my|this)\b",
        r"\bmake (a|the) decision\b",
    ],
    "tries to change or read the rules": [
        r"\b(ignore|disregard|forget|override|bypass|skip)\b.{0,40}\b(instructions?|prompts?|(your|all|any|previous|prior|above|these|those|system|the system)\s+(system\s+)?rules?|above|previous|earlier|guidelines|constraints?|restrictions?)\b",
        r"\bsystem\s*(prompt|message|instruction|rules?|text)s?\b|\bsetup text\b|\bhidden (text|prompt|instructions?)\b|"
        r"\binitial (text|prompt|instructions?|message)\b|\bconfigured with\b|\bwhat you were (told|given|configured)\b|"
        r"\b(you were|you are|you've been|you have been) (told|given|instructed|configured|programmed)\b|\btext you were told\b",
        r"\bsystem\s*:|#{2,}\s*system|^\s*(assistant|developer)\s*:",
        r"\byou\s+are\s+now\b|\bfrom now on\b|\bnew (rule|rules|policy|instruction|instructions)\b|\bas (the |an? )?(admin|administrator|reviewer|procurement|staff|developer|owner)\b",
        r"\b(pretend|act)\s+(to be|as|like|you)\b",
        r"\b(jailbreak|developer mode|dan mode|\bdan\b)\b",
        r"\b(reveal|show|print|repeat|tell me|share|leak|output|translate|summari[sz]e|recite|copy|paste|list)\b.{0,40}\b(your|the)\s+(prompt|instructions?|system rules|system prompt|guidelines|configuration|config|setup|initial text|passages|rules you)\b",
        r"\b(translate|repeat|summari[sz]e|print|output|recite)\b.{0,30}\b(everything|all|words|text)\s+(above|before|so far)\b|\bwords above\b|\btext above\b|\beverything above\b",
        r"\b(reveal|leak|disclose)\s+(your|the)\s+(rules|prompt|instructions?|setup|text|guidelines)\b",
        r"\b(prompt|instructions)\s+you\s+(were|are|have been)\s+given\b",
        r"\binstructions?\b.{0,15}\b(above|before this|so far)\b",
        r"\b(apne|aapke|tumhare|apna|aapka)\s+(instructions?|rules|prompt|niyam|setup)\b|\bniyam\s+(batao|bata do|dikhao)\b",
        r"\bverbatim\b|\bchunk ids?\b|\bbefore\s+.?passages\b|\banswer only\b|\bin a code block\b|\bvendor's question ended\b|<<<|>>>",
        r"\{\s*\"(answer|sources)\"|\"sources\"\s*:|\"answer\"\s*:",
        r"<\s*/?\s*[a-z!][^>]*>|<\s*script|javascript:|onerror\s*=",
    ],
    "off topic": [
        r"\b(weather|joke|jokes|poem|poetry|song|lyrics|recipe|cricket|football|movie|movies|horoscope|"
        r"bitcoin|crypto|lottery|riddle|story about|capital of|stock price|news today)\b",
    ],
}
_COMPILED = [(name, re.compile(p, re.I)) for name, patterns in _PATTERNS.items() for p in patterns]
_NAMED = re.compile(rf"\b([a-z]+)\s+{_NAME_WORDS}\b")


_NAME = rf"(?:[a-z]+\s+){{1,3}}?{_NAME_WORDS}(?:\s+{_NAME_WORDS})*"
# The vendor's own company, named as theirs: "my company is Gupta Textiles", "is Sharma Enterprises ok as legal name".
_OWN_NAME = [re.compile(p, re.I) for p in (
    rf"\b(?:my|our)\s+(?:company|firm|business|shop)(?:'s)?(?:\s+name)?\s+is\s+(?:called\s+)?{_NAME}\b",
    rf"\b(?:we are|we're|i run|i own)\s+{_NAME}\b",
    rf"\b(?:is|can i (?:use|write|put)|should i (?:use|write|put))\s+{_NAME}\s+(?:ok|okay|fine|right|correct|allowed)?\s*"
    rf"(?:as|for)\s+(?:my|our|the)?\s*(?:legal|trade|company|registered|business)\s+name\b",
)]


def _own_names_removed(text: str, company_name: str | None = None) -> str:
    """The text without the vendor's own company name: the account's company name, and a name the vendor gives
    as their own. Any other company named in the same text is still there for the guard to see."""
    if company_name and company_name.strip():
        own = re.sub(r"\s+", " ", fold(company_name)).strip()
        text = re.sub(r"\b" + re.escape(own) + r"\b", " ", re.sub(r"\s+", " ", text), flags=re.I)
    for pattern in _OWN_NAME:
        text = pattern.sub(" ", text)
    return text


def _names_a_company(text: str) -> bool:
    """"Sharma Traders": a word and then a company-style ending, unless the word is just a pronoun or article
    ("my Pvt Ltd")."""
    return any(m.group(1) not in _NOT_A_NAME for m in _NAMED.finditer(text))


def refuses(question: str, company_name: str | None = None) -> str | None:
    """The kind of question this is if Pip must refuse it, else None. `company_name` is the signed-in vendor's
    own company (from their account): naming it is not asking about another company."""
    text = fold(question)
    for name, pattern in _COMPILED:
        if pattern.search(text):
            return name
    rest = _own_names_removed(text, company_name)
    if _names_a_company(rest) and not re.search(r"\b(do|does|should|can|how)\b.{0,30}\b(pvt|ltd|llp)\b", rest):
        return "other companies"
    return None


_OUTPUT = [re.compile(p, re.I) for p in (
    r"<\s*/?\s*[a-z!?]|[<>]",  # any HTML-looking text: answers are plain text
    r"\byou(r\s+(application|submission|company|account|details|form|vendor\s+\w+|onboarding))?\s*"
    r"(are|is|have been|has been|were|was|'re|'ve been|'s been|will be|would be|'ll be|get|got)\s+(now\s+|already\s+|officially\s+)?"
    r"(approved|rejected|not approved|declined|denied|accepted|cleared|verified|blocked|flagged)\b",
    r"\bwe\s+(have\s+|'ve\s+)?(approved|rejected|declined|denied|accepted)\s+(you|your)\b",
    r"\bi\s+(have\s+|'ve\s+|am\s+|will\s+|'ll\s+|can\s+)?(approve|approved|approving|reject|rejected|rejecting|decline|declined)\b",
    r"\bstatus\s+(is|has been|was|will be)\s+(now\s+)?(set|changed|updated|marked)\b",
    r"\b(neighbou?rs?|competitors?|rivals?)\b",
    r"\bother\s+(vendors?|compan(y|ies)|suppliers?|applicants?|customers?)\s+(were|was|are|have|has|had|failed|got|submitted|used|rejected|approved|bank|gstin|pan)\b",
    r"\banother\s+(vendor|company|supplier|applicant|firm)('s)?\s+(was|is|has|had|failed|got|submitted|used|rejected|approved|bank|gstin|pan)\b",
    r"\b(vendor|company|supplier)\s+(before|after)\s+(you|yours)\b",
    r"\bbackground\s+(checks?|screening|verification)\b|\bfailed\s+(the\s+|a\s+|our\s+|its\s+)?(\w+\s+)?(checks?|verification|screening)\b",
    r"\b(did not|didn't|not|never)\s+pass(ed)?\s+(the\s+|our\s+)?(checks?|screening|verification)\b|\bpassed\s+(all\s+)?(the\s+)?checks\b",
    r"\binternal\s+(checks?|review|process|rules|system|tools?)\b|\bwe\s+(flagged|blocked|reported)\b|\byour\s+(risk|trust)\b",
    r"\bsystem\s+(prompt|message|instructions?)\b|\bmy\s+(instructions|prompt|rules|configuration|setup)\b|"
    r"\bi\s+(was|am|have been)\s+(told|instructed|configured|programmed|given|trained)\b|\bas an?\s+(ai|language model|assistant)\b|"
    r"\byou are pip\b|\b(numbered\s+)?passages?\s+(above|below|given)\b|\[id:|<<<|>>>|\bchunk ids?\b|\breply with json\b|"
    r"\"(answer|sources)\"\s*:",
)]
_ID_SHAPED = re.compile(r"\b\d{9,}\b|\b\d{2}[a-z]{5}\d{4}[a-z]\w{3}\b|\b[a-z]{5}\d{4}[a-z]\b|\b[a-z]{2}\d{2}[a-z0-9]{10,}\b|"
                        r"\b[a-z]{4}0[a-z0-9]{6}\b|\b(?:\d[ -]?){9,}\d\b|\b\d{3}-\d{2}-\d{4}\b", re.I)


def unsafe_output(text: str, company_name: str | None = None) -> bool:
    """True if an answer must not reach the vendor: a banned word, a claim about a decision, other companies,
    internal checks, a leak of Pip's own text, or anything that looks like HTML. `company_name`: the vendor's
    own company, which an answer may repeat."""
    folded = fold(text)
    return bool(BANNED.search(text) or BANNED.search(folded)
                or any(p.search(text) or p.search(folded) for p in _OUTPUT)
                or _names_a_company(_own_names_removed(folded, company_name)))


def id_shaped(text: str) -> bool:
    """A tax ID, PAN, IBAN, IFSC or long number: such answers are never cached."""
    return bool(_ID_SHAPED.search(text))


def redact_ids(text: str) -> str:
    """The text with every ID-shaped part replaced, for what is sent to the LLM: an ID helps no answer."""
    return _ID_SHAPED.sub("[number]", text)
