"""Reconcile a single unambiguous fiscal label without rewriting provider metadata."""

import re

from sqlalchemy import Integer, case, cast, func

from app.models.cninfo_report import CninfoReport as Report

TYPES = {
    "q1": "年?第?[一1]季度?报告",
    "q3": "年?第?[三3]季度?报告",
    "semi": "年?半年度?报告|年?半年报",
    "annual": "年年度报告|年度报告|年报",
}
YEAR = "((?:19|20)[0-9]{2})"
SKIP = "(?:19|20)[0-9]{2}.*(?:19|20)[0-9]{2}|取消|意见|提示|关于|说明|问询|英文|更正公告"


def period_year(title, kind, stored):
    if not title or kind not in TYPES:
        return stored
    name = re.sub(r"\s+", "", title)
    if re.search(SKIP, name):
        return stored
    match = re.search(YEAR + "(?:" + TYPES[kind] + ")", name)
    return int(match[1]) if match else stored


def year_expression(db):
    if db.get_bind().dialect.name == "sqlite":
        db.connection().connection.driver_connection.create_function("filing_year", 3, period_year)
        return func.filing_year(Report.announcement_title, Report.adjunct_type, Report.fiscal_year)
    title = func.regexp_replace(Report.announcement_title, "[[:space:]]", "", "g")
    return case(
        (title.regexp_match(SKIP), Report.fiscal_year),
        *(
            (
                Report.adjunct_type == kind,
                func.coalesce(
                    cast(func.substring(title, YEAR + "(?:" + rule + ")"), Integer),
                    Report.fiscal_year,
                ),
            )
            for kind, rule in TYPES.items()
        ),
        else_=Report.fiscal_year,
    )
