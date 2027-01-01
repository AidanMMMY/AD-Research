"""First-pass validation of reviewed directory URLs. Never write news or follow redirects."""

import hashlib
import ipaddress
import json
import re
import socket
import time
from datetime import UTC, date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import requests
import urllib3
from sqlalchemy import select

from app.models.etl import ETLLog
from app.services.news.acceptance import CONTINUATION, invalid_text
from app.services.news.press_sampling import UA, Hold, PublicReader, compact, document, require

JOB = "news_press_intake"
BATCH = 8
WORKERS = 4
HOST = re.compile(r"(?:[a-z0-9][a-z0-9-]{0,62}\.)+(?:cn|com|org|net|tv)")
PATH = re.compile(r"/[a-zA-Z0-9_.\-/]{0,250}")
DATE = re.compile(r"(?<!\d)(20\d\d)[-/]?(\d\d)[-/]?(\d\d)(?!\d)")


@lru_cache(maxsize=1)
def targets():
    raw = json.loads(Path(__file__).with_name("press_targets.json").read_text(encoding="utf-8"))
    return {name: (front, raw["sources"][ref]) for name, (front, ref) in raw["targets"].items()}


def receipts(db, now):
    # One read for the entire directory. Limit by time, not a fixed batch count.
    rows = db.execute(
        select(ETLLog.end_time, ETLLog.extra_data)
        .where(ETLLog.job_name == JOB, ETLLog.end_time >= now - timedelta(days=8))
        .order_by(ETLLog.end_time.desc(), ETLLog.id.desc())
    )
    latest = {}
    samples = {}
    for end, data in rows:
        stamp = end if end.tzinfo else end.replace(tzinfo=UTC)
        for name, check in (data or {}).get("press", {}).items():
            if name in targets() and check.get("front") == targets()[name][0]:
                latest.setdefault(name, {**check, "checked_at": stamp.isoformat()})
                if (
                    check.get("state") == "text_candidate"
                    and check.get("digest")
                    and check.get("article_date")
                ):
                    by_digest = samples.setdefault(name, {})
                    day = check["article_date"]
                    by_digest[check["digest"]] = min(day, by_digest.get(check["digest"], day))
    for name, item in latest.items():
        item["distinct_days"] = len(set(samples.get(name, {}).values()))
    return latest


def pending(latest, now, limit=BATCH):
    queue = []
    for name in targets():
        receipt = latest.get(name)
        if not receipt:
            queue.append((0, name))
            continue
        state = receipt["state"]
        hours = (
            168
            if state in {"access", "policy", "cooldown", "unsafe"}
            else (24 if state in {"text_candidate", "thin", "mixed", "continuation"} else 72)
        )
        due = datetime.fromisoformat(receipt["checked_at"]) + timedelta(hours=hours)
        if due <= now:
            queue.append((due.timestamp(), name))
    return [name for _, name in sorted(queue, key=lambda v: v[0])[:limit]]


class DirectoryReader(PublicReader):
    """Pin a public IP for the whole check. Keep the hostname for TLS and Host."""

    address = None

    def _request(self, url):
        u = urlsplit(url)
        require(
            u.scheme == "https"
            and u.netloc == self.host
            and HOST.fullmatch(u.netloc)
            and PATH.fullmatch(u.path)
            and not u.query
            and not u.fragment,
            "unsafe",
        )
        if self.address is None:
            try:
                addresses = socket.getaddrinfo(self.host, 443, socket.AF_INET, socket.SOCK_STREAM)
            except OSError as exc:
                raise Hold("network") from exc
            ips = [ipaddress.ip_address(r[4][0]) for r in addresses]
            require(ips and all(ip.is_global and not ip.is_multicast for ip in ips), "unsafe")
            self.address = str(ips[0])
        pool = urllib3.HTTPSConnectionPool(
            self.address,
            443,
            server_hostname=self.host,
            assert_hostname=self.host,
            cert_reqs="CERT_REQUIRED",
            ca_certs=requests.certs.where(),
        )
        try:
            raw = pool.urlopen(
                "GET",
                u.path,
                redirect=False,
                retries=False,
                preload_content=False,
                headers={"Host": self.host, "User-Agent": UA, "Accept-Encoding": "identity"},
                timeout=urllib3.Timeout(connect=4, read=5),
            )
        except urllib3.exceptions.HTTPError as exc:
            raise Hold("network") from exc
        if raw.status >= 300 and raw.status < 400 and "Retry-After" not in raw.headers:
            raw.close()
            raise Hold("redirect")
        response = requests.Response()
        response.raw = raw
        response.headers = requests.structures.CaseInsensitiveDict(raw.headers)
        response.status_code = raw.status
        return response


