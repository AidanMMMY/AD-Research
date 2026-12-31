"""In-memory controls. No SQL, network, credentials or model required."""

import pytest

from scripts.audit_atlas_network import classify, identity, summarize


def story(**change):
    return {
        "id": 1,
        "url": "https://one.test/a",
        "title": "Update",
        "source": "wire",
        "language": "en",
        **change,
    }


@pytest.mark.parametrize(
    "code, item, expected",
    [
        ("NVDA.US", story(title="GPU shortage"), ("title_only", "no_same_sentence")),
        ("NVDA.US", story(title="NVDA GPU"), ("title_only", "no_same_sentence")),
        (
            "NVDA.US",
            story(title="Nvidia posts results", body="GPU orders fell."),
            ("feed_text", "no_same_sentence"),
        ),
        ("NVDA.US", story(title="Nvidia GPU shortage"), ("title_only", "headline_lead")),
        (
            "NVDA.US",
            story(full_content="Nvidia GPU shipments", ai_cleanup_status="failed"),
            ("title_only", "no_same_sentence"),
        ),
        ("MSFT.US", story(body="Microsoft présente Azure"), ("feed_text", "reading_lead")),
        (
            "TSLA.US",
            story(language="fr", full_content="Tesla et ses véhicules"),
            ("full_field", "reading_lead"),
        ),
        (
            "TSLA.US",
            story(title="Tesla", full_content="Une filiale de Tesla produit des véhicules"),
            ("full_field", "affiliate_hold"),
        ),
        (
            "002594.SZ",
            story(title="比亚迪集团旗下企业发布汽车数据"),
            ("title_only", "affiliate_hold"),
        ),
        ("002594.SZ", story(title="比亚迪电子发布汽车电子业绩"), ("title_only", "affiliate_hold")),
        (
            "002594.SZ",
            story(title="比亚迪发布公告。某同行汽车销量下滑"),
            ("title_only", "no_same_sentence"),
        ),
        (
            "002594.SZ",
            story(title="比亚迪发布公告", body="比亚迪汽车销量公布"),
            ("feed_text", "reading_lead"),
        ),
        ("000333.SZ", story(title="美的电器新款智能家居"), ("title_only", "no_same_sentence")),
        (
            "000333.SZ",
            story(title="美的集团新款智能家居", full_content="美的集团新款智能家居"),
            ("title_only", "headline_lead"),
        ),
    ],
)
def test_leads(code, item, expected):
    assert classify(code, item) == expected


def test_ticker_identity_conflicts_and_business_mismatch():
    item = {"name": "Nvidia", "cik": "001", "products": ["图形处理器"], "fields": []}
    us = {"NVDA.US": item}
    assert identity("NVDA.US", "Nvidia", {}, us, {"NVDA": item})["cik"] == "001"
    assert identity("NVDA.US", "Nvidia", {}, us, {}) is None
    assert identity("NVDA.US", "Nvidia", {}, {**us, "NVDA.B.US": item}, {"NVDA": item}) is None
    assert identity("NVDA.US", "Nvidia Group", {}, us, {"NVDA": item}) is None
    assert (
        identity(
            "600276.SH", "恒瑞医药", {"600276.SH": {"name": "恒瑞医药", "title": "研发"}}, {}, {}
        )
        is None
    )


def test_shared_language_or_distinct_hosts_do_not_prove_independence():
    from urllib.parse import urlsplit

    def key(url):
        p = urlsplit(url)
        return p.hostname, None, p.path, (), p.fragment

    text = "same passage also quoted by another author. " * 5
    rows = [
        story(full_content=text),
        story(
            id=2,
            title="Other",
            url="https://two.test/b",
            source="wire2",
            full_content=text + " More",
        ),
        story(id=3, title="New", url="https://one.test/c", source="brand"),
        story(id=4, title="OTHER", url="https://four.test/d", source="four"),
        story(id=5, title="Not repeated", url="https://one.test/a?utm_source=test", source="five"),
    ]
    observed = summarize("NVDA.US", rows, key)
    assert [s["origin"] for s in observed] == [
        "channel_only",
        "shared_passage",
        "same_channel",
        "possible_copy",
        "possible_copy",
    ]
    assert observed[1]["shared_with"] == 1
    assert "passage also" not in str(observed)
