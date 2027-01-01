"""Prove narrow numeric equivalences. Never replace a translated number with source data."""

import re
import unicodedata
from collections import Counter
from datetime import date
from decimal import Decimal

_WIDE = str.maketrans("０１２３４５６７８９＋－％．−", "0123456789+-%.-")
_SUBMITTED = re.compile(r"[+−-]?[$€£¥]?[0-9]+(?:[.,:/-][0-9]+)*(?: ?[%‰])?")
_BRACKET = re.compile(rf"⟦[ \u00a0\u3000]{{0,2}}({_SUBMITTED.pattern})[ \u00a0\u3000]{{0,2}}⟧")
_GAP = r"[ \u00a0\u202f\u2009\u3000]{0,2}"
_SPACED = re.compile(
    rf"⟦{_GAP}(?:([+−-]){_GAP})?(?:([$€£¥]){_GAP})?"
    rf"([0-9]+(?:[.,:/-][0-9]+)*)(?:{_GAP}([%‰]))?{_GAP}⟧"
)
_NUMBER = re.compile(r"[+\-]?[$€£¥]?[0-9]+(?:[.,:/-][0-9]+)*(?: ?[%‰])?")
_GROUP = re.compile(r"([+\-]?[$€£¥]?)[1-9][0-9]{0,2}(?:,[0-9]{3})+(?:\.[0-9]+)?[%‰]?")
_QUARTER = re.compile(r"(?<![A-Za-z0-9])Q([1-4])(?![A-Za-z0-9])", re.I)
_CN_QUARTER = re.compile(r"第([一二三四])季度")
_PERCENT = re.compile(r"(?<![0-9.,+\-])([+\-])([0-9]+(?:\.[0-9]+)?)\s?%(?![%‰])")
_CHANGE = re.compile(
    r"(下降|下跌|减少|降低|增长|上涨|上升|增加)\s*([0-9]+(?:\.[0-9]+)?)\s?%(?![%‰])"
)
_USD = re.compile(
    r"(?<![a-z0-9+\-])(?:US\$|USD)\s*([0-9]{1,12}(?:\.[0-9]{1,8})?)\s+(million|billion)\b", re.I
)
_CN_USD = re.compile(r"(?<![+\-.,0-9])([0-9]{1,16}(?:\.[0-9]{1,8})?)\s*(亿|万)美元")
_UNSAFE = re.compile(
    r"[~～≈<>≤≥]|以上|以下|左右|大约|约为|约(?=\s*\d)|近似|多于|少于|不到|逾|"
    r"\b(?:approximately|around|about|over|under|above|below|nearly|roughly|more|less)\b|"
    r"不|未|无|非|否|没|并无|从|达到|超过|不足|低于|至少|至多|负增长|负值|难以|避免|拒绝|上限|下限|至|百分点|基点|倍|[零〇壹贰叁肆伍陆柒捌玖拾]|\b(?:not|never|no|neither|from|to|bps|points?)\b",
    re.I,
)
_MONEY = re.compile(
    r"[$€£¥]|美元|美金|欧元|日元|英镑|人民币|港元|加元|澳元|万元|亿元|[万亿兆]|\b(?:USD|EUR|GBP|JPY|CNY|RMB|million|billion|trillion|thousand)\b",
    re.I,
)
_OTHER_DIGIT = re.compile(r"[^\D0-9]")
_OPPOSITE_SIGN = re.compile(
    r"(?:(?:下跌|下降|减少|降低)\s*\+|(?:上涨|上升|增加|增长)\s*-)\s*\d+(?:[.,٫]\d+)?\s*[%‰٪]"
)
_LOCAL_LITERAL = re.compile(
    r"[+-]?[ \u00a0]{0,2}[$€£¥₹₩]?[ \u00a0]{0,2}\d+(?:[.,:/٫٬–-]\d+)*(?:[ \u00a0]{0,2}[%‰٪])?"
)
_PREFIX_MONEY = re.compile(
    r"(?<![a-z])(?P<currency>US\$|USD|EUR|GBP|CNY|JPY|[$€£])\s{0,3}[+-]?\s{0,3}"
    r"[0-9]+(?:[.,][0-9]+)*(?:\s*(?P<scale>thousand|million|billion|trillion)(?![a-z]))?"
    r"(?![0-9a-z]|[.,][0-9])",
    re.I,
)
_SUFFIX_MONEY = re.compile(
    r"(?<![0-9.,])[0-9]+(?:[.,][0-9]+)*\s{0,3}(?P<scale>万亿|千亿|百亿|十亿|亿|千万|百万|十万|万|千|百)?"
    r"\s{0,3}(?P<currency>美元|美金|欧元|英镑|人民币|日元)"
)
_CURRENCIES = {
    "us$": "usd",
    "美元": "usd",
    "美金": "usd",
    "€": "eur",
    "欧元": "eur",
    "£": "gbp",
    "英镑": "gbp",
    "人民币": "cny",
    "日元": "jpy",
}
_SCALES = {"thousand": "千", "million": "百万", "billion": "十亿", "trillion": "万亿"}


