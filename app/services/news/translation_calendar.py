"""Compare explicit named dates with Chinese calendar dates. Never write a reconstructed number."""

import re
from datetime import date

from app.services.news.translation_numbers import _BRACKET, literal_conflict, strict_match

_MONTHS = (
    "january february march april may june july august september october november december".split()
)
_FRENCH = "janvier février mars avril mai juin juillet août septembre octobre novembre décembre"
_EN = {name: i for i, name in enumerate(_MONTHS, 1)}
_EN.update({name[:3]: i for name, i in list(_EN.items())})
_EN["sept"] = 9
_FR = {name: i for i, name in enumerate(_FRENCH.split(), 1)}
_EN_MONTH = "(?:" + "|".join(_EN) + r")\.?"
_YEAR = r"(?:19|20)[0-9]{2}"
_DAY = r"(?:0?[1-9]|[12][0-9]|3[01])"
_START = r"(?<![\w+−$€£¥/–—-])"
# Don't promote 'December 3.7%', 'January 1-3', or a currency/scale to a date.
_END = r"(?![\w%‰/–—-]|[.,:]\d|[ \t]*(?:[%‰$€£¥–—-]|(?:million|billion|trillion|percent|bps)\b))"
_PATTERNS = {
    "en": re.compile(
        _START
        + rf"(?:(?P<m>{_EN_MONTH}) +(?P<d>{_DAY})|(?P<d2>{_DAY}) +(?P<m2>{_EN_MONTH}))"
        + rf"(?:(?:,? +)(?P<y>{_YEAR}))?(?!,? +{_YEAR}\b)"
        + _END,
        re.I,
    ),
    "fr": re.compile(
        _START
        + rf"(?P<d>1er|{_DAY}) +(?P<m>{'|'.join(_FR)})(?: +(?P<y>{_YEAR}))?"
        + rf"(?! +{_YEAR}\b)"
        + _END,
        re.I,
    ),
}
_CN = re.compile(
    rf"(?<![0-9.,+−$€£¥/–—-])(?:(?P<y>{_YEAR})年)?(?P<m>0?[1-9]|1[0-2])月(?P<d>{_DAY})[日号]"
)
_BRACKETS = re.compile("[⟦⟧]")
# A year omitted on either side remains unknown. Do not silently borrow the current year.
_UNCERTAIN = re.compile(r"去年|本年|今年|明年|次年|上年|翌年|前年|后年|去年同期")


def _named(match, lang):
    g = match.groupdict()
    month = (g.get("m") or g["m2"]).lower().rstrip(".")
    day = int((g.get("d") or g["d2"]).removesuffix("er"))
    year = int(g["y"]) if g["y"] else None
    month = (_EN if lang == "en" else _FR)[month]
    date(year or 2000, month, day)
    return year, month, day


def calendar_conflict(src, candidate, lang):
    """Equal digit bags can hide two dates collapsed into one, or a swapped month."""
    if lang not in _PATTERNS or not _PATTERNS[lang].search(src):
        return False
    try:
        original = [_named(m, lang) for m in _PATTERNS[lang].finditer(src)]
    except ValueError:
        return True
    rendered = [tuple(int(v) if v else None for v in m.groups()) for m in _CN.finditer(candidate)]
    if not rendered:
        # Preserve a verbatim source date, but never count a bare day as a month.
        try:
            return original != [_named(m, lang) for m in _PATTERNS[lang].finditer(candidate)]
        except ValueError:
            return True
    return original != rendered


def calendar_proof(src, answer, lang, reject):
    """Require one-to-one dates and unchanged intervening quantities within each paragraph."""
    if lang not in _PATTERNS or not isinstance(answer, str) or _BRACKETS.search(src):
        return None
    if len(answer) > max(200, 4 * len(src)) or not _PATTERNS[lang].search(src):
        return None
    clean = _BRACKET.sub(r"\1", answer).strip()
    if _BRACKETS.search(clean) or _UNCERTAIN.search(clean):
        return None
    if len(src) >= 100 and len(clean) * 8 < len(src):
        return None
    lines = [s for s in src.splitlines() if s.strip()]
    translations = [s for s in clean.splitlines() if s.strip()]
    if len(lines) != len(translations):
        return None
    canonical = []
    for a, b in zip(lines, translations, strict=True):
        left, right = list(_PATTERNS[lang].finditer(a)), list(_CN.finditer(b))
        if len(left) != len(right):
            return None
        if re.search(r"[a-zA-ZÀ-ÿ]{2}", _PATTERNS[lang].sub("", a)) and not re.search(
            r"[\u3400-\u9fff]", _CN.sub("", b)
        ):
            return None
        # Compare the surrounding numbers separately so a date cannot absorb a second value.
        i = j = 0
        pieces = []
        for x, y in zip(left, right, strict=True):
            try:
                stamp = _named(x, lang)
            except ValueError:
                return None
            if stamp != tuple(int(v) if v else None for v in y.groups()):
                return None
            gap, translated = a[i : x.start()], b[j : y.start()]
            if not strict_match(gap, translated, lang) or literal_conflict(gap, translated):
                return None
            pieces.extend((gap, y[0]))
            i, j = x.end(), y.end()
        if not strict_match(a[i:], b[j:], lang) or literal_conflict(a[i:], b[j:]):
            return None
        pieces.append(a[i:])
        canonical.append("".join(pieces))
    if reject("\n".join(canonical), clean):
        return None
    return clean, "calendar"
