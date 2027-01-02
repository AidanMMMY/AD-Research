"""Compare explicit named dates with Chinese calendar dates. Never write a reconstructed number."""

import re
from datetime import date

from app.services.news.translation_numbers import _BRACKET, _NUMBER, literal_conflict, strict_match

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
# Only explicit month/year expressions with temporal context. "May"
# alone may be a name or a verb and cannot license a numeric month.
_EN_PERIOD = re.compile(
    _PATTERNS["en"].pattern
    + r"|(?:"
    + "|".join(
        rf"(?<=\b{p} )"
        for p in (
            "since",
            "by",
            "from",
            "in",
            "during",
            "until",
            "through",
            "after",
            "before",
            "of",
        )
    )
    + r")(?P<period_month>(?-i:"
    + "|".join(m.capitalize() for m in _MONTHS)
    + rf")) +(?P<period_year>{_YEAR})"
    + _END,
    re.I,
)
_CN_PERIOD = re.compile(
    _CN.pattern
    + rf"|(?<![0-9.,+−$€£¥/–—-])(?P<period_year>{_YEAR})年(?P<period_month>0?[1-9]|1[0-2])月"
    + r"(?![0-9零〇一二三四五六七八九十日号]|[ \t]+[0-9])"
)


# A month with no day/year needs its own evidence. Restrict the first
# supported forms to temporal prepositions and an explicit phrase boundary.
_FR_WINDOW = re.compile(
    _PATTERNS["fr"].pattern
    + rf"|\b(?P<timing>en|fin) (?P<month_only>{'|'.join(_FR)})(?=[,;:!?]|\.(?!\d)|$)",
    re.I,
)
_CN_NAMES = {m: i for i, m in enumerate("一 二 三 四 五 六 七 八 九 十 十一 十二".split(), 1)}
_CN_WINDOW = re.compile(
    _CN.pattern
    + r"|(?<![\d零〇一二三四五六七八九十百千万亿第每上次去今明年.,+−$€£¥/–—-])"
    + rf"(?P<month_only>0?[1-9]|1[0-2]|{'|'.join(_CN_NAMES)})月(?P<timing>底|末)?"
    + r"(?!\s*[\d零〇一二三四五六七八九十日号初中上下底末至到—–/.-])"
)


def _patterns(lang, periods):
    if lang == "en" and periods:
        return _EN_PERIOD, _CN_PERIOD
    if lang == "fr" and periods:
        return _FR_WINDOW, _CN_WINDOW
    return _PATTERNS.get(lang), _CN


def _rendered(match):
    fields = match.groupdict()
    if month := fields.get("month_only"):
        number = _CN_NAMES[month] if month in _CN_NAMES else int(month)
        return None, number, "end" if fields["timing"] else None
    if fields.get("period_year"):
        return int(fields["period_year"]), int(fields["period_month"]), None
    return tuple(int(fields[k]) if fields[k] else None for k in ("y", "m", "d"))


_BRACKETS = re.compile("[⟦⟧]")
# A year omitted on either side remains unknown. Do not silently borrow the current year.
_UNCERTAIN = re.compile(r"去年|本年|今年|明年|次年|上年|翌年|前年|后年|去年同期")


def _named(match, lang):
    g = match.groupdict()
    if month := g.get("month_only"):
        return None, _FR[month.lower()], "end" if g["timing"].lower() == "fin" else None
    if g.get("period_year"):
        return int(g["period_year"]), _EN[g["period_month"].lower()], None
    month = (g.get("m") or g["m2"]).lower().rstrip(".")
    day = int((g.get("d") or g["d2"]).removesuffix("er"))
    year = int(g["y"]) if g["y"] else None
    month = (_EN if lang == "en" else _FR)[month]
    date(year or 2000, month, day)
    return year, month, day


def calendar_conflict(src, candidate, lang, *, periods=False):
    """Equal digit bags can hide two dates collapsed into one, or a swapped month."""
    source_pattern, chinese = _patterns(lang, periods)
    if source_pattern is None or not source_pattern.search(src):
        return False
    try:
        original = [_named(m, lang) for m in source_pattern.finditer(src)]
    except ValueError:
        return True
    rendered = [_rendered(m) for m in chinese.finditer(candidate)]
    if not rendered:
        # Preserve a verbatim source date, but never count a bare day as a month.
        try:
            return original != [_named(m, lang) for m in source_pattern.finditer(candidate)]
        except ValueError:
            return True
    extra = len(original)
    if chinese is _CN_WINDOW:
        extra -= sum(m["month_only"] in _CN_NAMES for m in chinese.finditer(candidate))
    if periods and len(_NUMBER.findall(candidate)) != len(_NUMBER.findall(src)) + extra:
        # Each numerically rendered month adds one number. A matching bag can
        # otherwise conceal a missing amount consumed as a month number.
        return True
    return original != rendered


def calendar_proof(src, answer, lang, reject, *, periods=False):
    """Require one-to-one dates and unchanged intervening quantities within each paragraph."""
    source_pattern, chinese = _patterns(lang, periods)
    if source_pattern is None or not isinstance(answer, str) or _BRACKETS.search(src):
        return None
    if len(answer) > max(200, 4 * len(src)) or not source_pattern.search(src):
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
        left, right = list(source_pattern.finditer(a)), list(chinese.finditer(b))
        if len(left) != len(right):
            return None
        if re.search(r"[a-zA-ZÀ-ÿ]{2}", source_pattern.sub("", a)) and not re.search(
            r"[\u3400-\u9fff]", chinese.sub("", b)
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
            if stamp != _rendered(y):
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
