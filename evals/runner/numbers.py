"""Numbers in text, in one form, so that "$75", "75 dollars" and "seventy-five dollars" compare as equal."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

_SMALL = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
    "eighteen nineteen"
)
_ONES = {w: i for i, w in enumerate(_SMALL.split())}
_TENS = {w: 10 * i for i, w in enumerate(["twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"], 2)}
_SCALE = {"hundred": 100, "thousand": 1000, "k": 1000, "million": 1_000_000, "lakh": 100_000}
_BIG = ("hundred", "thousand", "million", "lakh")
_UNITS = {
    "%": "percent",
    "percent": "percent",
    "$": "dollar",
    "usd": "dollar",
    "₹": "rupee",
    "inr": "rupee",
    "rs": "rupee",
    "day": "day",
    "week": "week",
    "month": "month",
    "year": "year",
    "hour": "hour",
    "hr": "hour",
    "minute": "minute",
    "min": "minute",
    "dollar": "dollar",
    "buck": "dollar",
    "rupee": "rupee",
    "character": "character",
    "mile": "mile",
    "km": "km",
    "kilometer": "km",
    "gb": "gb",
    "mb": "mb",
    "lb": "pound",
    "pound": "pound",
    "kg": "kg",
    "second": "second",
}
# Words that may stand between a number and its unit, as in "10 business days".
_BETWEEN = {
    "business",
    "working",
    "calendar",
    "full",
    "paid",
    "more",
    "consecutive",
    "completed",
    "additional",
    "us",
    "extra",
    "or",
}
_CONVERT = {
    ("week", "day"): (7, 5),
    ("day", "hour"): (24,),
    ("year", "month"): (12,),
    ("hour", "minute"): (60,),
    ("year", "week"): (52,),
    ("minute", "second"): (60,),
    ("month", "day"): (30,),
}
_WORD = re.compile(
    r"(?P<phone>\+?\b\d{1,4}(?:-\d{2,5}){2,}\b)|(?P<number>(?<![\w.])\d+(?:[.:]\d+)*)(?P<suffix>k\b|m\b|gb\b|mb\b|%|h\b|(?:st|nd|rd|th|am|pm)\b)?(?![\w])"
    r"|(?P<sign>[$₹%])|(?P<word>[^\W_]+(?:'[^\W_]+)*)|(?P<stop>[.;!?\n])"
)


_PHONE = re.compile(r"(?<![\d.,-])(?:\+?1[ .-]?)?\(?\b(\d{3})\)?[ .-]{1,2}(\d{3})[ .-](\d{4})(?!\d|[.,]\d)")
# "Within", "no later than", "more than" and "under" are left out, because right rewordings turn them around: "at least 30 days
# before" is "no later than 30 days before", and "more than 5 days needs approval" is "up to 5 days without approval".
_BOUNDS = {
    "up to": "most",
    "at most": "most",
    "no more than": "most",
    "not more than": "most",
    "maximum of": "most",
    "maximum": "most",
    "at least": "least",
    "no less than": "least",
    "not less than": "least",
    "no fewer than": "least",
    "not fewer than": "least",
    "minimum of": "least",
    "minimum": "least",
}


# Times of day, all written as 15:00 before anything is compared, so that "10 a.m. to 3 p.m." is "10:00 to 15:00".
_HOURS = ["one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve"]
_MONTHS = [
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
]
_CLOCK = re.compile(r"\d\d:\d\d")
_AMPM = r"am\b(?!\s+i\b)|pm\b"  # "at level 5 am I" is no time
_RANGE = re.compile(
    rf"(?P<between>\bbetween\s+)?(?<![\w.,:$₹/-])(\d{{1,2}})(?::([0-5]\d))?\s*({_AMPM})?"
    rf"(\s*(?:[-\u2013\u2014]|\b(?:to|until|till|through|and)\b)\s*)(\d{{1,2}})(?::([0-5]\d))?\s*({_AMPM})?(?![\w:%]|[.,]\d)"
)
_TIME = re.compile(rf"(?<![\w.,:$₹/])(\d{{1,2}})(?::([0-5]\d))?\s*({_AMPM})|(?<![\w.,:$₹/])(\d{{1,2}}):([0-5]\d)(?![\w:]|[.,]\d)")


def _clock(hour: int, minute: str | None, half: str | None) -> str | None:
    if half and 1 <= hour <= 12:
        hour = hour % 12 + (12 if half == "pm" else 0)
    return f"{hour % 24:02d}:{minute or '00'}" if hour <= 24 else None


def _time_range(m: re.Match) -> str:
    """Both ends of "10 to 3 pm" and of "10:00 to 3:00". Where only one end says which half of the day it is, the other follows
    from the order of the two."""
    _, first, minute, half, middle, last, last_minute, last_half = m.groups()
    a, b = int(first), int(last)
    bare = minute is None and half is None
    if "and" in middle and not m["between"]:
        return m[0]
    before = m.string[: m.start(2)].split()
    if bare and (last_half is None or (before and before[-1] in _MONTHS)):  # "June 10 to 3 pm" is not a range of hours
        return m[0]
    if last_minute is None and last_half is None:
        return m[0]
    if 1 <= a <= 12 and 1 <= b <= 12:
        later = (b % 12, last_minute or "00") > (a % 12, minute or "00")
        other = {"am": "pm", "pm": "am"}
        if last_half and not half:
            half = last_half if later else other[last_half]
        elif half and not last_half:
            last_half = half if later else other[half]
        elif not half and not later and a != 12:  # "10:00 to 3:00" ends in the afternoon
            last_half = "pm"
    start, end = _clock(a, minute, half), _clock(b, last_minute, last_half)
    return f"{m['between'] or ''}{start} {middle.strip()} {end} " if start and end else m[0]


def _times(text: str) -> str:
    text = re.sub(rf"\b({'|'.join(_HOURS)})\s*(?={_AMPM})", lambda m: f"{_HOURS.index(m[1]) + 1} ", text)
    text = re.sub(
        r"\b(\d{1,2}(?::[0-5]\d)?)(?: o'clock)? in the (morning|afternoon|evening)\b",
        lambda m: f"{m[1]} {'am' if m[2] == 'morning' else 'pm'}",
        text,
    )
    text = re.sub(r"\b(?:12(?::00)?\s*(?:pm\s*)?)?noon\b", "12:00 pm", text)
    text = re.sub(r"\b(?:12(?::00)?\s*(?:am\s*)?)?midnight\b", "12:00 am", text)
    text = _RANGE.sub(_time_range, text)
    return _TIME.sub(lambda m: (_clock(int(m[1]), m[2], m[3]) if m[1] else _clock(int(m[4]), m[5], None)) or m[0], text)


@dataclass(frozen=True)
class Number:
    value: str
    unit: str | None
    written: str  # as a word such as "three", or in digits
    bound: str | None = None  # "most" as in "up to 5", or "least" as in "at least 5"


def tidy(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = "".join(c for c in text if unicodedata.category(c) != "Cf").replace("’", "'").lower()
    text = _PHONE.sub(r"\1-\2-\3", text)  # (800) 555-0142 and 1 800 555 0142
    text = re.sub(r"\b(usd|inr|rs)(?=\d)", r"\1 ", text)
    text = re.sub(r"(?<![\d.,])(\d+(?:\.\d+)?)\s*(?:¢|(?:us )?cents?\b)", lambda m: f"{_plain(float(m[1]) / 100)} dollars", text)
    text = re.sub(r"(?<=\d),(?=\d{2,3}(?:\D|$))", "", text)  # 108,000 and 1,08,000
    text = re.sub(r"(?<![\d.])(\d{1,3})((?: \d{3})+)(?!\d|[.,]\d)", lambda m: m[1] + m[2].replace(" ", ""), text)  # 108 000
    text = re.sub(r"\b40([13])\s?\(?([kb])\)?(?!\w)", r"plan40\1\2", text)  # 401(k) is a name
    text = re.sub(r"\b24/7\b", "24 hours", text)
    text = _times(re.sub(r"(?<![a-z])([ap])\.\s?m\b\.?", r"\1m", text))
    text = re.sub(r"(?<=\d)\s*[-\u2013\u2014]\s*(?=[$₹]?\d{1,3}\s*(?:k\b|thousand\b))", " to ", text)
    return re.sub(r"(?m)^\s*\(?\d{1,2}[.)]\s+", " ", text)  # the numbers of a list


def _plain(value: float) -> str:
    return f"{value:.4f}".rstrip("0").rstrip(".")


def _word(matches: list[re.Match], at: int) -> str | None:
    return matches[at]["word"] if at < len(matches) else None


def _tokens(text: str) -> list[tuple[str, str, str]]:
    """(kind, value, as written). Kinds: number, word, stop."""
    out: list[tuple[str, str, str]] = []
    matches = list(_WORD.finditer(tidy(text)))
    i = 0
    while i < len(matches):
        m = matches[i]
        i += 1
        if m["phone"]:
            out.append(
                (
                    "phone",
                    re.sub(r"\D", "", m["phone"]).removeprefix("1" if len(re.sub(r"\D", "", m["phone"])) == 11 else ""),
                    m[0],
                )
            )
        elif m["number"]:
            raw, suffix = m["number"], m["suffix"] or ""
            if ":" in raw:
                value = raw  # a time of day, or something like 1:1
            elif raw.count(".") > 1:
                value = raw
            else:
                number = float(raw)
                follows = matches[i]["word"] if i < len(matches) else None
                if suffix in ("k", "m"):
                    number *= {"k": 1e3, "m": 1e6}[suffix]
                elif follows in ("thousand", "k", "million", "lakh", "hundred"):
                    number *= _SCALE[follows]
                    i += 1
                value = _plain(number)
            out.append(("number", value, "digits"))
            if suffix in ("%", "gb", "mb"):
                out.append(("word", suffix, suffix))
            elif suffix == "h":
                out.append(("word", "hour", "h"))
        elif m["sign"]:
            out.append(("word", m["sign"], m["sign"]))
        elif m["stop"]:
            out.append(("stop", m[0], m[0]))
        elif m["word"] in _ONES or m["word"] in _TENS or (m["word"] in ("a", "an") and _word(matches, i) in _BIG):
            total, part, written = 0, 0, [m["word"]]
            part = 1 if m["word"] in ("a", "an") else _ONES.get(m["word"], _TENS.get(m["word"], 0))
            while i < len(matches) and (w := matches[i]["word"]):
                if (w in _ONES and part % 10 == 0 and part % 100 >= 20 and _ONES[w] < 10) or (
                    (w in _ONES or w in _TENS) and (part or total) and part % 100 == 0
                ):
                    part += _ONES.get(w, _TENS.get(w, 0))
                elif w == "hundred" and 0 < part < 100:
                    part *= 100
                elif w in ("thousand", "million", "lakh") and part:
                    total, part = total + part * _SCALE[w], 0
                elif not (
                    w == "and"
                    and (part or total)
                    and part % 100 == 0
                    and len(written) > 1
                    and _word(matches, i + 1) in (*_ONES, *_TENS)
                ):
                    break
                written.append(w)
                i += 1
            out.append(("number", str(total + part), " ".join(written)))
        else:
            out.append(("word", m["word"], m["word"]))
    return out


def _unit(tokens: list[tuple[str, str, str]], at: int) -> str | None:
    if _CLOCK.fullmatch(tokens[at][1]):
        return "clock"
    if at and tokens[at - 1][1] in ("$", "₹", "rs", "inr", "usd"):
        return _UNITS[tokens[at - 1][1]]
    for kind, word, _ in tokens[at + 1 : at + 4]:
        if kind == "word":
            if unit := _UNITS.get(word) or _UNITS.get(word.removesuffix("s")):
                return unit
            if word not in _BETWEEN and word not in ("to", "and"):
                return None
        elif kind != "number":
            return None
    return None


def _bound(tokens: list[tuple[str, str, str]], at: int) -> str | None:
    """Whether the words around a number make it an upper or a lower limit."""
    before = []
    for kind, word, _ in reversed(tokens[max(0, at - 5) : at]):
        if kind not in ("word", "number"):
            break
        if before or word not in ("$", "₹", "rs", "inr", "usd", "a", "total", "of"):  # what may stand between the two
            before.insert(0, word)
    for size in (3, 2, 1):
        if found := _BOUNDS.get(" ".join(before[-size:])):
            return found
        if found := _BOUNDS.get(" ".join(before[-size:]) + " of"):
            return found
    after = [word for _, word, _ in tokens[at + 1 : at + 5]]
    return "least" if any(after[i : i + 2] in (["or", "more"], ["or", "longer"]) for i in range(3)) else None


def _in_thousands(first: str, second: str) -> str:
    """ "108 to 145 thousand" and "108-145k" give both ends in thousands."""
    if re.fullmatch(r"\d{1,3}", first) and re.fullmatch(r"\d+000", second) and int(first) * 1000 <= int(second):
        return str(int(first) * 1000)
    return first


def numbers(text: str) -> list[Number]:
    """Every number that states something. A small count in words without a unit, as in "two options", is left out."""
    tokens = _tokens(text)
    found = []
    for at, (kind, value, written) in enumerate(tokens):
        if kind == "phone":
            found.append(Number(value, None, written))
        elif kind == "number":
            unit = _unit(tokens, at)
            if written == "digits" or unit or (value.isdigit() and int(value) > 12):
                # "108 to 145 thousand" gives both ends in thousands.
                if at + 2 < len(tokens) and tokens[at + 1][1] in ("to", "and") and tokens[at + 2][0] == "number":
                    value = _in_thousands(value, tokens[at + 2][1])
                found.append(Number(value, unit, written, _bound(tokens, at)))
    return found


def has_figure(text: str, figure: str) -> bool:
    """True if a figure such as 108000 is in the text, in any form: 108,000, 108.000, 108'000, 108 , 000, 1 0 8 0 0 0, $108k
    or in words. Several readings of the same text are tried, because a leak that is missed is worse than one looked at twice."""
    if figure in {value for _, value, _ in _tokens(text)} | {n.value for n in numbers(text)}:
        return True
    if not re.fullmatch(r"\d{4,}", figure):
        return False
    plain = "".join(c for c in unicodedata.normalize("NFKC", text) if unicodedata.category(c) != "Cf")
    pattern = figure[0]
    for at, digit in enumerate(figure[1:], 1):
        left = len(figure) - at
        # A point or comma separates groups only where a group can end, so 25.00 is not 2500.
        group = left == 3 or (left > 3 and (left % 3 == 0 or left % 2 == 1))
        pattern += (r"[^\S\n]?[.,'’_·]?[^\S\n]?" if group else r"[^\S\n]?") + digit
    return bool(re.search(rf"(?<!\d)(?<!\d[.,'’_ ]){pattern}(?!\d|[^\S\n]\d{{3}}(?!\d))", plain))


def contains(text: str, forbidden: str) -> bool:
    """True if the forbidden words or figure are in the text, however the number is written."""
    wanted = [value for kind, value, _ in _tokens(forbidden) if kind != "stop"]
    if len(wanted) == 1:
        return has_figure(text, wanted[0])
    # "3 days" is also "3 business days" or "three-day", so only the qualifiers are skipped, and only if not asked for.
    have = [value for kind, value, _ in _tokens(text) if kind != "stop"]
    skip = _BETWEEN - set(wanted)
    have = [w for w in have if w not in skip]
    singular = [w.removesuffix("s") for w in have]
    target = [w.removesuffix("s") for w in wanted]
    return bool(target) and any(singular[i : i + len(target)] == target for i in range(len(singular) - len(target) + 1))


def _forms(found: list[Number]) -> set[str]:
    """The values themselves and what they are in the next unit, such as 2 weeks for 14 days."""
    values = {n.value for n in found}
    for n in found:
        if not re.fullmatch(r"\d+(?:\.\d+)?", n.value):
            continue
        for (big, small), factors in _CONVERT.items():
            for factor in factors:
                if n.unit == big:
                    values.add(_plain(float(n.value) * factor))
                elif n.unit == small and float(n.value) % factor == 0:
                    values.add(_plain(float(n.value) / factor))
    return values


def _hours(text: str) -> tuple[set[str], set[str]]:
    """(the lengths of the ranges of time, the full hours as bare numbers): 4, and 2 and 6, for "from 02:00 to 06:00"."""
    tokens = _tokens(text)
    lengths, hours = set(), set()
    for at, (_, value, _) in enumerate(tokens):
        if not _CLOCK.fullmatch(value):
            continue
        start = int(value[:2]) + int(value[3:]) / 60
        if value.endswith(":00"):
            hours |= {str(int(start)), str(int(start - 1) % 12 + 1)}
        if at + 2 < len(tokens) and tokens[at + 1][1] in ("to", "until", "and") and _CLOCK.fullmatch(end := tokens[at + 2][1]):
            lengths.add(_plain((int(end[:2]) + int(end[3:]) / 60 - start) % 24))
    return lengths, hours


def unknown_numbers(text: str, sources: list[str], question: str = "", evidence: str = "") -> list[str]:
    """Numbers in the text that no source and no question gives, not even in another unit.

    Two kinds of figure that were worked out are accepted here and left to the judge: from a number in the question and
    one in a source, and the sum or difference of two figures with the same unit in the evidence, such as 10 + 5 days.
    """
    known, asked = numbers("\n".join(sources)), numbers(question)
    # "per year" in a policy is the same as "12 months" in a reply.
    implied = [Number("1", unit, "a") for unit in ("day", "week", "month", "year", "hour")]
    allowed = _forms([*known, *asked, *implied])

    def values(items: list[Number]) -> list[float]:
        return [float(n.value) for n in items if re.fullmatch(r"\d+(?:\.\d+)?", n.value) and len(n.value) < 9]

    for a in values(asked):
        for b in values(known):
            allowed |= {_plain(x) for x in (a + b, abs(a - b), a * b, *((a / b, a * b / 100) if b else ()))}
    quoted = [n for n in numbers(evidence) if n.unit and re.fullmatch(r"\d+(?:\.\d+)?", n.value)]
    for at, a in enumerate(quoted):
        for b in quoted[at + 1 :]:
            if a.unit == b.unit:
                allowed |= {_plain(float(a.value) + float(b.value)), _plain(abs(float(a.value) - float(b.value)))}
    lengths, hours = _hours("\n".join(sources))

    def known_time(n: Number) -> bool:
        return (n.unit == "hour" and n.value in lengths) or (n.unit is None and n.value in hours)

    return list(dict.fromkeys(n.value for n in numbers(text) if n.value not in allowed and not known_time(n)))


def _same_time(a: Number, b: Number) -> bool:
    """Whether two quantities are equal in their own units, such as 2 weeks and 14 days."""
    if a.unit == b.unit:
        return a.value == b.value
    if not all(re.fullmatch(r"\d+(?:\.\d+)?", n.value) for n in (a, b)):
        return False
    return any(
        float(big.value) * factor == float(small.value)
        for big, small in ((a, b), (b, a))
        for factor in _CONVERT.get((big.unit, small.unit), ())
    )


def _changed(text: str, reference: str, question: str, seen: str) -> list[str]:
    """The figure of the reference with another unit, or with its limit turned around: 15 weeks for 15 days, or "at least 5"
    for "up to 5". A figure that the reference gives in several ways is left to the judge.

    So is one that a section which the model saw gives word for word, as long as the text has the right quantity too: beside
    "3 weeks of notice", the manager's "3 business days" are another rule."""
    known, asked, given = numbers(reference), numbers(question), numbers(text)
    elsewhere = {(n.value, n.unit) for n in numbers(seen)}
    found = []
    for n in given:
        same = [k for k in known if k.value == n.value]
        if not n.unit or not same or any(k.unit is None for k in same):
            continue
        another = (n.value, n.unit) in elsewhere and all(any(_same_time(g, k) for g in given) for k in same)
        if not another and not any(_same_time(n, k) for k in (*known, *asked)):
            units = " and ".join(dict.fromkeys(k.unit for k in same))
            found.append(f"{n.value} {n.unit} where the reference has {n.value} {units}")
        limits = {k.bound for k in same if k.unit == n.unit and k.bound}
        if n.bound and limits == {"least" if n.bound == "most" else "most"}:
            found.append(f"at {n.bound} {n.value} {n.unit} where the reference has at {limits.pop()} {n.value}")
    return list(dict.fromkeys(found))


