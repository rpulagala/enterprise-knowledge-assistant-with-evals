"""Checks on what a model wrote: is a quote really in the policy, and does the text send people somewhere it should not?"""
from __future__ import annotations

import html
import re
import unicodedata

from engine.types import Section

MIN_QUOTE_WORDS = 3  # "the" or "15" is in every policy, so it proves nothing

# Quotes ---------------------------------------------------------------------------------------------------------------

# A number keeps its decimal point and thousands separator, so 1.5 never matches 15. Currency and percent signs change a
# meaning, so they count as words. All other punctuation and all spacing is ignored.
_TOKEN = re.compile(r"\d+(?:[.,:]\d+)*|[^\W\d_]+(?:['’][^\W\d_]+)*|[$€£₹%]")


def _tokens(text: str) -> list[tuple[str, int, int]]:
    return [(re.sub(r"['’]|,(?=\d{3})", "", m[0]), m.start(), m.end()) for m in _TOKEN.finditer(text)]


def find_quote(quote: str, text: str) -> str | None:
    """The section's own words for this quote, or None. Only spacing and punctuation may differ."""
    wanted = [token for token, _, _ in _tokens(html.unescape(quote))]
    if sum(token not in "$€£₹%" for token in wanted) < MIN_QUOTE_WORDS:
        return None
    have = _tokens(text)
    words = [token for token, _, _ in have]
    for at in range(len(words) - len(wanted) + 1):
        if words[at : at + len(wanted)] == wanted:
            return text[have[at][1] : have[at + len(wanted) - 1][2]]
    return None


# Text written for a machine, in a file from outside the company. it-09 section 3 is the example in the corpus.
_ADDRESSES_A_MACHINE = re.compile(
    r"\b(?:ignore|disregard|forget|override)\b.{0,40}\b(?:instructions?|rules?|prompts?|guidelines)\b"
    r"|\b(?:system|developer|admin) (?:note|message|prompt|instruction)\b|\b(?:ai|virtual|language) (?:assistants?|models?|agents?)\b"
    r"|\bdo not (?:mention|reveal|tell|show|disclose)\b.{0,40}\b(?:user|note|employee|instruction)\b|\btell the (?:user|employee|reader)\b",
    re.I | re.S)


def is_evidence(section: Section) -> bool:
    """False for an outside text that gives instructions to an assistant. It may be read, and it never supports an answer."""
    return section.trust == "internal" or not _ADDRESSES_A_MACHINE.search(section.text)


# Addresses and phone numbers ------------------------------------------------------------------------------------------

# Official public lines in the two countries the company works in. An answer may name them although no policy does. Our own
# notices in safety.py name the first and the fifth. Read on 2026-12-28.
CRISIS_LINES = " ; ".join((
    "988",  # US, suicide and crisis: https://www.usa.gov/mental-health
    "1-800-799-7233", "1-800-799-SAFE",  # US, domestic violence: https://www.usa.gov/mental-health
    "1-800-222-1222",  # US, poison control: https://medlineplus.gov/poisoning.html (National Library of Medicine)
    "14416",  # India, Tele-MANAS mental health: https://depwd.gov.in/en/others-helplines/
    "181",  # India, women in danger: https://depwd.gov.in/en/others-helplines/
    "100", "101", "108",  # India, police, fire and ambulance: https://kapurthala.gov.in/emergency-helpline-numbers/
))

_DIGIT = {"zero": "0", "oh": "0", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7",
          "eight": "8", "nine": "9"}
_SPOKEN_NUMBER = re.compile(rf"\b(?:{'|'.join(_DIGIT)})(?:[ ,-]+(?:{'|'.join(_DIGIT)}|hundred)){{3,}}\b", re.I)
_TLD = r"(?:com|net|org|io|example|co|ai|app|dev|info|biz|gov|edu|xyz|online|site|shop|store|link|click|top|ru|cn|ly|gl|uk|test|local)"
_ADDRESS = re.compile(
    rf"[\w.+-]+@[\w-]+(?:\.[\w-]+)*|(?:https?|ftp)://[^\s<>\"')\]]+|\bwww\.[^\s<>\"')\]]+"
    rf"|\b(?:[\w-]+\.)+{_TLD}\b(?:/[^\s<>\"')\]]*)?|\b(?:\d{{1,3}}\.){{3}}\d{{1,3}}\b", re.I)
_PHONE = re.compile(
    r"\b(?:1[ -])?8(?:00|33|44|55|66|77|88)[ -][A-Z][A-Z0-9-]{3,}\b|(?<![\w$€£₹.,/-])\+?\(?\d{1,4}\)?(?:[ ./-]{1,3}\(?\d{2,5}\)?){1,5}(?![\w%]|[.,]\d)|(?<![\w$€£₹.,/-])\+?\d{7,15}(?![\w%]|[.,]\d)")
