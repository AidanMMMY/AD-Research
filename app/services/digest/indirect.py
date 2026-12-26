"""Read-only, evidence-constrained bridge from uncategorized news to a research question."""

from sqlalchemy import select

from app.models.etf import ETFInfo
from app.services.digest import review
from app.services.filing_peers import AUTO, SAMPLES, compare_company
from app.services.news._model_loader import NewsArticleSymbol
from app.services.news.evidence import trusted_link
from app.services.news.world_feeds import LINK_ONLY_SOURCES

# References are bound to versions verified by compare_company, never a ticker from a model.
BUSINESS = {
    "002594.SZ": "新能源汽车出口",
    "601633.SH": "汽车海外销售",
    "600779.SH": "白酒批发代理，年报第18页",
    "603369.SH": "白酒生产销售与经销商，年报第8、20页",
    "603589.SH": "白酒生产与销售",
}
PROPOSE = """只做待查的间接关联研究，不提供投资建议。为每条原题判断是否存在具体可验证的业务传导路径。
不要靠名称、词形、同国或一般宏观因素关联。没有明确机制时必须返回 null，不得挑最接近的公司。
只允许引用提供的企业编号，禁止从外部补企业信息。不要写证券代码、公司名称或涨跌方向。
输出 JSON，键为每条原题的编号，值为 null 或 {"issuer":"企业编号","quote":"原题中至少4个字的连续片段","path":"条件式机制","test":"核对指标及何种情况推翻"}。每项中文不超过100字。"""
VERIFY = """逐条独立质疑间接关联假设。只有原题支持前提，业务证据支持受影响环节，传导机制具体、可证伪且没有冒充直接关联才可通过。禁止按行业泛配、保证因果或给买卖建议。返回JSON对象，键为原题编号，值为 true 或 false。"""


def issuer_pool(db):
    pool = {}
    for sample in (*AUTO, *SAMPLES):
        code = sample["symbol"]
        row = db.get(ETFInfo, code)
        if (
            not row
            or row.status != "active"
            or row.instrument_type != "STOCK"
            or row.name != sample["name"]
        ):
            continue
        result = compare_company(db, sample)
        if not result.get("cells"):
            continue
        ops = result.get("operations")
        path = (
            ("https://static.cninfo.com.cn/finalpage/2026-01-05/" + ops["announcement"])
            if ops
            else result.get("url")
        )
        if not path:
            continue
        pool["C" + str(len(pool) + 1)] = {
            "name": row.name,
            "code": code,
            "url": path,
            "evidence": BUSINESS[code],
            "date": "2026-01-05" if ops else sample["date"],
        }
    return pool


def prepare(db, items):
    if not items:
        return {}, {}
    linked = set(
        db.scalars(
            select(NewsArticleSymbol.article_id).where(
                NewsArticleSymbol.article_id.in_([i["id"] for i in items]), trusted_link()
            )
        )
    )
    candidates = [
        i for i in items if i["source"] not in LINK_ONLY_SOURCES and i["id"] not in linked
    ][:12]
    return {f"N{n}": item for n, item in enumerate(candidates, 1)}, (
        issuer_pool(db) if candidates else {}
    )


def assess(news, issuers):
    result = {"sample": len(news), "issuers": len(issuers), "state": "insufficient", "items": []}
    if not issuers or not news:
        return result
    models = {}
    try:
        first = review._call(
            "report_evidence",
            PROPOSE,
            {
                "企业": {k: v["evidence"] for k, v in issuers.items()},
                "原题": {k: v["title"] for k, v in news.items()},
            },
            models,
        )
        if not isinstance(first, dict) or first.keys() != news.keys():
            raise ValueError()
        proposals = {}
        for k, v in first.items():
            if v is None:
                continue
            if (
                not isinstance(v, dict)
                or v.get("issuer") not in issuers
                or not all(
                    isinstance(v.get(f), str) and 4 <= len(v[f].strip()) <= 180
                    for f in ("quote", "path", "test")
                )
                or v["quote"] not in news[k]["title"]
            ):
                raise ValueError()
            proposals[k] = {
                "title": news[k]["title"],
                "business": issuers[v["issuer"]]["evidence"],
                "path": v["path"],
                "test": v["test"],
            }
        if proposals:
            second = review._call("report_review", VERIFY, proposals, models)
            if not isinstance(second, dict) or proposals.keys() != second.keys():
                raise ValueError()
            for k, p in proposals.items():
                if second[k] is True:
                    result["items"].append(
                        {
                            "news": news[k],
                            "issuer": issuers[first[k]["issuer"]],
                            "path": p["path"],
                            "test": p["test"],
                        }
                    )
        result.update(
            state="reviewed" if proposals else "no_candidates", models=list(models.values())
        )
    except Exception:
        result.update(state="pending", items=[])
    return result
