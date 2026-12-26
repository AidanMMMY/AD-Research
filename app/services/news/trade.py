"""Keep SQL discovery and weekly original-headline selection on the same vocabulary."""

import re

from app.services.news.world_feeds import SEA_SOURCES

CHINA = r"(^|[^a-z])(china|chinese|trung quốc|tiongkok|rrt|beijing|bắc kinh)([^a-z]|$)"
TRADE = (
    r"(^|[^a-z])(investments?|invests?|investing|trade|exports?|imports?|tariffs?|factory|factories|"
    r"supply chain|tenders?|contracts?|ports?|logistics|manufacturing|đầu tư|xuất khẩu|nhập khẩu|"
    r"thương mại|thuế quan|nhà máy|chuỗi cung ứng|đấu thầu|cửa khẩu|hợp đồng|"
    r"investasi|ekspor|impor|perdagangan|tarif|pabrik|rantai pasok|tender|kontrak|pelabuhan)([^a-z]|$)"
)
REGION = (
    r"(^|[^a-z])(asean|southeast asia|đông nam á|asia tenggara|việt nam|viet ?nam(ese)?|"
    r"indonesia[n]?|jakarta|malaysia[n]?|singapore(an)?|thai(land)?|philippines|filipino|"
    r"cambodia[n]?|laos|myanmar|brunei|timor-leste|hà nội|hanoi|bangkok|kuala lumpur|"
    r"thái lan|lào|campuchia|singapura|filipina|kamboja)([^a-z]|$)"
)
# Some business desks omit their home country in directional trade headlines.
# This remains a lead. A contract or local counterparty requires separate proof.
DIRECTION = (
    r"(^|[^a-z])(exports?.{0,65}to (mainland )?china|imports?.{0,65}from (mainland )?china|"
    r"xuất khẩu.{0,55}sang trung quốc|nhập khẩu.{0,55}từ trung quốc|"
    r"ekspor.{0,55}ke tiongkok|impor.{0,55}dari tiongkok)([^a-z]|$)"
)
BUSINESS = (
    "asen_vnexpress_biz",
    "asen_malay_mail_biz",
    "asen_businesstoday_my",
    "global_vnexpress_business",
    "global_antara_biz",
)


def sea_trade(source: str, title: str) -> bool:
    lowered = title.lower()
    return bool(
        source in SEA_SOURCES
        and re.search(CHINA, lowered)
        and re.search(TRADE, lowered)
        and (re.search(REGION, lowered) or (source in BUSINESS and re.search(DIRECTION, lowered)))
    )
