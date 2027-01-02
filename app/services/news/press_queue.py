"""First-pass validation of reviewed directory URLs. Never write news or follow redirects."""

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
from app.services.news import press_text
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


def _parser(host):
    return 3 if host in {"www.spb.gov.cn", "www.tj.gov.cn"} else 2


def pending(latest, now, limit=BATCH):
    queue = []
    for name in targets():
        receipt = latest.get(name)
        if not receipt:
            queue.append((0, name))
            continue
        state = receipt["state"]
        host = urlsplit(targets()[name][0]).hostname
        if (
            receipt.get("parser", 1) < _parser(host)
            and state in REVIEWABLE
            and host in press_text.LAYOUTS
        ):
            queue.append((-1, name))
            continue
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
            and (HOST.fullmatch(u.netloc) or u.netloc == "www.gov.uk")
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


def _postal_entry(anchor, path):
    # Postal bureau filenames are opaque, including those starting with two digits.
    # Require the dated list row and the complete title attribute on truncated links.
    match = press_text.POSTAL_PATH.fullmatch(path)
    row = anchor.parent
    if not match or row.name != "li" or len(row.select("a")) != 1:
        return None
    try:
        press_text.visible_label(row)
    except Hold:
        return None
    label = compact(anchor.text)
    title = compact(anchor.get("title", ""))
    if (
        not label
        or not title
        or title.endswith(("...", "…"))
        or not (
            label == title
            or (label.endswith("...") and len(label) >= 13 and title.startswith(label[:-3]))
        )
    ):
        return None
    stamp = compact(row.text).removeprefix(label)
    if not re.fullmatch(match[2] + r"-\d{2}", stamp):
        return None
    return (match[1], match[2], stamp[-2:]), title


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
        if u.netloc == "www.spb.gov.cn":
            entry = _postal_entry(a, u.path)
            if entry is None:
                continue
            parts, heading = entry
        else:
            dates = sorted(set(DATE.findall(u.path)))
            if len(dates) != 1:
                continue
            parts, heading = dates[0], compact(a.get_text())
        if not 6 <= len(heading) <= 140:
            continue
        try:
            issued = date(*map(int, parts))
        except ValueError:
            continue
        if today - timedelta(days=6) <= issued <= today:
            choices.setdefault((issued, url), set()).add(heading)
    return choices


def _story(doc, day, titles, result):
    press_text.extract(doc, day, titles, result)


REVIEWABLE = {"title", "thin", "template", "mixed", "video", "ending", "unmatched_text"}
MEDIA = re.compile(r"视频|图集|直播|图解|一图|海报|镜头|组图|图说|漫画|高清")


def _sample(choices, first, read, result, today):
    keys = [first]
    # One alternative only after a parsed page fails local structural checks.
    options = sorted(
        (k for k in choices if k != first and not any(MEDIA.search(t) for t in choices[k])),
        key=lambda k: (k[0] != first[0], k[0]),
        reverse=True,
    )
    if options:
        keys.append(options[0])
    for key in keys:
        day, url = key
        current = {"url": url, "article_date": day.isoformat()}
        try:
            page = document(read(url))
        except Hold:
            result.update(current)
            raise
        current["story_opened"] = True
        try:
            _story(page, day, choices[key], current)
            if (
                not today - timedelta(days=6)
                <= date.fromisoformat(current["article_date"])
                <= today
            ):
                current.pop("digest", None)
                raise Hold("date_conflict")
        except Hold as exc:
            current["state"] = str(exc)
            if key == first and len(keys) > 1 and str(exc) in REVIEWABLE:
                result["first"] = current
                continue
        result.update(current)
        return


def check(name, today, read):
    front = targets()[name][0]
    result = {
        "issue": today.isoformat(),
        "front": front,
        "parser": _parser(urlsplit(front).hostname),
    }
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
        _sample(choices, (day, url), read, result, today)
    except Hold as exc:
        result["state"] = str(exc)
    except Exception as exc:
        result.update(state="check_error", error=type(exc).__name__)
    result["seconds"] = round(time.monotonic() - started, 2)
    return result
