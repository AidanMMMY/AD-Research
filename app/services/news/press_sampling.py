"""Small public-source checks. Newspaper bodies never cross the sampling boundary."""

import hashlib
import re
import time
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup

from app.services.news.acceptance import CONTINUATION, invalid_text
from app.services.news.rss_backoff import defer

UA = "AlloyResearch-SourceReview/1.0 (+https://www.alloyresearch.net)"
# Fixed newspaper, root, index segment, story segment, story filename. Never follow scripts.
NATIONAL = {"人民日报", "光明日报"}
LEGACY = {"湖南日报": "node_201.htm", "浙江日报": "node_18.htm"}
PAPERS = {
    "江西日报": ("https://epaper.jxxw.com.cn/html/", "", "", "content_"),
    "内蒙古日报": ("https://szb.northnews.cn/nmgrb/html/", "", "", "content_"),
    "人民日报": ("https://paper.people.com.cn/rmrb/pc/", "layout", "content", "content_"),
    "光明日报": ("https://epaper.gmw.cn/gmrb/html/", "layout", "content", "content_"),
    "湖南日报": ("https://epaper.voc.com.cn/hnrb/html/", "", "", "content_"),
    "浙江日报": ("https://zjrb.zjol.com.cn/html/", "", "", "content_"),
    "湖北日报": ("https://epaper.hubeidaily.net/pc/", "column", "content", "content_"),
    "安徽日报": ("https://szb.ahnews.com.cn/ahrb/", "layout", "content", "c"),
    "辽宁日报": ("https://epaper.lnd.com.cn/lnrbepaper/pc/", "layout", "con", "content_"),
    "贵州日报": ("https://szb.eyesnews.cn/pad/", "layout", "cont", "content_"),
    "天津日报": ("https://epaper.tianjinwe.com/tjrb/html/", "", "", "content_"),
    "海南日报": ("https://news.hndaily.cn/html/", "", "", "content_"),
}


class Hold(Exception):
    """Only controlled codes, never response bodies."""


def require(ok, reason):
    if not ok:
        raise Hold(reason)


def compact(text):
    return re.sub(r"[\s\u200b\ufeff]+", "", text)


class PublicReader:
    """Bounded, single-origin reads. No redirect, JS, authentication or retries."""

    def __init__(self, origin, state=None):
        self.host = urlsplit(origin).netloc
        self.state = state
        self.key = "news:discovery:v1:host:" + self.host
        self.last = 0
        self.rules = None

    def _request(self, url):
        return requests.get(
            url, timeout=(7, 9), headers={"User-Agent": UA}, stream=True, allow_redirects=False
        )

    def _get(self, url, policy=False):
        time.sleep(max(0, self.last + 5 - time.monotonic()))
        if self.state is not None and self.state.exists(self.key):
            raise Hold("cooldown")
        started = time.monotonic()
        try:
            with self._request(url) as res:
                if policy and res.status_code == 404:
                    return b""
                if res.status_code in (401, 403, 429, 451, 503) or "Retry-After" in res.headers:
                    if self.state is not None:
                        defer(self.state, self.key, res)
                    raise Hold("access")
                require(res.status_code == 200, "http_error")
                require("Content-Range" not in res.headers, "incomplete")
                if policy:
                    require("html" not in res.headers.get("Content-Type", "").lower(), "policy")
                else:
                    require(not res.headers.get("X-Robots-Tag"), "policy")
                buf = bytearray()
                for chunk in res.iter_content(16384):
                    buf.extend(chunk)
                    require(len(buf) <= (256000 if policy else 1500000), "oversize")
                    require(time.monotonic() - started < 18, "timeout")
                require(buf, "empty")
                return bytes(buf)
        except requests.RequestException as exc:
            raise Hold("network") from exc
        finally:
            self.last = time.monotonic()

    def __call__(self, url):
        require(url.startswith(f"https://{self.host}/"), "off_site")
        if self.rules is None:
            raw = self._get(f"https://{self.host}/robots.txt", True)
            self.rules = RobotFileParser()
            self.rules.parse(raw.decode("utf-8-sig", errors="replace").splitlines())
            require(
                not self.rules.request_rate(UA) and (self.rules.crawl_delay(UA) or 0) <= 5, "policy"
            )
        require(self.rules.can_fetch(UA, url), "policy")
        return self._get(url)


def document(raw):
    doc = BeautifulSoup(raw.decode("utf-8-sig", errors="replace"), "html.parser")
    require(doc.title and not doc.select("base"), "template")
    for tag in doc.select("meta[name=robots i]"):
        require(tag.get("content", "").strip().lower() == "all", "policy")
    require(
        not re.search(
            r"�|付费阅读|登录后阅读|会员专享|禁止抓取|超出浏览|不在可供浏览",
            doc.get_text(strip=True),
        ),
        "access",
    )
    return doc


