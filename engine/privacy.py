"""Take personal data out of a question before it is stored or sent to a model vendor.

Two levels. Identifiers such as emails and account numbers are removed everywhere.
Names are removed only from what is stored, because the answer may depend on seeing that a person was named.

A word is taken for a name when it is on the list of names, when it has a capital inside a sentence and is no ordinary
word, or when an unusual word stands where a person does, such as "is ... on leave". Three lists decide this:
privacy_names.txt, privacy_words.txt (ordinary English) and privacy_terms.txt (places, products and teams).

Known limits, because rules like these cannot catch everything:
- a name in lower case that is on no list, outside the phrases in PERSON_PHRASES
- a name that is also an ordinary word, in lower case or first in a sentence: "Grace was rude" stays
- names in a script other than Latin, and in questions that are mostly not English
- a person described without a name: "the only nurse in Toledo"
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import cache
from itertools import pairwise
from pathlib import Path

COMPANY_DOMAIN = "fernhollow.example"
# Shared company addresses. Any other company address may name a person. A test checks that every address in the
# policies is covered.
SHARED_ADDRESSES = ("payroll", "security", "press", "privacy", "hr", "it", "helpdesk", "facilities", "legal", "finance", "benefits")

_AT = r"(?:\s?@\s?|\s?[\[(]at[\])]\s?|\s+at\s+)"
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
_DATE = (rf"(?:\d{{1,4}}[/.-]\d{{1,2}}[/.-]\d{{1,4}}|{_MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?(?:,?\s+\d{{4}})?"
         rf"|\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?{_MONTH}(?:,?\s+\d{{4}})?|(?:19|20)\d\d)")
_NOT_A_SECRET = (r"(?:expired|expiring|not|too|wrong|incorrect|required|about|going|locked|the|an?|still|only|being|saved|weak|"
                 r"strong|invalid|reset|longer|at|due|compromised|correct|shared|in|on|my|our|never|always|so|very|supposed|"
                 r"known|secure|safe|different|visible|written|stored|needed|asked|blocked|changing|rejected|already|ok|okay|"
                 r"what|how|when|where|why|i|we|it|to|for|and|or|really|now|no|yes|out|stolen|leaked|hacked)\b")
# Numbers that callers dial for free belong to a service, not to a person.
_FREE_NUMBER = r"(?:1[ .-])?\(?8(?:00|33|44|55|66|77|88)\)?[ .-]"
_QUANTITY = r"(?! ?(?:dollars|usd|rupees|inr|miles|pages|employees|people|words|days|hours|%))"

# Order matters: the longest and most specific patterns come first. A group named v marks the part to remove.
IDENTIFIERS = [
    ("email", re.compile(
        rf"(?<![\w.+-])(?!(?:{'|'.join(SHARED_ADDRESSES)})@{re.escape(COMPANY_DOMAIN)}\b)"
        r"[\w.+-]+\s?@\s?[\w-]+(?:\.[\w-]+)+", re.I)),
    ("email", re.compile(rf"\b[\w.+-]+{_AT}[\w-]+(?:\s?[\[(]dot[\])]\s?|\s+dot\s+)[a-z]{{2,}}\b", re.I)),
    ("iban", re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){3,7}(?: ?[A-Z0-9]{1,3})?\b")),
    ("card number", re.compile(r"(?<![\d-])\d(?:[ -]?\d){12,18}(?![\d-])")),
    ("social security number", re.compile(
        r"(?<![\d-])\d{3}[-. ]\d{2}[-. ]\d{4}(?![\d-])"
        r"|\b(?:ssn|ss ?#|social security(?: number| no\.?)?)\W{0,3}(?:is\W{1,2})?(?P<v>\d(?:[ .-]?\d){3,8})(?!\d)", re.I)),
    ("national id", re.compile(r"(?<![\d-])\d{4}[ -]\d{4}[ -]\d{4}(?![\d-])|\b[A-Z]{5}\d{4}[A-Z]\b")),
    ("date of birth", re.compile(
        rf"\b(?:born|dob|d\.o\.b\.?|date of birth|birth ?date|birthday)(?:['’]s)?\b\W{{0,3}}(?:(?:is|was|on|in)\W{{1,2}}){{0,2}}"
        rf"(?P<v>{_DATE})(?!\w)", re.I)),
    ("phone number", re.compile(
        rf"(?<![\w-])(?!{_FREE_NUMBER})(?:\+?\d{{1,3}}[ .-]?)?(?:\(\d{{3}}\) ?|\d{{3}}[ .-])\d{{3}}[ .-]?\d{{4}}(?![\w-])"
        r"|(?<!\w)\+\d{1,3}[ .-]?\d(?:[ .-]?\d){7,11}(?!\w)|(?<![\d.,-])[6-9]\d{9}(?![\d-])"
        rf"|(?<![\w.,$/-])\d{{3}}[-.]\d{{4}}(?![\w-]){_QUANTITY}"
        r"|\b(?:phone|cell|mobile|call(?: me)?|text(?: me)?|number)\W{1,3}(?:(?:is|at|on)\W{1,2})?(?P<v>\d{3} ?\d{4})(?![\w-])",
        re.I)),
    ("id number", re.compile(
        r"\b(?:employee|staff|worker|badge|member|passport|account|routing|policy|driver'?s? licen[cs]e|licen[cs]e|visa|dl|acct)"
        r"(?: ?(?:id|number|no\.?|num|#))+\W{0,3}(?:is\W{1,2})?(?P<v>[a-z]{0,3}-?\d[\w-]{2,})"
        r"|\bpassport\W{1,3}[a-z]{0,2}\d{6,}", re.I)),
    # The last digits of a number identify a person nearly as well as the whole number.
    ("id number", re.compile(
        r"\b(?:ssn|social(?: security)?|card|account|aadhaar|passport|licen[cs]e|phone|cell|number)\b[^.?!\d]{0,20}?\b(?:ending|ends?|last (?:four|4)(?: digits)?)"
        r"(?: (?:in|with|are|is))?\W{1,2}(?P<v>\d{3,6})(?!\w)", re.I)),
    ("id number", re.compile(
        r"\b(?:ein|itin|tin|tax id|taxpayer id|gstin|voter id|uan|medical record|mrn|patient id|case worker id)"
        r"(?: ?(?:id|number|no\.?|num|#))*\W{0,3}(?:is\W{1,2})?(?P<v>[a-z]{0,5}-?\d[\w-]{3,})", re.I)),
    ("network address", re.compile(r"(?<![\w.])(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?![\w.]\w|\w)")),
    # "four one five 555 0137"
    ("phone number", re.compile(
        r"\b(?:(?:zero|oh|one|two|three|four|five|six|seven|eight|nine)[ ,-]+){3,}(?:(?:zero|oh|one|two|three|four|five|six|seven|eight|nine|double|\d{1,4})[ ,-]+)*"
        r"(?:zero|oh|one|two|three|four|five|six|seven|eight|nine|\d{2,4})\b", re.I)),
    ("number", re.compile(r"(?<![\w,.$-])\d{8,}(?![\w-])")),
    ("password", re.compile(
        rf"\b(?:password|passwd|passcode|passphrase|pass|pwd|pw|pin|otp|(?:verification|security|mfa|login) code)\b"
        rf"(?:\s*(?::|=|->|\bis\b|\bwas\b))+\s*(?!{_NOT_A_SECRET}(?=[\s.,!?]|$))(?P<v>[^\s\[]+)", re.I)),
    # "my password hunter2 does not work": letters and digits together straight after the word
    ("password", re.compile(
        r"\b(?:password|passcode|pwd|pw)\b\W{1,3}(?:to\W{1,2})?(?P<v>(?=[^\s]*\d)(?=[^\s]*[a-z])[^\s\[,]{5,})", re.I)),
    ("address", re.compile(
        r"\b\d{1,5} (?:[NSEW]\.? )?(?:[A-Z][\w'’]+ ){1,3}(?:Street|St|Avenue|Ave|Road|Rd|Lane|Ln|Drive|Dr|Boulevard|Blvd|Court|Ct|"
        r"Way|Place|Pl|Terrace|Circle)\b\.?")),
]

ENGLISH_ENDING = re.compile(r"\w{3}(?:tions?|sions?|ments?|ness|able|ible|i[sz]e[sd]?|i[sz]ing|ities|ful|less|ically|ships?)$")
LATIN = re.compile(r"[A-Za-zÀ-ɏ]")
WORD = re.compile(r"[^\W\d_][\w'’-]*")
SENTENCE_START = re.compile(r"(?:^|[.!?:;\n]\s*)[\"'“‘(¿¡]*$")
TITLED_NAME = re.compile(r"\b(?:mr|mrs|ms|mx|dr|prof)\b\.? (?P<n>[a-z][\w'’-]+)", re.I)
INTRODUCED = re.compile(
    r"\b(?:my name(?:['’]s| is|:)|(?:is|was|someone|person|employee|colleague|co-?worker|manager|guy|woman|man) "
    r"(?:named|called)|name:) (?P<n>[^\W\d_][\w'’-]*(?: (?-i:[A-Z])[\w'’-]*)?)", re.I)

_N = r"(?<!\w)(?P<n>[^\W\d_][\w-]*)(?: (?P<n2>[^\W\d_][\w-]*))?"
_STATE = (r"(?:on (?:\w+ )?(?:leave|pip|vacation|holiday|pto|a pip|a performance)|off|out|sick|ill|fired|terminated|laid off|"
          r"suspended|pregnant|absent|rude|resigning|quitting|retiring|harass\w+|bullying|my (?:manager|boss|co-?worker|lead|"
          r"supervisor|colleague|teammate|friend|wife|husband|partner)|a (?:man|woman|bully))\b")
_ACT = (r"(?:earns?|makes?|gets? paid|got (?:fired|paid|promoted|a raise|a bonus)|took|takes|said|says|told|quit|resigned|asked|"
        r"ignored|refused|wants|needs|thinks|lied|cheated|keeps|called|went home|works? (?:in|with|for|here)|reports? to|hit|touched|yelled|sent me|hates?)\b")
# Where a person stands in a sentence. The word there is removed only if it is a name or no ordinary word.
PERSON_PHRASES = [re.compile(pattern, re.I) for pattern in (
    rf"\b(?:is|was|isn['’]?t|wasn['’]?t|are|were) {_N} (?:still |also |really |currently )?{_STATE}",
    rf"\b(?:does|did|do|will|would|can|has|could) {_N} (?:really |still |usually )?"
    r"(?:earn|make|get paid|take|taken|(?:have|had)|quit|resign|leave|work|been|report|say|get a)\b",
    rf"(?:^|[.!?,;:] ?|\b(?:and|but|because|that|if|when|why|think|heard|says|said) ){_N} "
    rf"(?:(?:in|from) \w+ )?(?:(?:is|was|has been) (?:still |also |always )?{_STATE}|{_ACT})",
    r"\b(?:manager|boss|supervisor|co-?worker|colleague|teammate|employee|friend|wife|husband|son|daughter|partner|ask|"
    rf"tell|told|hi|hello|hey|dear|thanks|thank you) {_N}",
    rf"\b(?:salary|pay|wages?|bonus|records?|address|diagnosis|performance) of {_N}",
    r"(?<![\w'’-])(?P<n>[^\W\d_][\w-]*)['’]s\b",
)]


@cache
def _list(name: str) -> frozenset[str]:
    lines = (Path(__file__).parent / f"privacy_{name}.txt").read_text(encoding="utf-8").splitlines()
    return frozenset(word.lower() for line in lines if not line.startswith("#") for word in line.split())


@cache
def _known_words() -> frozenset[str]:
    return _list("words") | _list("terms")


def ordinary_words() -> frozenset[str]:
    """Every word that exists for the lists: English, places, products and names. safety.py never corrects one of these."""
    return _known_words() | _list("names")


@cache
def _recognizer():
    import en_core_web_sm

    return en_core_web_sm.load(disable=["lemmatizer"])


def _key(word: str) -> str:
    """The word as the lists spell it: "Priya's" is priya and "O'Brien" is obrien."""
    return re.sub(r"['’]", "", re.sub(r"['’](?:s|m|re|ve|ll|d|t)?$", "", word.lower()))


def _is_ordinary(word: str) -> bool:
    """An English word, also when it is inflected or made of two such words."""
    words = _known_words()
    key = _key(word)
    stems = {key, re.sub(r"(?:s|es|ed|d|ing|er|ly)$", "", key), re.sub(r"(?:ing|ed)$", "e", key), re.sub(r"ies$", "y", key)}
    return bool(stems & words) or len(key) < 2 or bool(ENGLISH_ENDING.search(key)) or ("-" in key and all(p in words or len(p) < 3 for p in key.split("-")))


def _is_term(word: str) -> bool:
    """A place, product, team or abbreviation, which is no name even with a capital."""
    if _key(word) in _list("terms"):
        return True
    if re.search(r"\d", word) or (re.search(r"[a-z][A-Z]", word) and not re.match(r"(?:Mc|Mac|De|Di|La|Le|Van|Von|Fitz)[A-Z]", word)):
        return True  # DevBot, OneDrive
    plain = re.split(r"['’]", word)[0]
    return plain.isupper() and len(plain) <= 5 and not _is_clear_name(word)


def _is_listed(word: str) -> bool:
    names = _list("names")
    return _key(word) in names or ("-" in word and any(part in names for part in _key(word).split("-")))


def _is_clear_name(word: str) -> bool:
    """On the list of names and nothing else, unlike will, mark or grace."""
    return _is_listed(word) and _key(word) not in _list("words") and _key(word) not in _list("terms")


@dataclass(frozen=True)
class Redacted:
    text: str
    removed: tuple[tuple[str, str], ...]  # what was found and its label. Keep this in memory only

    def apply(self, text: str) -> str:
        """Remove the same values from text that may repeat the question, such as the answer."""
        for value, label in sorted(self.removed, key=lambda pair: -len(pair[0])):
            pattern = rf"(?<!\w){re.escape(value)}(?!\w)"
            if label != "name" or not _is_ordinary(value):
                text = re.sub(pattern, f"[{label}]", text, flags=re.I)
                continue
            # A name such as Will or Mark is also a word, so only a capital that the sentence does not explain counts.
            written = pattern.replace(re.escape(value), re.escape(value.capitalize()))

            def replace(match: re.Match, whole: str = text) -> str:
                starts = SENTENCE_START.search(whole[: match.start()])
                addressed = re.match(r"[,'’]", whole[match.end():])
                return match[0] if starts and not addressed else "[name]"
            text = re.sub(written, replace, text)
        return text


def remove_identifiers(text: str) -> Redacted:
    removed = []
    for label, pattern in IDENTIFIERS:
        def replace(match: re.Match, label: str = label) -> str:
            value = match.groupdict().get("v")
            if value is None:
                removed.append((match[0], label))
                return f"[{label}]"
            start = match.start("v") - match.start()
            kept = value[len(value.rstrip(".,;!?")):]
            value = value.removesuffix(kept)
            removed.append((value, label))
            return f"{match[0][:start]}[{label}]{kept}{match[0][start + len(value) + len(kept):]}"
        text = pattern.sub(replace, text)
    return Redacted(text, tuple(removed))


def _name_spans(text: str) -> set[tuple[int, int]]:
    words = list(WORD.finditer(text))
    unusual = [w for w in words if LATIN.match(w[0]) and not _is_ordinary(w[0]) and not _is_listed(w[0]) and not _is_term(w[0])]
    # In another language nearly every word is unusual, which says nothing about names.
    foreign = len(unusual) > 3 and len(unusual) > len(words) / 2
    spans = {match.span("n") for match in TITLED_NAME.finditer(text)} | {match.span("n") for match in INTRODUCED.finditer(text)}

    def could_be_name(word: str) -> bool:
        return _is_listed(word) or not (foreign or not LATIN.match(word) or _is_ordinary(word) or _is_term(word))

    for pattern in PERSON_PHRASES:
        # Matches may overlap, so continue right after each one starts.
        at = 0
        while match := pattern.search(text, at):
            at = match.start() + 1
            for group in ("n", "n2"):
                word = match.groupdict().get(group)
                if not word or (group == "n2" and match.span("n") not in spans):
                    continue
                # "ask will", "will's": after these words an ordinary name in lower case is more likely the word itself.
                loose = pattern in PERSON_PHRASES[3:] or group == "n2"
                if could_be_name(word) and (not loose or word[0].isupper() or not _is_ordinary(word)):
                    spans.add(match.span(group))

    capital = {}
    for w in words:
        word, starts = w[0], bool(SENTENCE_START.search(text[: w.start()]))
        capital[w.span()] = word[0].isupper() and not _is_term(word)
        # A whole question in capitals says nothing about names, and a word in capitals is a name only if it is no other word.
        inside = capital[w.span()] and not starts and not text.isupper()
        if _is_clear_name(word) or (inside and (not _is_ordinary(word) or (_is_listed(word) and not word.isupper()))):
            spans.add(w.span())
    if not text.isupper():
        for entity in _recognizer()(text).ents:
            if entity.label_ == "PERSON":
                spans |= {w.span() for w in words if entity.start_char <= w.start() < entity.end_char
                          and capital[w.span()] and not _is_ordinary(w[0])}
    # Two unusual words side by side, and a capital beside a name: "zanele mokoena", "Priya Stone".
    for left, right in pairwise(words):
        if text[left.end():right.start()] != " ":
            continue
        if not foreign and left in unusual and right in unusual:
            spans |= {left.span(), right.span()}
        if left.span() in spans and capital[right.span()] and right[0][1:].islower():
            spans.add(right.span())
        if right.span() in spans and capital[left.span()] and not _is_ordinary(left[0]):
            spans.add(left.span())
    return spans


def remove_personal_data(text: str) -> Redacted:
    """For storage: identifiers, and anything that looks like a person's name."""
    found = remove_identifiers(text)
    text = found.text
    # Placeholders are already clean, and an address that is still here is a shared company one.
    keep = [match.span() for match in re.finditer(r"\[[a-z ]+\]|\S+@\S+|https?://\S+|\b(?:[\w-]+\.)+\w{2,}\b", text)]
    spans = [s for s in _name_spans(text) if not any(a < s[1] and s[0] < b for a, b in keep)]

    merged: list[list[int]] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1] + 1 and not text[merged[-1][1]:start].strip():
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    names = []
    for start, end in reversed(merged):
        name = re.sub(r"['’]s?$", "", text[start:end])
        # Each part as well, because the answer may use the first name alone.
        names += [(part, "name") for part in dict.fromkeys((name, *name.split())) if len(part) > 1]
        text = f"{text[:start]}[name]{text[start + len(name):]}"
    return Redacted(text, (*found.removed, *names))