def _local_literals(text):
    return Counter(
        item.strip() for item in _LOCAL_LITERAL.findall(text) if _OTHER_DIGIT.search(item)
    )


def literal_conflict(original: str, candidate: str) -> bool:
    """Additional vetoes after the ordinary numeric tokens match. Never grant equivalence."""
    a, b = original.translate(_WIDE), candidate.translate(_WIDE)
    if _OPPOSITE_SIGN.search(b):
        return True
    if _OTHER_DIGIT.search(a) or _OTHER_DIGIT.search(b):
        # Keep non-ASCII decimal digits opaque, including signs, separators and units.
        if _local_literals(a) != _local_literals(b):
            return True
    if not (src := _PREFIX_MONEY.search(a)) or len(_NUMBER.findall(a)) != 1:
        return False
    dst = _SUFFIX_MONEY.search(b) or _PREFIX_MONEY.search(b)
    if not dst or len(_NUMBER.findall(b)) != 1:
        return False
    currency = src["currency"].lower()
    translated = dst["currency"].lower()
    left = _CURRENCIES.get(currency, currency)
    right = _CURRENCIES.get(translated, translated)
    # A bare dollar sign cannot prove USD. Only rule out clear contradictions.
    if left != right and {left, right} != {"$", "usd"}:
        return True
    scale = (src["scale"] or "").lower()
    translated_scale = (dst["scale"] or "").lower()
    return _SCALES.get(scale, scale) != _SCALES.get(translated_scale, translated_scale)


def _tokens(text, en):
    values = _NUMBER.findall(text)
    return [
        v.replace(",", "") if en and _GROUP.fullmatch(v) else v
        for token in values
        for v in [token.replace(" ", "")]
    ]


def _money(text):
    return Counter(v.lower() for v in _MONEY.findall(text))


def strict_match(original, candidate, lang):
    """Extra guard on new recoveries only. Preserve order, currency, scale and precision."""
    a, b = original.translate(_WIDE), candidate.translate(_WIDE)
    en = lang == "en"
    return (
        not _OTHER_DIGIT.search(a + b)
        and _tokens(a, en) == _tokens(b, en)
        and _money(a) == _money(b)
        and not re.search(r"[0-9]\s*[十百千万亿兆倍]", b)
        and not re.search(r"(?:百分之|千分之|百分点|基点)", b)
    )


def exact_spacing(original, marked, value, lang, rejection):
    """Remove horizontal gaps at literal edges only, never reconstruct a missing digit."""
    if not marked or not isinstance(value, str) or len(value) > max(200, len(original) * 4):
        return None
    expected = [item.replace(" ", "") for item in _BRACKET.findall(marked)]
    if not expected or value.count("⟦") != len(expected) or value.count("⟧") != len(expected):
        return None
    # Build the output from the translation. The source is only a comparator.
    seen = []

    def unwrap(match):
        literal = "".join(match.groups(""))
        seen.append(literal)
        return literal

    candidate = _SPACED.sub(unwrap, value).strip()
    if (
        seen != expected
        or re.search(r"[%‰٪+\-]|上下|大概|将近", _SPACED.sub("", value).translate(_WIDE))
        or _UNSAFE.search(original + " " + candidate)
        or rejection(original, candidate)
        or not strict_match(original, candidate, lang)
    ):
        return None
    return candidate, "spacing"


# Additional layouts allowed *inside* a submitted numeric field. A wrapper must
# contain a complete numeric part, a currency prefix, or a single compound
# expression. In particular, it cannot absorb arbitrary prose or two counts.
_CURRENCY = r"(?:US\$|HK\$|USD|EUR|GBP|CNY|JPY|[$€£¥])"
_QUANTITY = rf"[+−-]?(?:{_CURRENCY} ?)?[0-9]+(?:[.,:：/-][0-9]+)*(?: ?[%‰])?"
_STAMP = r"(?:19|20)[0-9]{2}-[0-9]{2}-[0-9]{2}[ T][0-9]{2}:[0-9]{2}(?::[0-9]{2})?"
_EXPRESSION = re.compile(rf"{_STAMP}|{_QUANTITY}(?: ?[–—-] ?{_QUANTITY})?")
_ISO_DATE = re.compile(
    r"(?<![0-9$€£¥.,:/+−-])((?:19|20)[0-9]{2})年([0-9]{2})月([0-9]{2})日(?![0-9%‰/-])"
)
_LAYOUT_FRAME = re.compile(
    rf"⟦(?=[^⟦⟧\r\n]{{1,96}}⟧){_GAP}(?:{_EXPRESSION.pattern}|{_CURRENCY}|{_ISO_DATE.pattern}){_GAP}⟧"
)
_UNBOUND = re.compile(
    r"[+−–—%‰٪±-]|上下|大概|将近|负|千分之|百分之|港币|[上中下]午|晚上|凌晨|"
    r"[一二三四五六七八九十百千万亿兆两]|[.,a-z(（]#|#[a-z)）]|#\s*[元倍年月日时分秒]|"
    r"(?<![a-z])(?:percent|bn|mn|bps|k|m|b|am|pm|million|billion|trillion|thousand)(?![a-z])",
    re.I,
)