def _paragraphs(name, body, raw):
    """Accept implied paragraph endings only if both trees give exactly the same text."""
    byline = ""
    if name in {"江西日报", "内蒙古日报"}:
        roots = BeautifulSoup(raw.decode("utf-8-sig", errors="replace"), "lxml").select(
            "founder-content"
        )
        require(len(roots) == 1, "template")
        parsed = roots[0]
        require(not parsed.select("p p, img,video,table,iframe,script,style,[hidden]"), "mixed")
        require(compact(parsed.get_text()) == compact(body.get_text()), "template")
        if name == "内蒙古日报" and compact(parsed.get_text()).startswith("本报评论员"):
            # The credit must be a separate text node before the first paragraph.
            first = next((x for x in parsed.children if compact(x.get_text())), None)
            if isinstance(first, str) and compact(first) == "本报评论员":
                byline = "本报评论员"
        body = parsed
    paragraphs = [p.get_text(strip=True) for p in body.select("p") if p.get_text(strip=True)]
    text = "".join(paragraphs)
    require(len(paragraphs) >= 2 and 240 <= len(text) < 30000, "thin")
    require(compact(byline + text) == compact(body.get_text()), "unmatched_text")
    return paragraphs, text, byline


def sample(name, issue, read=None, offset=0):
    """One first-page story per issue. Only keep location and audit measurements."""
    root, section, story, prefix = PAPERS[name]
    read = read or PublicReader(root)
    folder = issue.strftime("%Y%m/%d/" if section else "%Y-%m/%d/")
    front = root + (
        section + "/" + folder + "node_01.html"
        if section
        else folder + LEGACY.get(name, "node_1.htm?v=1")
    )
    path = root + (story + "/" if story else "") + folder + prefix
    pattern = re.escape(path) + (r"[0-9]+\.html" if section else r"[0-9]+_[0-9]+\.htm")
    if name in LEGACY:
        pattern = re.escape(path) + r"[0-9]+\.htm\?div=-1"
    result = {"issue": issue.isoformat(), "front": front}
    try:
        index = document(read(front))
        require(name in index.title.get_text(), "masthead")
        links = {}
        for anchor in index.select("a[href]"):
            if not re.fullmatch(r"[a-zA-Z0-9_./?=-]+", anchor["href"]):
                continue
            url = urljoin(front, anchor["href"])
            heading = compact(anchor.get_text())
            if re.fullmatch(pattern, url) and heading:
                links.setdefault(url, set()).add(heading)
        result["links"] = len(links)
        require(links, "no_stories")
        require(offset < len(links), "no_stories")
        url = list(links)[((issue.toordinal() + offset) % len(links))]
        result["url"] = url
        require(len(links[url]) == 1, "ambiguous")
        title = next(iter(links[url]))
        raw = read(url)
        doc = document(raw)
        require(len(title) >= 4 and title in compact(doc.get_text()), "title")
        require(name in doc.get_text(), "masthead")
        if name in NATIONAL:
            from scripts.cn_press_national import check

            audit = check(url, raw)
            require(audit["status"] == "text_candidate", audit["reason"])
            require(audit["page"].lstrip("0") == "1", "issue")
            require(not audit["meta_conflict"], "date_conflict")
            return {
                **result,
                "state": "bounded",
                "chars": audit["chars"],
                "paragraphs": audit["paragraphs"],
                "digest": audit["text_sha256"],
                "wire": audit["xinhua_wire"],
            }
        dates = re.findall(r"(20\d{2})年(\d{1,2})月(\d{1,2})日", compact(index.get_text()))
        require(
            any(tuple(map(int, d)) == (issue.year, issue.month, issue.day) for d in dates), "issue"
        )
        if name in LEGACY:
            require(doc.find("a", href=LEGACY[name]), "issue")
        roots = doc.select(
            "#ozoom"
            if name == "湖南日报"
            else (
                "#ozoom.main-article-con > founder-content"
                if name == "浙江日报"
                else "founder-content"
            )
        )
        require(len(roots) == 1, "template")
        body = roots[0]
        require(not body.select("img,video,table,iframe,script,style,[hidden]"), "mixed")
        require(
            not any(
                node.has_attr("hidden")
                or node.get("aria-hidden") == "true"
                or re.search(
                    r"display\s*:\s*none|visibility\s*:\s*hidden|opacity\s*:\s*0(?:;|$)|line-clamp",
                    node.get("style", ""),
                    re.I,
                )
                for node in [*body.parents, body, *body.find_all(True)]
            ),
            "visibility",
        )
        paragraphs, text, byline = _paragraphs(name, body, raw)
        if byline:
            result["credit"] = byline
        require(
            not invalid_text(text)
            and not re.search(CONTINUATION + "|未完待续|下续|续见|转第|下接|另见第|展开全文", text),
            "continuation",
        )
        require(re.search(r"[。！？][”’）】]*$", text), "ending")
        result.update(
            state="bounded",
            chars=len(text),
            paragraphs=len(paragraphs),
            digest=hashlib.sha256(compact(text).encode()).hexdigest(),
        )
    except Hold as exc:
        result["state"] = str(exc)
    return result
