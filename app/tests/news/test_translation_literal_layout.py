"""Only wrapper layout may change. All fixtures are synthetic and offline."""

import pytest

from app.services.news import batch_translation as bt
from app.services.news.translation_numbers import equivalent, exact_spacing, literal_layout


def check(raw, answer):
    marked = bt._protect({"b": raw})["b"]
    return literal_layout(raw, marked, answer, "en", bt._rejection)


@pytest.mark.parametrize(
    ("raw", "answer"),
    [
        ("Event 2026-12-31", "活动日期⟦2026年12月31日⟧"),
        ("Event 2024-02-29", "活动日期⟦2024⟧年⟦02⟧月⟦29⟧日"),
        ("Event 2026-12-31 at 09:30", "活动日期⟦2026年12月31日⟧，时间⟦09:30⟧"),
        ("Event 2026-12-31 09:30", "活动日期⟦2026-12-31 09:30⟧"),
        ("Time 09:03:12", "时间⟦09：03：12⟧"),
        ("Time 09:30", "时间⟦09⟧：⟦30⟧"),
        ("Interval 09:30–11:00", "时段⟦09:30–11:00⟧"),
        ("Price $1,200.50", "价格⟦$⟧⟦1,200.50⟧"),
        ("Price US$1,200", "价格⟦US$1,200⟧"),
        ("Price USD 1,200", "价格 ⟦USD 1,200⟧"),
        ("Price $5–$7", "价格⟦$5–$7⟧"),
        ("Price $5-$7", "价格⟦$5-$7⟧"),
        ("Range 10 - 20", "区间⟦10 - 20⟧"),
        ("Change +3.5%–+5.5%", "变动⟦+3.5%–+5.5%⟧"),
        ("Price £5, bid £5", "价格⟦£⟧⟦5⟧，报价⟦£5⟧"),
        ("Price €5\n\nEvent 09:30", "价格⟦€⟧⟦5⟧\n时间⟦09：30⟧"),
    ],
)
def test_recovers_previously_rejected_layout_without_rewriting_values(raw, answer):
    marked = bt._protect({"b": raw})["b"]
    assert bt._unprotect(marked, answer) is None
    assert equivalent(raw, answer, "en", bt._rejection) is None
    assert exact_spacing(raw, marked, answer, "en", bt._rejection) is None
    clean = answer.replace("⟦", "").replace("⟧", "")
    assert check(raw, answer) == (clean, "layout")
    assert bt.valid(raw, clean)