def _links(doc, front, today):
    choices = {}
    for a in doc.select("a[href]"):
        href = a["href"]
        if not re.fullmatch(r"[a-zA-Z0-9_./:-]{1,300}", href):
            continue
        try:
            url = urljoin(front, href)
            u = urlsplit(url)
        except ValueError:
            continue
        if u.scheme == "http" and u.netloc == urlsplit(front).netloc:
            u = u._replace(scheme="https")
            url = u.geturl()
        if u.scheme != "https" or u.netloc != urlsplit(front).netloc or not PATH.fullmatch(u.path):
            continue
        if not re.search(r"\.(?:s?html?|jhtml)$", u.path, re.I):
            continue
        dates = sorted(set(DATE.findall(u.path)))
        heading = compact(a.get_text())
        if len(dates) != 1 or not 6 <= len(heading) <= 140:
            continue
        try:
            issued = date(*map(int, dates[0]))
        except ValueError:
            continue
        if today - timedelta(days=6) <= issued <= today:
            choices.setdefault((issued, url), set()).add(heading)
    return choices


def _story(doc, day, titles, result):
    heads = {compact(h.get_text()) for h in doc.select("h1")}
    require(
        len(heads & titles) == 1 and next(iter(heads & titles)) in compact(doc.title.get_text()),
        "title",
    )
    visible = compact(doc.get_text())
    require(
        day.isoformat() in visible
        or day.strftime("%Y年%m月%d日") in visible
        or day.strftime("%Y/%m/%d") in visible,
        "date_conflict",
    )
    nodes = doc.select(
        "founder-content, #ozoom, .TRS_Editor, #contentText, #articleContent, .article-content, .article_content, .articleText, .article-body, #ContentBody, #zoom, #detailContent, article"
    )
    require(nodes, "template")
    body = nodes[-1]
    require(all(node in body.parents for node in nodes[:-1]), "template")
    require(
        not body.select("img,svg,audio,video,iframe,object,table,script,style,form,p p"), "mixed"
    )
    for t in [*body.parents, body, *body.find_all()]:
        require(
            not t.has_attr("hidden")
            and t.get("aria-hidden") != "true"
            and not re.search(
                r"display\s*:\s*none|visibility\s*:\s*hidden|opacity\s*:\s*0|line-clamp",
                t.get("style", ""),
                re.I,
            ),
            "visibility",
        )
    lines = [p.get_text(strip=True) for p in body.select("p") if p.get_text(strip=True)]
    text = "\n".join(lines)
    require(compact(text) == compact(body.get_text()), "unmatched_text")
    require(len(lines) >= 2 and 240 <= len(text) < 30000, "thin")
    require(
        not invalid_text(text)
        and not re.search(
            CONTINUATION + "|转第|未完待续|下续|展开全文|阅读全文|下一页|登录后|解锁全文", visible
        ),
        "continuation",
    )
    require(re.search("[。！？][”’）】]*$", text), "ending")
    result.update(
        state="text_candidate",
        chars=len(text),
        paragraphs=len(lines),
        digest=hashlib.sha256(compact(text).encode()).hexdigest(),
    )


def check(name, today, read):
    front = targets()[name][0]
    result = {"issue": today.isoformat(), "front": front}
    started = time.monotonic()
    try:
        doc = document(read(front))
        result["opened"] = True
        require(name in compact(doc.title.get_text()), "masthead")
        choices = _links(doc, front, today)
        result["links"] = len(choices)
        require(choices, "no_stories")
        day = max(d for d, _ in choices)
        options = [url for d, url in choices if d == day]
        url = options[today.toordinal() % len(options)]
        result.update(url=url, article_date=day.isoformat())
        page = document(read(url))
        result["story_opened"] = True
        _story(page, day, choices[day, url], result)
    except Hold as exc:
        result["state"] = str(exc)
    except Exception as exc:
        result.update(state="check_error", error=type(exc).__name__)
    result["seconds"] = round(time.monotonic() - started, 2)
    return result
