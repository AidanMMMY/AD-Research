"""Reproduce a dated publisher inventory from the official PDF. No network or article writes."""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

import fitz

from scripts.cn_party_catalog import catalog

URL = "https://www.cac.gov.cn/rootimages/uploadimg/1798662463266162/1798662463266162.pdf"
SHA = "21168a612d323fa7131b90b446045a9df50727c015932d8107d82b4fe9d5dab3"
EXPECTED = {
    "中央网站": 31,
    "中央新闻单位": 19,
    "中央报刊网站": 67,
    "机关群团报刊网站": 120,
    "其他报刊网站": 20,
    "中央政务": 90,
    "地方网站": 511,
    "地方新闻单位": 573,
    "省级政务": 31,
}


def registry(pdf):
    if hashlib.sha256(pdf).hexdigest() != SHA:
        raise ValueError("New version requires layout and row count review")
    with fitz.open(stream=pdf, filetype="pdf") as doc:
        tables = {i + 1: [t.extract() for t in p.find_tables().tables] for i, p in enumerate(doc)}
    rows = []
    parties = {(r["province"], r["paper"]): r for r in catalog()}

    def add(kind, name, page, province="", owner=""):
        row = {"name": name.replace("\n", ""), "kind": kind, "page": page}
        if province:
            row["province"] = province
        if owner:
            row["owner"] = owner.replace("\n", "")
        if kind == "地方新闻单位" and (province, name) in parties:
            item = parties[province, name]
            row["party"] = True
            row["review"] = item["status"]
            if item.get("article_url"):
                row["sample"] = item["article_url"]
        if name == "杭州日报" and province == "浙江":
            row.update(
                review="joined",
                sample="https://hzdaily.hangzhou.com.cn/hzrb/2027/01/01/article_detail_1_20270101A014.html",
            )
        rows.append(row)

    for line in tables[1][0]:
        for name in line[1::2]:
            if name:
                add("中央网站", name, 1)
    batches = [
        ("中央报刊网站", [(1, 1), (2, 0), (3, 0)]),
        ("机关群团报刊网站", [(3, 1), (4, 0), (5, 0)]),
        ("其他报刊网站", [(6, 0)]),
    ]
    for kind, locations in batches:
        owner = None
        for page, table in locations:
            for number, unit, publications in tables[page][table]:
                if number == "序号":
                    continue
                if unit:
                    owner = unit
                    if kind == "中央报刊网站":
                        add("中央新闻单位", unit, page)
                if publications:
                    if not owner:
                        raise ValueError("Missing sponsoring unit")
                    for name in publications.split("、"):
                        add(kind, name, page, owner=owner)
    for page in range(6, 10):
        for r in tables[page][-1]:
            if r[0] and r[0].isdecimal():
                add("中央政务", r[1], page)
    province = None
    for page in range(10, 29):
        for area, website, unit in tables[page][0]:
            if area == "省份":
                continue
            province = area or province
            if website:
                add("地方网站", website, page, province)
            if unit:
                add("地方新闻单位", unit, page, province)
    for page in (29, 30):
        for r in tables[page][0]:
            if r[0] and r[0] != "单位\n名称":
                add("省级政务", r[1].replace("\n", " / "), page, r[0])
    if (
        Counter(r["kind"] for r in rows) != EXPECTED
        or sum(bool(r.get("party")) for r in rows) != 30
    ):
        raise ValueError("Incomplete extraction or unmatched party paper")
    unmatched = parties.keys() - {(r.get("province"), r["name"]) for r in rows if r.get("party")}
    if unmatched != {("青海", "青海日报")}:
        raise ValueError("Review changed crosswalk")
    rows.append(
        {
            "name": "青海日报",
            "province": "青海",
            "party": True,
            "kind": "仅党报目录",
            "review": "directory_only",
        }
    )
    # Duplicate printed twice on page 23. Do not inflate the number of sites.
    dupes = [r for r in rows if r["name"] == "贺州新闻网" and r["page"] == 23]
    if len(dupes) != 2:
        raise ValueError("Unexpected duplicate count")
    rows.remove(dupes[0])
    dupes[1].update(review="duplicate", printed=2)
    central = {
        "人民日报": (
            "date_conflict",
            "https://paper.people.com.cn/rmrb/pc/content/202701/01/content_30201509.html",
        ),
        "光明日报": (
            "one_bounded_sample",
            "https://epaper.gmw.cn/gmrb/html/content/202701/01/content_34409.html",
        ),
        "中国能源报": (
            "mixed_date",
            "https://paper.people.com.cn/zgnyb/pc/content/202612/28/content_30201193.html",
        ),
        "中国城市报": (
            "mixed_date",
            "https://paper.people.com.cn/zgcsb/pc/content/202612/28/content_30200274.html",
        ),
    }
    for entry in rows:
        if entry["name"] in central:
            entry["review"], entry["sample"] = central[entry["name"]]
        if entry["name"] == "湖南日报":
            entry.update(
                review="one_bounded_sample",
                sample="https://epaper.voc.com.cn/hnrb/html/2026-12/31/content_1814741.htm?div=-1",
            )
        if entry["name"] == "宁波日报":
            entry.update(
                review="mixed_content",
                sample="https://daily.cnnb.com.cn/nbrb/html/2023-12/24/content_1385241.htm?div=-1",
            )
    rows.append(
        {
            "name": "萧山日报",
            "province": "浙江",
            "kind": "区县补充",
            "review": "one_bounded_sample",
            "sample": "https://xsrb.xsnet.cn/html/2026-02/25/content_79494_19318040.htm",
        }
    )
    rows.append(
        {
            "name": "桐庐县级样本",
            "province": "浙江",
            "kind": "区县补充",
            "review": "time_limited",
            "sample": "https://paperm.tlnews.com.cn/?aid=8288585&appkey=362&date=2024-04-15&page=1488267",
        }
    )
    return {
        "date": "2026-12-09",
        "pdf": URL,
        "sha256": SHA,
        "partyDirectory": catalog()[0]["source_url"],
        "entries": rows,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = registry(args.pdf.read_bytes())
    args.output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
