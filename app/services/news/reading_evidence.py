"""Fail closed for analysis, retain the original article for discovery and repair."""

import hashlib
import sqlite3

from sqlalchemy import String, and_, event, func, or_
from sqlalchemy.engine import Engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql.functions import FunctionElement

from app.services.news.acceptance import CONTINUATION, RANKING, VERSION, admitted, classify
from app.services.news.translation_input import YONHAP_SOURCES
from app.services.news.world_feeds import LINK_ONLY_SOURCES

WIRE = ("cls", "wallstreetcn")
ARTICLES = ("page", "source_text")
BINDINGS = ("rating_input_sha256", "summary_input_sha256")


def fingerprint(value):
    return hashlib.sha256(value.encode()).hexdigest() if value else None


@event.listens_for(Engine, "connect")
def _sqlite_digest(connection, _record):
    if isinstance(connection, sqlite3.Connection):
        connection.create_function("news_sha256", 1, fingerprint, deterministic=True)


class _Digest(FunctionElement):
    type = String()
    inherit_cache = True


@compiles(_Digest, "postgresql")
def _digest_pg(element, compiler, **kw):
    value = compiler.process(next(iter(element.clauses)), **kw)
    return f"encode(sha256(convert_to({value}, 'UTF8')), 'hex')"


@compiles(_Digest)
def _digest_default(element, compiler, **kw):
    return f"news_sha256({compiler.process(next(iter(element.clauses)), **kw)})"


def receipt(row):
    meta = row.engagement if isinstance(row.engagement, dict) else {}
    value = meta.get("reading_check")
    return value if isinstance(value, dict) else {}


def reason(row):
    """Return a bounded code only. Never expose the raw receipt or analysis binding."""
    check = receipt(row)
    if row.duplicate_of is not None:
        return "duplicate"
    if row.source in YONHAP_SOURCES or check.get("ai_restricted"):
        return "ai_restricted"
    code = classify(row)
    if code not in (*ARTICLES, "flash"):
        failure = check.get("result")
        if not row.full_content and failure in (
            "access_uncertain",
            "origin_denied",
            "origin_empty",
            "origin_http_error",
            "origin_network",
            "ranking_tail",
            "thin_or_junk",
            "empty_extraction",
            "paid_wall",
            "access_notice",
            "notice_only",
        ):
            return failure
        return code
    signals = check.get("signals") or {}
    if not isinstance(signals, dict) or check.get("v") != VERSION or check.get("result") != code:
        return "unverified"
    if signals.get("storage_clipped") or len(row.full_content) >= 10000:
        return "storage_clipped"
    if signals.get("selected_tier") == "llm" or signals.get("http") == 206:
        return "unverified"
    if check.get("sha256") != fingerprint(row.full_content):
        return "unverified"
    if code == "flash" and (row.source not in WIRE or row.body != row.full_content):
        # Readable standalone dispatch. Never grant admission to research or ranking.
        if (
            row.source == "jiemian"
            and check.get("stage") == "fetch"
            and signals.get("http") == 200
            and signals.get("media") == "html"
            and signals.get("direct") is True
            and signals.get("selected_tier") == "publisher_flash"
            and signals.get("section_check") == "matched"
        ):
            return "publisher_flash"
        return "unverified"
    return None


def qualifies(row):
    return reason(row) is None


def eligible(a):
    """Apply before LIMIT. Only affirmative first-party receipts can enter analysis."""
    check = a.engagement["reading_check"]
    signals = check["signals"]
    kind = check["result"].as_string()
    return and_(
        a.duplicate_of.is_(None),
        admitted(a),
        a.source.notin_(LINK_ONLY_SOURCES | YONHAP_SOURCES),
        func.coalesce(check["ai_restricted"].as_string().cast(String), "false").in_(("false", "0")),
        a.full_content.is_not(None),
        func.length(a.full_content).between(1, 9999),
        func.coalesce(a.ai_cleanup_status, "") != "failed",
        check["v"].as_string().cast(String) == str(VERSION),
        or_(
            kind.in_(ARTICLES),
            and_(kind == "flash", a.source.in_(WIRE), a.full_content == a.body),
        ),
        func.coalesce(signals["storage_clipped"].as_string().cast(String), "false").in_(
            ("false", "0")
        ),
        func.coalesce(signals["selected_tier"].as_string(), "") != "llm",
        func.coalesce(signals["http"].as_string().cast(String), "") != "206",
        ~a.full_content.regexp_match(CONTINUATION),
        or_(a.source != "jiemian", ~a.full_content.regexp_match(RANKING)),
        check["sha256"].as_string() == _Digest(a.full_content),
    )


def bound(a, field):
    return a.engagement[field].as_string() == a.engagement["reading_check"]["sha256"].as_string()


def rated(a):
    return and_(eligible(a), bound(a, "rating_input_sha256"))


def summarized(a):
    return and_(eligible(a), bound(a, "summary_input_sha256"))
