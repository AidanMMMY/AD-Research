"""Two fixed public endpoints. No credentials, private queries or arbitrary URLs in prompts."""

import math
import os
import re
import time
from datetime import UTC, timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit
from xml.etree import ElementTree

import httpx
from redis.exceptions import RedisError

from app.core.redis_client import get_redis_client
from app.services.llm.trial import pause_seconds

BASE = "https://open.bigmodel.cn/api/paas/v4"
MODEL = "glm-4.7-flash"
PAUSE = "forum:free-glm:cooldown"


def glm_enabled():
    return (
        os.getenv("FORUM_GLM_FREE") == "1"
        and os.getenv("GLM_BASE_URL", "").rstrip("/") == BASE
        and bool(os.getenv("GLM_API_KEY"))
    )


def glm_gate():
    """No provider probes. An explicitly enabled but broken route must fail closed."""
    if os.getenv("FORUM_GLM_FREE") != "1":
        return {}
    if not glm_enabled():
        return {"state": "configuration"}
    try:
        wait = pause_seconds(get_redis_client(), PAUSE)
    except RedisError:
        wait = None
    if wait is None:
        return {"state": "unknown"}
    return {"state": "cooldown", "retry_after": wait} if wait else {}


def digest_critique(system, prompt, meta):
    """Separate explicit permission, shared free endpoint and cooldown."""
    if (
        os.getenv("REPORT_GLM_FREE") != "1"
        or os.getenv("GLM_BASE_URL", "").rstrip("/") != BASE
        or not os.getenv("GLM_API_KEY")
    ):
        meta["result"] = "configuration"
        return None
    r = get_redis_client()
    wait = pause_seconds(r, PAUSE)
    if wait != 0:
        meta.update(result="cooldown" if wait else "unknown", cooldown=wait)
        return None
    return _free_completion(system, prompt, meta, r)


def glm(system, prompt, meta):
    """No alternate route or silent downgrade. One free model, one attempt."""
    r = get_redis_client()
    if not glm_enabled():
        return None
    if gate := glm_gate():
        meta.update(result=gate["state"], cooldown=gate.get("retry_after"))
        return None
    return _free_completion(system, prompt, meta, r)


def _free_completion(system, prompt, meta, r):
    meta.update(requested=MODEL, at=int(time.time()))
    wait = 900
    try:
        result = httpx.post(
            BASE + "/chat/completions",
            headers={"Authorization": "Bearer " + os.environ["GLM_API_KEY"]},
            json={
                "model": MODEL,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": prompt},
                ],
                "thinking": {"type": "disabled"},
                "max_tokens": 2000,
            },
            timeout=60,
            follow_redirects=False,
            trust_env=False,
        )
        meta["http"] = result.status_code
        if result.status_code in (401, 403):
            wait = 86400
        retry = result.headers.get("Retry-After", "").strip()
        if retry:
            try:
                seconds = float(retry)
            except ValueError:
                try:
                    seconds = parsedate_to_datetime(retry).timestamp() - time.time()
                except (ValueError, TypeError, OverflowError):
                    seconds = 0
            if math.isfinite(seconds):
                wait = max(wait, math.ceil(seconds))
        data = result.json()
        if result.status_code != 200:
            code = str((data.get("error") or {}).get("code", ""))
            if code.isdecimal():
                meta["provider_code"] = code[:10]
            if result.status_code in (401, 403) or code == "1113":
                wait = max(wait, 86400)
            return None
        if data["model"].lower() != MODEL:
            return None
        choice, usage = data["choices"][0], data["usage"]
        meta.update(
            model=MODEL,
            input=usage["prompt_tokens"],
            output=usage["completion_tokens"],
            finish=choice.get("finish_reason"),
        )
        content = choice["message"]["content"]
        if content and meta["finish"] == "stop":
            meta["result"] = "ok"
            return content
    except (KeyError, IndexError, TypeError, AttributeError, ValueError, httpx.HTTPError):
        return None
    finally:
        meta["finished"] = int(time.time())
        if meta.get("result") != "ok":
            r.set(PAUSE, "1", ex=wait)
            meta.update(result="failed", cooldown=wait)
    return None


def headlines(term, now):
    """Return dated headlines, never visit feed links or infer article contents."""
    if os.getenv("FORUM_NEWS_SEARCH") != "1" or not re.fullmatch(r"[\w .-]{2,36}", term):
        return []
    zh = bool(re.search("[一-鿿]", term))
    locale = ("zh-TW", "TW", "TW:zh-Hant") if zh else ("en-US", "US", "US:en")
    try:
        with httpx.stream(
            "GET",
            "https://news.google.com/rss/search",
            params={"q": term, "hl": locale[0], "gl": locale[1], "ceid": locale[2]},
            follow_redirects=False,
            timeout=5,
            trust_env=False,
        ) as resp:
            if resp.status_code != 200:
                return []
            raw = bytearray()
            for piece in resp.iter_bytes(16384):
                raw.extend(piece)
                if len(raw) > 512000:
                    return []
        xml = raw.decode("utf8")
        if "<!DOCTYPE" in xml.upper() or "<!ENTITY" in xml.upper() or "\x00" in xml:
            return []
        found = []
        for item in ElementTree.fromstring(xml).findall("./channel/item"):
            title, link, source = (item.findtext(k) or "" for k in ("title", "link", "source"))
            if term.casefold() not in title.casefold() or not source or len(title) > 240:
                continue
            url = urlsplit(link)
            if (
                url.scheme != "https"
                or url.netloc != "news.google.com"
                or not url.path.startswith("/rss/articles/")
            ):
                continue
            date = parsedate_to_datetime(item.findtext("pubDate", "")).astimezone(UTC)
            if now - timedelta(days=14) <= date <= now:
                found.append(
                    {
                        "title": title,
                        "url": link,
                        "publisher": source[:80],
                        "date": date.isoformat(),
                        "accessed": now.isoformat(),
                    }
                )
            if len(found) == 3:
                break
        return found
    except (ValueError, TypeError, ElementTree.ParseError, httpx.HTTPError):
        return []
