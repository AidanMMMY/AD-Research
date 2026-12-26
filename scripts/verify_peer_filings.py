"""Rebuild the reviewed pilot from three already-held public annual reports, offline only."""

import argparse
import hashlib
import json
import re
from pathlib import Path

import pymupdf

# CNINFO announcement, symbol, issuer, disclosure day, exact table header and row pages.
SAMPLES = [
    (
        "1225259544",
        "600779.SH",
        "水井坊",
        "2026-04-30",
        [(78, 78), (78, 79), (82, 82), (74, 74), (82, 83)],
    ),
    (
        "1225245218",
        "603369.SH",
        "今世缘",
        "2026-04-29",
        [(60, 60), (60, 61), (63, 63), (55, 56), (63, 63)],
    ),
    (
        "1225145285",
        "603589.SH",
        "口子窖",
        "2026-04-23",
        [(77, 77), (77, 78), (80, 81), (72, 73), (80, 81)],
    ),
]
FIELDS = [
    ("sales", "合并利润表", "其中：营业收入"),
    ("profit", "合并利润表", "归属于母公司股东的净利润"),
    ("operating", "合并现金流量表", "经营活动产生的现金流量净额"),
    ("stock", "合并资产负债表", "存货"),
    ("investment", "合并现金流量表", "购建固定资产、无形资产和其他长期资产支付的现金"),
]
MONEY = r"-?[1-9]\d{0,2}(?:,\d{3})+\.\d{2}"


def extract(header, body, table, label, same_page):
    """Recognize only the reviewed layout, with two left-to-right amount columns."""
    heading = re.sub(r"\s", "", header)
    dates = "2025年12月31日2024年12月31日" if table == "合并资产负债表" else "2025年度2024年度"
    if heading.count(table) != 1:
        raise ValueError(table)
    block = heading.split(table)[1]
    if not re.match(r".{0,55}单位：元币种：人民币项目附注" + dates, block):
        raise ValueError("scope, dates or unit")
    lines = [re.sub(r"\s", "", line) for line in body.splitlines() if line.strip()]
    hits = []
    for i, line in enumerate(lines):
        if re.fullmatch(MONEY, line) and i + 1 < len(lines) and re.fullmatch(MONEY, lines[i + 1]):
            context = "".join(lines[max(i - 4, 0) : i])
            if re.search(re.escape(label) + r"(?:七、\d+|（净亏损以“-”号填列）)?$", context):
                before = "".join(lines[:i])
                if same_page:
                    if table not in before:
                        continue
                    before = before.split(table)[-1]
                if re.search(
                    "母公司(?:资产负债表|利润表|现金流量表)|合并(?:资产负债表|利润表|现金流量表)",
                    before,
                ):
                    raise ValueError("scope changed")
                hits.append([v.replace(",", "") for v in lines[i : i + 2]])
    if len(hits) != 1:
        raise ValueError(label)
    return hits[0]


def inspect(path, aid, symbol, name, date, layout):
    raw = path.read_bytes()
    with pymupdf.open(stream=raw, filetype="pdf") as doc:
        pages = [p.get_text() for p in doc]
        cover = re.sub(r"\s", "", pages[0])
        if (
            doc.is_repaired
            or not all(p.strip() for p in pages)
            or not all(x in cover for x in (name, symbol[:6], "2025年年度报告"))
            or re.search("更正|修订|摘要|英文版", cover)
        ):
            raise ValueError("ineligible edition")
    cells = {}
    for (key, table, label), (header, page) in zip(FIELDS, layout, strict=True):
        current, prior = extract(pages[header - 1], pages[page - 1], table, label, header == page)
        cells[key] = {
            "table": table,
            "label": label,
            "header": header,
            "page": page,
            "current": current,
            "prior": prior,
        }
    return {
        "announcement": aid,
        "symbol": symbol,
        "name": name,
        "date": date,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "size": len(raw),
        "pages": len(pages),
        "cells": cells,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path, nargs=3, help="水井坊 今世缘 口子窖")
    samples = [inspect(path, *s) for path, s in zip(parser.parse_args().pdf, SAMPLES, strict=True)]
    print(json.dumps(samples, ensure_ascii=False, indent=2))