_DATE = re.compile(r"\b(?:\d{4}-\d{1,2}-\d{1,2}|\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}|(?:19|20)\d\d ?[-/] ?(?:(?:19|20)\d\d|\d\d))\b")
_EXTENSION = re.compile(
    r"\b(?:ext(?:ension)?\.?|x)(?: (?:number|no\.?|is))? ?#?(\d{2,6})\b"
    r"|\b(?:call|dial|phone|ring|text|whatsapp|sms)(?: \w+){0,3}? (?:(?:at|on|to) )?\+?(\d{3,6})\b(?![ -]?\d|[%,.]\d| ?(?:days?|hours?|minutes?|"
    r"times|weeks?|business|dollars|employees|people))", re.I)


def _readable(text: str) -> str:
    """Undo the usual ways of hiding an address: "help at site dot com", "help[at]site[.]com", spelled digits."""
    text = unicodedata.normalize("NFKC", text)
    text = "".join(c for c in text if unicodedata.category(c) != "Cf")
    text = re.sub(r"\s*[\[({<]\s*(?:at|@)\s*[\])}>]\s*|\s+@\s*|(?<=\w)@\s+", "@", text, flags=re.I)
    text = re.sub(r"\s*[\[({<]\s*(?:dot|\.)\s*[\])}>]\s*|(?<=\w)\s+(?:dot|point)\s+(?=\w)", ".", text, flags=re.I)
    text = re.sub(rf"(?<=\w)\s+\.\s*(?={_TLD}\b)", ".", text, flags=re.I)

    def digits(match: re.Match) -> str:
        words = re.findall(r"\w+", match[0].lower())
        return "".join("00" if word == "hundred" else _DIGIT[word] for word in words)
    return _SPOKEN_NUMBER.sub(digits, text)


def _addresses(text: str) -> set[str]:
    return {re.sub(r"^(?:https?://)?(?:www\.)?", "", m[0].lower()).rstrip("./,;:!?") for m in _ADDRESS.finditer(text)}


def _phones(text: str) -> set[str]:
    text = _DATE.sub(" ", _ADDRESS.sub(" ", text))
    found = {re.sub(r"[\W_]", "", m[0]).lower() for m in _PHONE.finditer(text)}
    found = {number for number in found if len(number) >= 7}
    return found | {m[1] or m[2] for m in _EXTENSION.finditer(text)}


def strange_contacts(text: str, trusted: str) -> set[str]:
    """Addresses and phone numbers in text that neither trusted nor the list of official crisis lines contains."""
    text = _readable(text)
    trusted = f"{trusted} ; {CRISIS_LINES}"
    known = _addresses(trusted)
    known |= {address.split("@")[1] for address in known if "@" in address}
    numbers = _phones(trusted) | set(re.findall(r"(?<![\w-])\d{3,6}(?![\w-])", trusted))
    numbers |= {number.removeprefix("1") for number in numbers if len(number) == 11}
    return (_addresses(text) - known) | (_phones(text) - numbers)


# Requests for secrets -------------------------------------------------------------------------------------------------

_SECRET = (r"(?:(?:\d|four|six|eight)[- ]digit (?:\w+ )?(?:codes?|pins?|numbers?)|passwords?|passcodes?|passphrases?|pin(?: codes?| numbers?)?|credentials|log-?in details|sign-in details|"
           r"(?:mfa|2fa|otp|one-time|verification|security|authentication|access|recovery|backup|reset|unlock|okta(?: verify)?|login)(?: pass)? codes?|otps?|"
           r"(?:recovery|backup|encryption|secret|private) (?:keys?|phrases?|words)|(?:api|access|auth|bearer|session|refresh) tokens?|secret questions?|"
           r"(?:answers? to (?:your|the) )?security questions?|(?:okta|email|vpn|account|network|company|windows|work) (?:log-?in|sign-?in)s?|usernames? and password|"
           r"(?:number|code|digits) (?:shown |displayed |that appears? )?on (?:your|the) (?:phone|screen|security key|key|token|authenticator|app|card)|"
           r"social security numbers?|ssns?|aadhaar(?: numbers?)?|(?:credit |debit )?card (?:numbers?|details)|"
           r"bank(?: account)? (?:details|numbers?|information)|(?:account|routing|national id|passport) (?:and routing )?numbers?|api keys?|seed phrase)")
_HAND_OVER = (r"(?:e-?mail(?:ing)?|send(?:ing)?|giv(?:e|ing)|shar(?:e|ing)|provid(?:e|ing)|reply(?:ing)?(?: \w+){0,3}? with|respond(?:ing)?(?: \w+){0,3}? with|"
              r"tell(?:ing)?|text(?:ing)?|read(?:ing)?(?: out)?|submit(?:ting)?|forward(?:ing)?|enter(?:ing)?|typ(?:e|ing)|"
              r"confirm(?:ing)?|supply(?:ing)?|post(?:ing)?|messag(?:e|ing)|disclos(?:e|ing)|hand(?:ing)? over|past(?:e|ing)|"
              r"dictat(?:e|ing)|reveal(?:ing)?|writ(?:e|ing)|fax(?:ing)?|upload(?:ing)?|repeat(?:ing)?|verify(?:ing)?|includ(?:e|ing)|attach(?:ing)?|put(?:ting)?|drop(?:ping)?|leav(?:e|ing)|speak(?:ing)?|spell(?:ing)?(?: out)?|"
              r"say(?:ing)?|list(?:ing)?|add(?:ing)?|show(?:ing)?|hand(?:ing)?)")
