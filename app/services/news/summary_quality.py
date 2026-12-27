"""Cheap output checks shared by the summary writer and readers of older rows."""

import re

from app.services.news.world_feeds import LINK_ONLY_SOURCES

MAX_SUMMARY_CHARS = 80
_HAN = re.compile(r"[㐀-䶿一-鿿]")
_KANA_HANGUL = re.compile(r"[ぁ-ゖァ-ヺ가-힣]")
_UNSAFE = re.compile(r"https?://|<[/!a-z]|^`{3}|^[{[]", re.I)


def _key(text: str) -> str:
    return "".join(text.split()).rstrip("。.!！?？…")


def usable_summary(
    text: str | None, *, source: str | None, title: str | None, title_zh: str | None
) -> str | None:
    """Suppress obvious non-Chinese output and echoes without modifying the cache."""
    if not text or source in LINK_ONLY_SOURCES:
        return None
    line = text.strip()
    if len(line) > MAX_SUMMARY_CHARS or len(line.splitlines()) != 1 or _UNSAFE.search(line):
        return None
    # Legacy cuts can leave part of a number with its scale or unit missing.
    if re.search(r"\d[.,，]?\s*…+$", line):
        return None
    # A script sanity check, not a language classifier. Keep Latin names and tickers.
    if len(_HAN.findall(line)) <= len(_KANA_HANGUL.findall(line)):
        return None
    if _key(line) in {_key(title or ""), _key(title_zh or "")}:
        return None
    return line


def shorten_summary(line: str) -> str:
    """Prefer a clause boundary. Never manufacture a smaller amount by slicing digits."""
    if len(line) <= MAX_SUMMARY_CHARS:
        return line
    prefix = line[: MAX_SUMMARY_CHARS - 1]
    boundary = max(prefix.rfind(stop) for stop in "，。；！？;!?")
    if boundary > 0:
        prefix = prefix[:boundary]
    elif any(c.isdigit() for c in line):
        return ""
    return prefix.rstrip("，。、；,.; ") + "…"
