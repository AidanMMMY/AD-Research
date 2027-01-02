"""Open review tickets derived from persisted, bounded reading-watch samples."""

from collections import defaultdict

from app.services.news.reading_evidence import reason

ACTIONS = {
    "access_uncertain": "核对页面访问提示范围，冷却期间暂停重试",
    "ai_restricted": "来源限制分析使用，保留原文入口",
    "link_only": "核对原发入口和全文使用范围，维持仅链接",
    "origin_denied": "检查访问权限及退避回执，勿重复请求",
    "origin_empty": "核对响应类型和来源维护状态",
    "origin_http_error": "核对来源地址与 HTTP 状态",
    "origin_network": "核对网络与超时回执",
    "ranking_tail": "去掉界面新闻热门排行后核对原稿，短讯不作长文",
    "thin_or_junk": "抽查导语、正文容器及页面模板",
    "empty_extraction": "核对可见段落与解析器输出",
    "storage_clipped": "核对原件长度与入库上限",
    "truncated": "核对正文末段与继续阅读提示",
    "title_echo": "检查标题误入正文",
    "unverified": "检查正文版本、快讯类型与验收回执",
    "title_only": "核对源条目是否提供全文",
    "excerpt_only": "核对摘要字段与原站正文",
}
RESTRICTED = {"access_notice", "notice_only", "vip_preview", "paid_wall"}


def snapshot(rows, previous, at):
    """Count each ID once per sample. Keep open issues across windows without summing overlaps."""
    groups = defaultdict(set)
    valid = set()
    for row in rows:
        if row.duplicate_of is not None:
            continue
        why = reason(row)
        if why and why not in ("wire_line", "publisher_flash"):
            groups[(row.source, why)].add(row.id)
        else:
            valid.add(row.id)
    records = {}
    for item in previous.get("backlog", []):
        if item["sample_id"] not in valid and item["reason"] not in (
            "wire_line",
            "publisher_flash",
        ):
            records[(item["source"], item["reason"])] = item
    for key, ids in groups.items():
        source, code = key
        records[key] = {
            "source": source,
            "reason": code,
            "action": "核对栏目访问限制，保留隔离"
            if code in RESTRICTED
            else ACTIONS.get(code, "检查来源与正文可用性"),
            "first_seen": records.get(key, {}).get("first_seen", at),
            "last_seen": at,
            "sample_id": max(ids),
            "count": len(ids),
        }
    # The detailed per-article receipt remains available even outside the dashboard window.
    ordered = sorted(
        records.values(), key=lambda r: (r["last_seen"], r["count"], r["source"]), reverse=True
    )
    return {"backlog": ordered[:120], "backlog_overflow": max(0, len(ordered) - 120)}


def feed_failures(db, previous, result):
    """Capture transport failures with no article ID. Do not inflate article counts."""
    from datetime import datetime, timedelta

    from sqlalchemy import select

    from app.models.etl import ETLLog

    end = datetime.fromisoformat(result["at"])
    recent = db.execute(
        select(ETLLog.end_time, ETLLog.extra_data)
        .where(
            ETLLog.job_name.in_(
                [
                    f"news_{group}_{key}_60m"
                    for group, keys in (
                        ("global_rss", "abcdefghijkl"),
                        ("aicn", "abcd"),
                        ("aius", "abcdefghij"),
                    )
                    for key in keys
                ]
            ),
            ETLLog.end_time > end - timedelta(minutes=80),
            ETLLog.end_time <= end,
        )
        .order_by(ETLLog.end_time.desc())
        .limit(64)
    )
    tickets = {r["source"]: r for r in previous.get("feed_backlog", [])}
    seen = set()
    for when, data in recent:
        for source, state in ((data or {}).get("feed_outcomes") or {}).items():
            if source in seen or not isinstance(state, dict):
                continue
            status = str(state.get("status") or "")
            if status == "cooldown":
                continue
            seen.add(source)
            diag = state.get("diagnostics") or {}
            if (
                diag.get("date_conflict")
                or (not state.get("candidates") and diag.get("outside_week"))
                or status == "unverified_time"
            ):
                code, action = "unverified_time", "核对发稿时间、原链接日期与订阅更新状态"
            elif status == "timeout":
                code, action = "origin_network", ACTIONS["origin_network"]
            elif diag.get("unverified_body"):
                code, action = "unverified", "订阅源未通过正文检查，核对作者、篇幅与段尾"
            elif status == "candidates":
                tickets.pop(source, None)
                continue
            elif status in (
                "error",
                "invalid_xml",
                "unsupported_feed",
                "oversized",
            ) or status.startswith("http_"):
                code, action = "origin_http_error", "检查订阅入口与格式，遵守来源退避"
                if status in ("http_401", "http_403", "http_429", "http_451"):
                    code, action = "origin_denied", "核对订阅权限或限流，维持退避"
            else:
                continue
            at = when.isoformat(timespec="seconds")
            tickets[source] = {
                "source": source,
                "reason": code,
                "count": 0,
                "sample_id": None,
                "action": action,
                "first_seen": tickets.get(source, {}).get("first_seen", at),
                "last_seen": at,
            }
    result["feed_backlog"] = sorted(tickets.values(), key=lambda x: x["last_seen"], reverse=True)[
        :80
    ]