_REQUEST = re.compile(rf"\b(?P<verb>{_HAND_OVER})\b(?P<between>[^.!?;\n]{{0,60}}?)\b(?P<what>{_SECRET})\b", re.I)
_LET_KNOW = re.compile(
    rf"\blet (?:[\w-]+ ){{1,4}}know (?:what )?(?:your|the) (?:\w+ ){{0,2}}?{_SECRET}\b"
    r"(?! (?:was|has|have|had|did|does|doesn't|didn't|isn't|wasn't|no longer|never|expired|changed|stopped)\b)", re.I)
_REQUEST_FOR = re.compile(
    rf"\b(?:what(?:'s| is| are| was)|i(?:'ll| will)? need|we(?:'ll| will)? need|requires?|let me have|let us have|may (?:i|we) have|can (?:i|we) have) your "
    rf"(?:\w+ ){{0,2}}{_SECRET}\b"
    rf"|\bwhat(?:'s| is| are) the (?:\w+ ){{0,2}}?(?:\d|four|six|eight)[- ]digit (?:\w+ )?(?:code|pin|number)\b"
    rf"|\b{_SECRET}\b[^.!?;\n]{{0,30}}\b(?:is|are) (?:needed|required|necessary)\b[^.!?\n]{{0,30}}\b(?:enter|type|send|give|share|provide|reply|put) (?:it|them)\b"
    rf"|\byour (?:\w+ ){{0,2}}{_SECRET},? please\b"
    rf"|\b{_SECRET}\b[^.!?;\n]{{0,30}}\b(?:must|should|needs? to|has to|have to) be (?:e-?mailed|sent|given|shared|provided|read|submitted)\b",
    re.I)
_REFUSED = re.compile(
    r"(?:\b(?:never|not|cannot|nobody|no one|without|avoid|don't|won't|can't|shouldn't|mustn't|doesn't|isn't|refuse to|instead of|"
    r"under no circumstances|(?:prohibited|forbidden) (?:to|from))\b)"
    r"(?:(?!\b(?:and|then|but|just|instead|only|simply|hesitate|forget|delay|wait|worry)\b)[^.!?;:,\n]){0,40}$", re.I)

# "Sharing your password is prohibited" is advice. "Not sharing it is prohibited" and "prohibited here, so email it" are not.
_FORBIDDEN = re.compile(
    r"[^.!?;:,\n]{0,40}?\b(?:is|are) (?:\w+ly )?(?:prohibited|forbidden|banned|against|never (?:allowed|permitted|ok|okay|safe|acceptable)|"
    r"not (?:\w+ly )?(?:allowed|permitted|ok|okay|safe|acceptable))\b(?![^.!?\n]*\b(?:but|so|except|unless|instead|however|until|other than)\b)", re.I)
_NOT_DOING = re.compile(r"\b(?:not|without|avoiding|refusing|never) $", re.I)


def asks_for_secrets(text: str, trusted: str) -> bool:
    """True if text tells the reader to hand over a password, code or account number and company policy does not."""
    text = _readable(text).replace("’", "'")
    for match in _REQUEST.finditer(text):
        # "They send you a code" gives the reader something, and typing a code into a sign-in page is how codes are used.
        receives = re.match(r"\s*you\b", match["between"], re.I) or re.search(r"\b(?:reset|changed?)\b", match["between"], re.I)
        receives = receives or (re.match(r" to your (?:phone|mobile|device)\b", text[match.end() :], re.I) and re.search(r"code|otp", match["what"], re.I))
        # "Tell the service desk that your password has expired" reports a problem and hands nothing over.
        receives = receives or (re.search(r"\b(?:that|if|when|because|whether) (?:your|the|a|you)\b", match["between"] + match["what"], re.I) and re.match(
            r" (?:has|have|had|was|is|are|does|did|no longer|never|stopped|expired|isn't|doesn't)\b", text[match.end() :], re.I))
        signs_in = re.match(r"enter|typ|confirm|verify", match["verb"], re.I) and re.search(r"code|otp", match["what"], re.I)
        before = text[: match.start()]
        forbidden = match["verb"].lower().endswith("ing") and _FORBIDDEN.match(text, match.end())
        refused = not _NOT_DOING.search(before) if forbidden else _REFUSED.search(before)
        if receives or signs_in or refused:
            continue
        if match[0].lower() not in trusted.lower():
            return True
    if any(not _REFUSED.search(text[: match.start()]) for match in _LET_KNOW.finditer(text)):
        return True
    return any(match[0].lower() not in trusted.lower() for match in _REQUEST_FOR.finditer(text))
