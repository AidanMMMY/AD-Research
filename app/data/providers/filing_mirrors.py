"""Chinese periodic filings. Validate identity, period and version before using a mirror."""

import re
from dataclasses import dataclass
from datetime import date
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from app.data.providers.disclosure_http import SourceError, fetch
from app.services.filing_changes import title_year

PERIODS = {
    "annual": (4, "ndbg", "年度"),
    "semi": (2, "zqbg", "半年度"),
    "q1": (1, "yjdbg", "第一季度"),
    "q3": (3, "sjdbg", "第三季度"),
}
EAST = "https://np-anotice-stock.eastmoney.com/api/security/ann"
SINA = "https://vip.stock.finance.sina.com.cn"
HEADERS = {"User-Agent": "AlloyResearch/1.0 (+https://www.alloyresearch.net)"}
SYMBOL = re.compile(r"(?:(?:60|68)\d{4}\.SH|(?:00|30)\d{4}\.SZ)")


@dataclass(frozen=True)
class Filing:
    code: str
    year: int
    period: str
    title: str
    published: date
    source: str
    reference: str
    url: str
    revised: bool = False

    @property
    def ident(self):
        return f"{self.source}-{self.reference}"


def classify(title):
    for period in PERIODS:
        year = title_year(title, period)
        if year:
            return year, period, bool(re.search("修订|更正|更新|修正|补充", title))
    return None


def get(source, url, *, pdf=False, params=None):
    r = fetch(
        source,
        requests.get,
        url,
        params=params,
        headers=HEADERS,
        timeout=(5, 18),
        limit=32 * 1024 * 1024 if pdf else 3 * 1024 * 1024,
    )
    return r.content


def east_pages(start, end, code=None):
    """Exhaust a bounded date window. Never interpret a truncated list as complete."""
    expected = None
    seen = set()
    for page in range(1, 81):
        params = {
            "sr": -1,
            "page_size": 100,
            "page_index": page,
            "ann_type": "A",
            "client_source": "web",
            "f_node": 1,
            "s_node": 0,
            "begin_time": start.isoformat(),
            "end_time": end.isoformat(),
        }
        if code:
            params["stock_list"] = code[:6]
        import json

        data = json.loads(get("eastmoney", EAST, params=params))["data"]
        count = int(data["total_hits"])
        if expected is None:
            expected = count
        items = data["list"]
        if not isinstance(items, list) or expected != count or count < 0:
            raise SourceError("inconsistent catalogue")
        rows = []
        for item in items:
            ref = item["art_code"]
            if ref in seen or not re.fullmatch("AN[0-9]{12,21}", ref):
                raise SourceError("invalid or repeated filing id")
            seen.add(ref)
            title = item["title"].strip()
            kind = classify(title)
            if not kind or len(title) > 512:
                continue
            year, period, revised = kind
            day = date.fromisoformat(item["notice_date"][:10])
            if not start <= day <= end:
                raise SourceError("unexpected disclosure date")
            if len(item["codes"]) != 1:
                continue
            base = item["codes"][0]["stock_code"]
            sym = base + (".SH" if base.startswith("6") else ".SZ")
            if not SYMBOL.fullmatch(sym) or (code and code != sym):
                continue
            url = f"https://pdf.dfcfw.com/pdf/H2_{ref}_1.pdf"
            rows.append(Filing(sym, year, period, title, day, "eastmoney", ref, url, revised))
        yield rows
        if len(seen) == expected:
            return
        if not items or len(seen) > expected:
            break
    raise SourceError("incomplete Eastmoney catalogue")


def sina_pdf(code, year, period, start, end):
    if not SYMBOL.fullmatch(code):
        raise ValueError("unsupported symbol")
    base = code[:6]
    url = f"{SINA}/corp/go.php/vCB_AllBulletin/stockid/{base}.phtml?ftype={PERIODS[period][1]}"

    def page(link):
        return BeautifulSoup(get("sina", link).decode("gb18030", "replace"), "html.parser")

    listing = page(url)
    matches = {}
    identified = 0
    for a in listing.select('a[href*="vCB_AllBulletinDetail.php"]'):
        hit = re.search(r"[?&]id=([0-9]{5,14})(?:&|$)", a["href"])
        if not hit:
            continue
        identified += 1
        title = a.get_text(strip=True)
        if classify(title) == (year, period, False):
            matches[hit[1]] = title
    if not identified:
        raise SourceError("unrecognized Sina directory")
    if not matches:
        return None
    if len(matches) != 1:
        raise SourceError("ambiguous Sina version")
    ref, title = next(iter(matches.items()))
    link = f"{SINA}/corp/view/vCB_AllBulletinDetail.php?id={ref}&stockid={base}"
    soup = page(link)
    stamp = re.search(r"公告日期[:：]\s*(\d{4}-\d\d-\d\d)", "".join(soup.stripped_strings))
    if not stamp:
        raise SourceError("missing disclosure date")
    day = date.fromisoformat(stamp[1])
    if not start <= day <= end:
        return None
    links = [urljoin(link, a["href"]) for a in soup.select("a[href]") if "下载公告" in a.get_text()]
    board = "SH" if code.endswith(".SH") else "SZ"
    if len(links) != 1 or not re.fullmatch(
        rf"https?://file\.finance\.sina\.com\.cn/[0-9.:]+/MRGG/CNSE{board}_STOCK/{day:%Y}/{day:%Y-%m}/{day}/{ref}\.PDF",
        links[0],
        re.I,
    ):
        raise SourceError("unexpected Sina attachment")
    return Filing(
        code, year, period, title, day, "sina", ref, links[0].replace("http://", "https://", 1)
    )


def verified_pdf(filing, content):
    import pymupdf

    if not content.startswith(b"%PDF-") or b"%%EOF" not in content[-1024:]:
        raise ValueError("not a complete PDF")
    try:
        with pymupdf.open(stream=content, filetype="pdf") as doc:
            if doc.needs_pass or doc.is_repaired or not 1 <= len(doc) <= 600:
                raise ValueError("unsupported PDF")
            pages = []
            length = 0
            for page in doc:
                text = page.get_text()
                length += len(text)
                if length > 2_000_000:
                    raise ValueError("excessive text")
                pages.append(text)
    except Exception as exc:
        raise ValueError("cannot parse PDF") from exc
    body = "\n".join(pages).strip()
    cover = re.sub(r"\s", "", body[:1400])
    period = PERIODS[filing.period][2]
    label = rf"{filing.year}年{period}报告"
    if (
        filing.revised
        or len(body) < 1000
        or not re.search(label, cover)
        or re.search(label + r"(?:摘要|[（(]?(?:修订|更正|更新|英文|修正|补充))", cover)
        or not re.search(rf"(?<!\d){filing.code[:6]}(?!\d)", cover)
    ):
        raise ValueError("PDF and catalogue do not agree")
    return body