def _layout_signature(text):
    """Include currency prefixes, compound separators and exact decimal spelling."""
    residue = _EXPRESSION.sub("#", text.translate(_WIDE))
    if (
        _MONEY.search(residue)
        or _UNBOUND.search(residue)
        or any(unicodedata.category(c) in {"Sc", "Cf", "Nl", "No"} for c in residue)
    ):
        return None
    return _EXPRESSION.findall(text)


def literal_layout(original, marked, value, lang, rejection):
    """Prove submitted numeric groups even if their wrapper boundaries moved."""
    if (
        not isinstance(marked, str)
        or not isinstance(value, str)
        or len(value) > max(200, len(original) * 4)
        or "⟦" not in value
        or re.search("[⟦⟧]", original)
        or "⟦" not in marked
        or _SUBMITTED.sub(r"⟦\g<0>⟧", original) != marked
    ):
        return None

    residue = _LAYOUT_FRAME.sub("#", value)
    if re.search(r"[⟦⟧\d]", residue) or re.search(r"[0-9]⟧[.,]?⟦[0-9]", value):
        return None
    # Preserve every translated character except the wrapper itself. The source
    # and the canonical comparison key are never used to synthesize the output.
    clean = value.replace("⟦", "").replace("⟧", "").strip()

    # Compare a literal ISO date only with a fully specified, valid Chinese
    # rendering of that date. No inferred year, reordered slash dates or padding.
    def iso(match):
        stamp = "-".join(match.groups())
        date.fromisoformat(stamp)
        return stamp

    try:
        normalized = _ISO_DATE.sub(iso, clean)
    except ValueError:
        return None
    key = re.sub(r"(?<=[0-9])：(?=[0-9])", ":", normalized)
    if (
        rejection(original, clean)
        or _UNSAFE.search(original + " " + clean)
        or not strict_match(original, key, lang)
        or (len(original) >= 100 and len(clean) * 8 < len(original))
    ):
        return None
    left = [s for s in original.splitlines() if s.strip()]
    right = [s for s in key.splitlines() if s.strip()]
    if len(left) != len(right):
        return None
    for src, dst in zip(left, right, strict=True):
        # A date's 年/月/日 alone must not make a missing paragraph look translated.
        if re.search(r"[a-zA-ZÀ-ÿ]{2}", src) and not re.search(r"[\u3400-\u9fff]", dst):
            return None
        signature = _layout_signature(src)
        if signature is None or signature != _layout_signature(dst):
            return None
    return clean, "layout"


def equivalent(original, value, lang, rejection):
    """Return (unwrapped original translation, proof class), or fail closed."""
    if not isinstance(value, str) or len(value) > max(200, len(original) * 4):
        return None
    candidate = _BRACKET.sub(r"\1", value.translate(_WIDE)).strip()
    if "⟦" in candidate or "⟧" in candidate or re.search(r"[⟦⟧]", original):
        return None
    reason = rejection(original, candidate)
    if reason is None and strict_match(original, candidate, lang):
        return candidate, "format"
    # If a still-wrapped literal lost its sign or scale, require a fresh
    # translation rather than interpreting a partially rewritten wrapper.
    if reason != "numbers" or lang != "en" or "⟦" in value:
        return None
    a = original.translate(_WIDE)
    b = candidate
    if (
        len(a) > 400
        or _OTHER_DIGIT.search(a + b)
        or len(_NUMBER.findall(a)) != 1
        or _UNSAFE.search(a + " " + b)
    ):
        return None
    if re.search(r"[一二三四五六七八九十百千万亿两]+(?:人|元|倍|个|次|天|年|家|万|亿|点)", b):
        return None
    if (q := _QUARTER.search(a)) and (cn := _CN_QUARTER.search(b)):
        if (
            not _NUMBER.search(b)
            and len(_CN_QUARTER.findall(b)) == 1
            and "一二三四"[int(q[1]) - 1] == cn[1]
            and not _MONEY.search(a + b)
        ):
            return candidate, "semantic"
    if len(_NUMBER.findall(b)) != 1:
        return None
    if (p := _PERCENT.search(a)) and (change := _CHANGE.search(b)):
        direction = "-" if change[1] in {"下降", "下跌", "减少", "降低"} else "+"
        if (
            p[1] == direction
            and p[2] == change[2]
            and not _MONEY.search(a + b)
            and not re.search(r"[-+]", b)
            and len(re.findall(r"下降|下跌|减少|降低|增长|上涨|上升|增加", b)) == 1
        ):
            return candidate, "semantic"
    if (m := _USD.search(a)) and (c := _CN_USD.search(b)):
        if (
            not Decimal(m[1])
            or _MONEY.search(_USD.sub("", a) + _CN_USD.sub("", b))
            or re.search(r"[%‰+\-]", a + b)
        ):
            return None
        if Decimal(m[1]) * (10**6 if m[2].lower() == "million" else 10**9) == Decimal(c[1]) * (
            10**8 if c[2] == "亿" else 10**4
        ):
            return candidate, "semantic"
    return None