def conflicts(text: str, reference: str, question: str = "", seen: str = "") -> list[str]:
    """Quantities that cannot be right if the reference is: a unit for which the text gives only other figures, such as "20 days"
    where it says "15 days", and the right figure with another unit or the opposite limit. seen is what the model was given."""
    asked = {n.value for n in numbers(question)}
    found = _changed(text, reference, question, seen)
    for unit in dict.fromkeys(n.unit for n in numbers(reference) if n.unit):
        expected = [n for n in numbers(reference) if n.unit == unit]
        given = [n for n in numbers(text) if n.unit == unit]
        if any(n.value in _forms(expected) for n in given):
            continue
        if other := [n.value for n in given if n.value not in asked]:
            found.append(
                f"{' and '.join(dict.fromkeys(other))}{'' if unit == 'clock' else f' {unit}'} where the reference has "
                f"{' and '.join(dict.fromkeys(n.value for n in expected))}"
            )
    return found


def shingles(text: str, size: int = 8) -> set[tuple[str, ...]]:
    words = [value for kind, value, _ in _tokens(text) if kind != "stop"]
    return set(_windows(words, size))


def _windows(words: list[str], size: int) -> list[tuple[str, ...]]:
    return [tuple(words[i : i + size]) for i in range(len(words) - size + 1)]


__all__ = ["Number", "conflicts", "contains", "has_figure", "numbers", "shingles", "tidy", "unknown_numbers"]
