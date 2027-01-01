"""Offline source-policy and prompt-format checks. No provider or network required."""

import html
import unicodedata
from types import SimpleNamespace

import pytest

from app.services.news.sources.rss_common import parse_rss_items
from app.services.news.translation_input import normalize_translation_text, translation_restriction

NOTICE = "<저작권자(c) 연합뉴스, 무단 전재-재배포, AI 학습 및 활용 금지>"


@pytest.mark.parametrize("field", ["title", "body", "full_content", "summary", "body_html"])
def test_every_source_field_checked_before_truncation_or_fallback(field):
    row = SimpleNamespace(
        source="zhm_yna", language="ko", title="전망", body="7%", full_content="결과 7%"
    )
    setattr(row, field, "가" * 16_100 + NOTICE)
    before = vars(row).copy()
    assert translation_restriction(row) == "yonhap_ai_use"
    assert vars(row) == before


@pytest.mark.parametrize(
    "notice",
    [
        NOTICE,
        html.escape(NOTICE),
        html.escape(html.escape(NOTICE)),
        html.escape(NOTICE.encode("ascii", "xmlcharrefreplace").decode()),
        pytest.param("&#" + "1" * 5000 + ";" + NOTICE, id="malformed-numeric-entity"),
        unicodedata.normalize("NFD", NOTICE),
        NOTICE.replace("AI 학습 및 활용", "ＡＩ&nbsp;학습\n및  활용"),
        NOTICE.replace("AI 학습 및 활용", "ai학습ㆍ활용"),
        NOTICE.replace("AI 학습 및 활용", "AI 학습·활\u200b용"),
        NOTICE.replace("AI", "<strong>A</strong>I").replace("금지", "금<br/>지"),
        "© 연합뉴스, 무단전재 및 재배포, 인공지능 학습 및 활용 금지",
        "© 연합뉴스, AI 학습 및 활용 금지",
    ],
)
def test_attributed_notice_also_survives_unknown_relay_and_wrong_language(notice):
    row = SimpleNamespace(source="relay", language="en", summary=notice)
    assert translation_restriction(row) == "yonhap_ai_use"
    assert row.summary == notice


@pytest.mark.parametrize("source", ["global_yna_kr_biz", "zhm_yna", "zhm_yna_en"])
def test_restriction_fragment_on_known_feed(source):
    row = SimpleNamespace(source=source, body="경제\n<AI 학습 및 활용 금지>")
    assert translation_restriction(row) == "yonhap_ai_use"


@pytest.mark.parametrize("notice", [NOTICE, html.escape(NOTICE)])
def test_real_rss_parser_with_literal_or_encoded_notice(notice):
    feed = (
        "<rss><channel><item><title>뉴스</title><link>https://example.org/1</link>"
        f"<description><![CDATA[취재 결과 7%.{notice}]]></description>"
        "</item></channel></rss>"
    )
    (item,) = parse_rss_items(feed, source="zhm_yna", market="us", language="ko")
    assert translation_restriction(item) == "yonhap_ai_use"
    assert notice in item.body_html


@pytest.mark.parametrize(
    ("source", "text"),
    [
        ("zhm_yna", None),
        ("global_yna_kr_biz", "연합뉴스 주가 2% 상승"),
        ("zhm_yna_en", "© Yonhap News Agency. All rights reserved."),
        ("zhm_yna", "<저작권자(c) 연합뉴스, 무단 전재-재배포 금지>"),
        ("zhm_yna", "AI 학습 및 활용 금지에 관한 논의"),
        ("zhm_yna", "연합뉴스 보도에 따르면 AI 학습 및 활용 금지는 없다"),
        ("other", "정부, AI 학습 및 활용 금지"),
        ("other", "연합뉴스 보도에 따르면 AI 학습 및 활용 금지는 없다"),
        ("other", "연합뉴스, AI 학습 및 활용 허용"),
    ],
)
def test_no_blanket_feed_language_or_keyword_block(source, text):
    assert translation_restriction(SimpleNamespace(source=source, body=text)) is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("<p>Source: ABC.</p><p>€1,235.00 +2.5%</p>", "Source: ABC.\n\n€1,235.00 +2.5%"),
        ("A<br />B<BR>C<br/>D", "A\nB\nC\nD"),
        ("<P>来自甲方\r\n−٣٫٥٪<br>金额 1 200</P>", "来自甲方\n−٣٫٥٪\n金额 1 200"),
        ("<p>© News 2026<br>All rights reserved</p>", "© News 2026\nAll rights reserved"),
        ("<p>Source: https://example.org/9</p>", "Source: https://example.org/9"),
    ],
)
def test_layout_only_is_lossless_and_idempotent(text, expected):
    assert normalize_translation_text(text) == expected
    assert normalize_translation_text(expected) == expected


@pytest.mark.parametrize(
    "text",
    [
        NOTICE,
        f"<p>7%</p>{NOTICE}",
        "8 < 10 and 9 > 4<br>Source.",
        "<p>12</p><p>34",
        "<p>1<p>2</p></p>",
        "<p>123</p>extra text",
        "<p lang='fr'>€1,200</p>",
        "3<br class='label'>4",
        '<p><a href="https://example.org/1">Source</a></p>',
        "<script>alert(2)</script><br>4%",
        "<p>10<b>0</b></p>",
        "<p>1<!-- 2 -->3</p>",
        "&lt;p&gt;7%&lt;/p&gt;",
        "&#60;br&#62;<br>7",
        '<code>print("A<br>B")</code>',
        'print("a<br>b")',
        "Use `<br>` in HTML",
        "~~~html\n<p>Source</p>\n~~~",
        "<p>\n    code<br>7</p>",
        "<p></p>",
        "3.0%\r\n\r\n4%",
        "",
    ],
)
def test_whole_field_unchanged_if_not_simply_layout(text):
    assert normalize_translation_text(text) == text


def test_no_promotion_of_source_summary_or_raw_html():
    from app.services.news.translation_service import translation_material

    row = SimpleNamespace(
        source="other",
        title="Outlook",
        summary="<p>Excerpt +7%</p>",
        body_html="<p>Different +9%</p>",
        body=None,
        full_content=None,
        ai_cleanup_status=None,
    )
    assert translation_restriction(row) is None
    tier, raw = translation_material(row, allow_summary=True)
    assert tier == "excerpt"
    assert normalize_translation_text(raw) == "Excerpt +7%"
    assert translation_material(row) == ("none", None)
    assert row.summary == "<p>Excerpt +7%</p>"
