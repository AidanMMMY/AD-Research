"""Deterministic public morning brief. No user material or model calls."""

import math
import re
from datetime import UTC, datetime

from app.services.digest.context import DigestContext
from app.services.digest.generator import DigestResult

EDITION = "public_data_brief"


def _text(value) -> str:
    # Values can include untrusted external headlines. Keep them on one line.
    raw = " ".join(str(value if value is not None else "").split())[:160]
    return re.sub(r"([\\`*_{}\[\]()<>#!|~])", r"\\\1", raw) or "—"


def _number(value, scale=1, unit=""):
    try:
        val = float(value) / scale
    except (TypeError, ValueError, OverflowError):
        return None
    return f"{val:,.2f}{unit}" if math.isfinite(val) else None


def build_brief(ctx: DigestContext) -> DigestResult:
    sections, blocks = [], []

    def add(key, title, lines):
        if not lines or key in ctx.degraded:
            return
        body = "\n".join("- " + line for line in lines[:8])
        blocks.append(f"## {title}\n\n{body}")
        sections.append({"key": key, "title": title, "chars": len(body), "status": "success"})

    macro = []
    for row in (ctx.macro or {}).get("items", []):
        if row.get("value") is not None and row.get("period"):
            macro.append(
                f"{_text(row.get('name_zh') or row.get('code'))} · {_text(row.get('region'))}"
                f" · {_text(row['value'])}{_text(row['unit']) if row.get('unit') else ''}"
                f" · {_text(row['period'])}"
            )
    add("macro", "宏观指标与报告期", macro)

    sectors = ctx.sector or {}
    lines = []
    for row in sectors.get("sectors", []):
        change = _number(row.get("return_1m"), unit="%")
        if change and row.get("sector") and sectors.get("trade_date"):
            lines.append(f"{_text(row['sector'])} · {change} · {_text(sectors['trade_date'])}")
    add("sector", "板块近一月回报", lines)

    market = (ctx.fund_flow or {}).get("market") or {}
    net = _number(market.get("total_main_net_inflow"), scale=1e8, unit=" 亿元")
    if net and market.get("trade_date"):
        add("fund_flow", "沪深主力净流入", [f"{net} · {_text(market['trade_date'])}"])

    scores = []
    for key, name in (("cn_a", "A 股"), ("us", "美股")):
        for row in (ctx.scores or {}).get(key, [])[:4]:
            score = _number(row.get("composite_score"), unit=" 分")
            if score and row.get("etf_code") and row.get("trade_date"):
                scores.append(
                    f"{name} · {_text(row['etf_code'])} {_text(row.get('etf_name'))}"
                    f" · {score} · {_text(row['trade_date'])}"
                )
    add("scores", "平台综合评分样本", scores)

    headlines = []
    for bucket in (ctx.news or {}).get("buckets", {}).values():
        for row in bucket:
            title = row.get("title_zh") or row.get("title")
            published = row.get("published_at")
            if title and isinstance(published, datetime) and row.get("source"):
                if published.tzinfo is None:
                    published = published.replace(tzinfo=UTC)
                if ctx.window_start <= published < ctx.window_end:
                    when = published.astimezone(ctx.window_end.tzinfo)
                    headlines.append(
                        f"{when:%m-%d %H:%M} · {_text(row['source'])} · {_text(title)}"
                    )
    add("news", "已评级资讯", headlines)

    research = [
        f"{_text(row['publish_date'])} · {_text(row['org_name'])} · {_text(row['title'])}"
        for row in (ctx.sellside or [])
        if row.get("publish_date") and row.get("org_name") and row.get("title")
    ]
    add("sellside", "机构研报目录", research)
    if not blocks:
        raise ValueError("No dated public observations available")
    return DigestResult(
        title=f"{ctx.report_date:%m 月 %d 日} · 市场数据晨报",
        content_md="\n\n".join(blocks),
        summary_md=f"收录 {len(blocks)} 组公开数据。资讯窗口截至北京时间 "
        f"{ctx.window_end:%m 月 %d 日 %H:%M}，行情、指标与研报以各项标注日期为准。",
        sections=sections,
        status="partial",
    )
