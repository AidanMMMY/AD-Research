"""Reviewed annotations, bound to an edition, provider and exact original headline.

These are contextual readings. They must never enter the news corpus or its counts.
"""

from hashlib import sha256

# Publisher, title fingerprint, editorial note, external reference, reference label.
NOTES = {
    "2026-12-27": {
        ("zhm_thesun", "e550025219985dc1"): (
            "比亚迪拟与 Sime Motors 在马来西亚开展本地组装，首款车型指向 SHARK 6。观察零部件采购名单与首批下线时间，不能将车型计划当作已投产。",
            "https://thesun.my/business/local-business/byd-to-strengthen-malaysia-role-in-its-regional-growth-through-investment-in-local-assembly/",
            "The Sun · 原报道",
        ),
        ("zhm_thesun", "0a1f2d03399d1d56"): (
            "长城汽车马来西亚官网披露，居銮网点于 12 月 6 日开业，全国网络达 41 家。12 月 23 日的报道回顾了旧事件，本周不能再计一次新增。",
            "https://www.gwm.com.my/en/news-list/2026/64-release",
            "长城汽车马来西亚 · 12 月 7 日",
        ),
        ("jiemian", "62db067a45c05e3b"): (
            "据界面转述，比亚迪对印度商用车累计出口在 12 月 17 日突破 5,000 台。这是历史累计量，未拆出本周交付与回款。",
            "https://www.jiemian.com/article/15479041.html",
            "界面新闻 · 原报道",
        ),
        ("asen_vnexpress_biz", "ab32ab85a77d6069"): (
            "越南前 11 个月榴莲出口额约 43 亿美元，报道列出的中国市场约 41.5 亿美元。需再按鲜果与冻品拆分数量和单价。",
            "https://e.vnexpress.net/news/business/economy/durian-exports-hit-record-4-3b-with-most-going-to-china-5159832.html",
            "VnExpress · 越南出口",
        ),
        ("asen_vnexpress_biz", "dff7a153189bbddc"): (
            "报道给出的马来西亚对华增幅采用前 9 个月口径。将其与越南前 11 个月金额直接比较，无法判断两国份额变化。",
            "https://e.vnexpress.net/news/business/economy/malaysia-s-durian-exports-to-china-surge-330-but-still-fall-short-of-demand-5159175.html",
            "VnExpress · 马来西亚出口",
        ),
    }
}


BASIS = {
    "e550025219985dc1": "The Sun 报道比亚迪与 Sime Motors 计划在马来西亚本地组装，首款车型 SHARK 6，尚待落地。",
    "0a1f2d03399d1d56": "长城汽车马来西亚 2026-12-07 公告，居銮销售与售后 3S 网点 12 月 6 日开业，全国共 41 家。",
    "62db067a45c05e3b": "界面新闻转述，截至 12 月 17 日比亚迪印度商用车累计出口突破 5000 台。",
    "ab32ab85a77d6069": "VnExpress 越南榴莲出口，前 11 个月全球约 43 亿美元，其中中国市场约 41.5 亿美元。",
    "dff7a153189bbddc": "VnExpress 马来西亚对华榴莲出口使用前 9 个月增幅，越南报道为前 11 个月金额。",
}


def annotation(week, source, title):
    key = (source, sha256(title.encode()).hexdigest()[:16])
    note = NOTES.get(week, {}).get(key)
    if note:
        return {"basis": BASIS[key[1]], "text": note[0], "url": note[1], "label": note[2]}
    return None