@pytest.mark.parametrize(
    ("raw", "answer"),
    [
        ("Time 09:30", "时间⟦09：03⟧"),
        ("Time 09:30", "时间⟦9：30⟧"),
        ("Time 09:30", "时间⟦09–30⟧"),
        ("Time 09:30", "时间⟦09⟧，⟦30⟧"),
        ("Time 09:30", "时间下午⟦09：30⟧"),
        ("Time 09:30 PM", "时间⟦09：30⟧"),
        ("Event 2026-12-31", "活动日期⟦2026年11月31日⟧"),
        ("Trading halted 2026-12-31", "⟦2026年12月31日⟧"),
        ("Event 2026-12-31", "活动日期⟦2026⟧年⟦12⟧月"),
        ("Event 2026-12-31", "活动日期⟦2026⟧年⟦12⟧月31日"),
        ("Event 2027-02-29", "活动日期⟦2027年02月29日⟧"),
        ("Event 12026-12-31", "活动日期⟦12026⟧年⟦12⟧月⟦31⟧日"),
        ("Event 2026-01-02", "活动日期⟦2026年02月01日⟧"),
        ("Event 2026/01/02", "活动日期⟦2026年01月02日⟧"),
        ("Event 01/02/2026", "活动日期⟦2026年01月02日⟧"),
        ("Range 5–7", "区间⟦7–5⟧"),
        ("Range 5–7", "区间⟦5⟧、⟦7⟧"),
        ("Range 5 and 7", "区间⟦5–7⟧"),
        ("Change +3%–+5%", "变动⟦+3%–-5%⟧"),
        ("Change +3%–+5%", "变动⟦+3%–+5‰⟧"),
        ("Change +3%–+5%", "变动⟦+3–+5%⟧"),
        ("Change +3%–+5%", "下降⟦+3%–+5%⟧"),
        ("Price US$1,200", "价格⟦HK$1,200⟧"),
        ("Price US$1,200", "价格⟦$⟧⟦1,200⟧"),
        ("Price $1,200", "价格⟦US$1,200⟧"),
        ("Price $1,200", "价格A⟦$⟧⟦1,200⟧"),
        ("Price $1,200", "价格⟦$⟧⟦1200⟧"),
        ("Price $1,200", "价格⟦$⟧⟦1⟧,⟦200⟧"),
        ("Price $1,200.50", "价格⟦$⟧⟦1,200.5⟧"),
        ("Price $1,200.50", "价格⟦$⟧⟦1,200⟧.⟦50⟧"),
        ("Price $1,200.50", "价格⟦$⟧⟦1,200.⟧⟦50⟧"),
        ("Price $1,200.50", "价格⟦$⟧⟦1,200.05⟧"),
        ("Price $120", "价格⟦$⟧⟦1⟧⟦20⟧"),
        ("Price $5–$7", "价格⟦$5–7⟧"),
        ("Price $5–$7", "价格⟦$5–€7⟧"),
        ("Price $5–€7", "价格⟦€5–$7⟧"),
        ("Price $5, bid $5", "价格⟦$⟧⟦5⟧"),
        ("Price $5, bid $7", "价格⟦$⟧⟦7⟧，报价⟦$5⟧"),
        ("Price $5, bid $7", "价格⟦$⟧⟦5⟧，报价$7"),
        ("Price $5\nBid $7", "价格⟦$⟧⟦5⟧，报价⟦$7⟧"),
        ("Price $5\nBid $7", "价格\n报价⟦$⟧⟦5⟧，⟦$7⟧"),
        ("Price $5\nBid $7", "Price ⟦$⟧⟦5⟧\n报价⟦$7⟧"),
        ("Price $5 million", "价格⟦$⟧⟦5⟧"),
        ("Price $5 billion", "价格⟦$⟧⟦5⟧百万美元"),
        ("Price $5M", "价格⟦$⟧⟦5⟧"),
        ("Price -$5", "价格⟦$⟧⟦5⟧"),
        ("Price $5", "价格⟦$⟧⟦-5⟧"),
        ("Price $.5", "价格⟦$⟧⟦5⟧"),
    ],
)
def test_changed_or_ambiguous_number_fails_closed(raw, answer):
    assert check(raw, answer) is None


@pytest.mark.parametrize(
    "bad",
    [
        "价格⟦$⟧⟦5⟧⟦$5⟧",
        "价格⟦$⟧⟦5⟧，增加三次",
        "价格⟦$⟧⟦5⟧，另有۲人",
        "价格⟦$⟧⟦5⟧，另有①人",
        "价格⟦$⟧⟦5⟧万",
        "价格⟦$⟧⟦5⟧港币",
        "价格⟦$⟧⟦5⟧M",
        "价格⟦$⟧⟦5⟧％",
        "价格⟦$⟧⟦5⟧‰",
        "价格⟦$⟧⟦5⟧±",
        "价格⟦$⟧⟦5⟧以下",
        "价格⟦$⟧⟦5⟧左右",
        "价格（⟦$⟧⟦5⟧）",
        "价格⟦$⟧\u200b⟦5⟧",
        "价格⟦$\n⟧⟦5⟧",
        "价格⟦$⟧⟦5",
        "价格⟦$⟧⟦5⟧⟧",
        "价格⟦$⟦5⟧⟧",
        "价格⟦$⟧⟦5⟧⟦⟧",
        "⟦价格$5⟧",
        "价格⟦$⟧⟦5⟧<b>广告</b>",
        "价格⟦$⟧⟦5⟧ https://example.org",
        "Price ⟦$⟧⟦5⟧",
        5,
        None,
    ],
)
def test_wrapper_damage_scope_change_or_other_veto_is_final(bad):
    assert check("Price $5", bad) is None


@pytest.mark.parametrize("marked", [None, "Price $5", "Price ⟦$6⟧", "Price $⟦5⟧", "⟦$5⟧"])
def test_no_proof_without_exact_submitted_material(marked):
    assert literal_layout("Price $5", marked, "价格⟦$⟧⟦5⟧", "en", bt._rejection) is None
