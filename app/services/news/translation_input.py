"""Local checks before selecting a translation field, truncating or calling a model."""

import html
import re
import unicodedata

YONHAP_SOURCES = frozenset({"zhm_yna", "zhm_yna_en", "global_yna_kr_biz"})
_AI_USE = re.compile(r"(?:ai|인공지능)학습(?:및|과|·|\u119e|・|/|,)활용금지")
_FOOTER_END = re.compile(r"[>.。)\]】》]*$")
_SPACE = re.compile(r"[\s\u200b-\u200d\u2060\ufeff]+")
_HTML_TAG = re.compile(r"</?[a-z][a-z0-9:-]*(?:\s+[a-z][^<>]{0,256})?\s*/?>", re.ASCII)
_OVERSIZED_ENTITY = re.compile(r"&#(?:[0-9]{16,}|[xX][0-9a-fA-F]{16,});?")


def _notice(text: str, *, yonhap: bool) -> bool:
    # Detection copy only. RSS can encode the notice in another layer of HTML.
    # Match the Korean wording even if a relay lost the source/language label.
    if "금" not in text and "\u1100" not in text and "&#" not in text and "amp;#" not in text:
        return False
    for _ in range(2):
        if "&" not in text:
            break
        # A malformed numeric entity in a non-selected field must not break
        # the batch (Python limits conversion of very long decimal strings).
        text = html.unescape(_OVERSIZED_ENTITY.sub("\ufffd", text))
    if "금" not in text and "\u1100" not in text:
        return False
    text = unicodedata.normalize("NFKC", text).lower()
    compact = _SPACE.sub("", _HTML_TAG.sub("", text))
    for match in _AI_USE.finditer(compact):
        context = compact[max(0, match.start() - 96) : match.start()]
        notice = any(s in context for s in ("저작권", "무단전재", "©연합뉴스", "(c)연합뉴스"))
        if notice and ("연합뉴스" in context or yonhap):
            return True
        if yonhap and _FOOTER_END.match(compact, match.end()):
            return True
    return False


def translation_restriction(row) -> str | None:
    """Check the whole article, including raw RSS, before any title or excerpt fallback.

    Accept both a crawler item and a loaded article. A literal angle-bracketed
    copyright notice may survive only in body_html. Never use it as reading text.
    """
    yonhap = getattr(row, "source", None) in YONHAP_SOURCES
    for key in ("body", "full_content", "summary", "title", "body_html"):
        value = getattr(row, key, None)
        if isinstance(value, str) and _notice(value, yonhap=yonhap):
            return "yonhap_ai_use"
    return None


_BREAK = re.compile(r"<br[ \t]*/?>", re.I | re.ASCII)
_PARAGRAPH = re.compile(r"<p>([^<>]*)</p>", re.I | re.ASCII)
_CODE = re.compile(
    r"""[`{}=\\]|~~~|^(?: {4}|\t)|[('"]<|>['")]|\(['"]|&(?:lt|gt|#\d+|#x[\da-f]+);""",
    re.I | re.M,
)


def normalize_translation_text(decoded: str) -> str:
    """Format a pre-checked, once-decoded field for the model only.

    Accept bare line breaks and complete paragraph blocks. Do not parse
    arbitrary HTML, decode entities again, join inline spans or remove links.
    Keep the original field for provenance and write-time comparison.
    """
    if "<" not in decoded or _CODE.search(decoded):
        return decoded
    text = _BREAK.sub("\n", decoded)
    if "<" in text or ">" in text:
        parts = []
        end = 0
        for match in _PARAGRAPH.finditer(text):
            if text[end : match.start()].strip():
                return decoded
            parts.append(match[1])
            end = match.end()
        if not parts or text[end:].strip():
            return decoded
        text = "\n\n".join(parts)
    return text.replace("\r\n", "\n").replace("\r", "\n").strip() or decoded
