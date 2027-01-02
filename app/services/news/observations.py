"""Only completed, pre-cutoff scheduler runs. Never expose raw logs."""

from datetime import UTC, timedelta

from sqlalchemy import select

from app.models.etl import ETLLog

# Map each NewsArticle source to the scheduler job_id (defined in
# ``app/core/scheduler.py``). Used to look up the latest ETL log row
# for that job.
SOURCE_TO_JOB: dict[str, str] = {
    "cn_cas_yx": "news_cn_cas_yx_6h",
    "cn_cas_office": "news_cn_cas_office_6h",
    "cn_tj_gov": "news_cn_tj_gov_6h",
    "uk_gov_news": "news_uk_gov_news_6h",
    "cn_zyshgzb": "news_cn_zyshgzb_6h",
    "cn_nea": "news_nea_2h",
    "hk_isd_zh": "news_isd_releases_30m",
    "cninfo": "news_cninfo_10m",
    "sina_finance": "news_sina_5m",
    "wechat_zeping": "news_wechat_zeping_15m",
    "yahoo_finance": "news_yahoo_5m",
    "cnbc": "news_cnbc_5m",
    "sec_edgar": "news_sec_edgar_30m",
    "reddit": "news_reddit_5m",
    "xueqiu": "news_xueqiu_5m",
    "coindesk": "news_coindesk_5m",
    "wallstreetcn": "news_wallstreetcn_5m",
    "cointelegraph": "news_cointelegraph_5m",
    "cls": "news_cls_5m",
    "marketwatch": "news_marketwatch_10m",
    "zerohedge": "news_zerohedge_15m",
    "seekingalpha": "news_seekingalpha_10m",
    "ft": "news_ft_15m",
    "investing": "news_investing_15m",
    "decrypt": "news_decrypt_15m",
    "federal_reserve": "news_federal_reserve_60m",
    "ecb": "news_ecb_60m",
    "bankofengland": "news_bankofengland_60m",
    "bbc_business": "news_bbc_business_15m",
    "arxiv_qfin": "news_arxiv_qfin_360m",
}


def observations(db, end, counts, latest, previous=()):
    sources = set(previous) | set(counts) | {"cninfo", "sec_edgar", "cls", "sina_finance"}
    output = []
    for name in sorted(sources):
        status = success = None
        if name in SOURCE_TO_JOB:
            stmt = (
                select(ETLLog.status, ETLLog.end_time)
                .where(
                    ETLLog.job_name == SOURCE_TO_JOB[name],
                    ETLLog.end_time < end,
                    ETLLog.end_time >= end - timedelta(days=7),
                )
                .order_by(ETLLog.end_time.desc())
                .limit(1)
            )
            run = db.execute(stmt).first()
            status = run.status if run else None
            ok = db.execute(stmt.where(ETLLog.status == "success")).first()
            if ok:
                success = ok.end_time.isoformat()
        last = latest.get(name)
        output.append(
            {
                "name": name,
                "count": counts.get(name, 0),
                "last": last.replace(tzinfo=UTC).isoformat() if last else None,
                "status": status,
                "success": success,
            }
        )
    return sorted(output, key=lambda x: (x["count"] > 0, x["status"] != "failed", -x["count"]))
