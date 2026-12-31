"""Prove narrow numeric equivalences. Never replace a translated number with source data."""

import re
from collections import Counter
from decimal import Decimal

_WIDE = str.maketrans("０１２３４５６７８９＋－％．−", "0123456789+-%.-")
_BRACKET = re.compile(
    r"⟦[ \u00a0\u3000]{0,2}([+−-]?[$€£¥]?[0-9]+(?:[.,:/-][0-9]+)*(?: ?[%‰])?)[ \u00a0\u3000]{0,2}⟧"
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
    r"不|未|无|非|否|没|并无|从|达到|超过|不足|低于|至少|至多|负增长|负值|难以|避免|拒绝|上限|下限|至|百分点|基点|倍|[零〇壹贰叁肆伍陆柒捌玖拾]|\b(?:not|never|no|neither|from|to|bps|points?)\b",
    re.I,
)
_MONEY = re.compile(
    r"[$€£¥]|美元|美金|欧元|日元|英镑|人民币|港元|加元|澳元|万元|亿元|[万亿兆]|\b(?:USD|EUR|GBP|JPY|CNY|RMB|million|billion|trillion|thousand)\b",
    re.I,
)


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
        _tokens(a, en) == _tokens(b, en)
        and _money(a) == _money(b)
        and not re.search(r"[0-9]\s*[十百千万亿兆倍]", b)
        and not re.search(r"(?:百分之|千分之|百分点|基点)", b)
    )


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
    if len(_NUMBER.findall(a)) != 1 or _UNSAFE.search(a + " " + b) or len(a) > 400:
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
        if _MONEY.search(_USD.sub("", a) + _CN_USD.sub("", b)) or re.search(r"[%‰+\-]", a + b):
            return None
        if Decimal(m[1]) * (10**6 if m[2].lower() == "million" else 10**9) == Decimal(c[1]) * (
            10**8 if c[2] == "亿" else 10**4
        ):
            return candidate, "semantic"
    return None
