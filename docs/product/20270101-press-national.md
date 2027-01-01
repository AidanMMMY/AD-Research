# 中央及行业报纸的正文边界抽查

2027-01-01 北京时间 21:26–21:28，本地低频只读抽查。与[中国新闻网等 RSS 检查](20270101-cn-wire.md)分开。直接从各报官方版面点选政治、文化、电力和住房样本，不按证券关联筛选。4 报 5 页各取一次，HTTP 200 共 5，文字结构候选 3，图文待核 2，已确认允许全文入库 0。没有写生产、留存原文、调用模型或启动回填。样本小且有意挑选，不能估计全站成功率或历史年份覆盖。

## 逐篇核验

下表字数按去空非空段拼接、含段间换行计算。首尾为段落 SHA256 前九位，供抽验定位，不作唯一键。每条版面日期与路径、报头吻合，首次上网时点均未知。

|载体及版面|文章直达|非空段 / 字符|首段 / 末段|原稿及判定|
|---|---|---:|---|---|
|[人民日报 01](https://paper.people.com.cn/rmrb/pc/layout/202701/01/node_01.html)|[元首贺电](https://paper.people.com.cn/rmrb/pc/content/202701/01/content_30201509.html)|5 / 696|b3b2b0cd8 / ae6df537e|新华社电头，尾段有明确句末，文字候选|
|人民日报 01|[致信与报道](https://paper.people.com.cn/rmrb/pc/content/202701/01/content_30201508.html)|11 / 734|3e42286b7 / 4cc258eb0|贺信与新华社报道并列，不归给单一作者，文字候选|
|[光明日报 06](https://epaper.gmw.cn/gmrb/html/layout/202701/01/node_06.html)|[人物回忆](https://epaper.gmw.cn/gmrb/html/content/202701/01/content_34409.html)|21 / 2980|4a4d0ca5f / 6b71b0df2|秋石署名，正文终句后另有作者介绍，文字候选|
|[中国能源报 03](https://paper.people.com.cn/zgnyb/pc/layout/202612/28/node_03.html)|[电力年度回顾](https://paper.people.com.cn/zgnyb/pc/content/202612/28/content_30201193.html)|34 / 3272|4da271538 / 0337306da|林水静，正文内有图片，图文关系待核|
|[中国城市报 02](https://paper.people.com.cn/zgcsb/pc/layout/202612/28/node_02.html)|[住房政策观察](https://paper.people.com.cn/zgcsb/pc/content/202612/28/content_30200274.html)|36 / 3496|a32a55fe6 / 41193a0fc|邢灿，正文外另有图片说明，单独抽正文可能损失信息|

四篇人民网报系样本均有隐藏副本和可见稿体，网页 publishdate 都是 2013-07-17，与纸面及路径不符。只检查可见模板的 #ozoom 区域，保留日期冲突标记。光明日报独立用 .m-article-main 和报头版次。两篇人民日报稿件含新华社电，不可仅据域名数量认定独立取证，也不能仅凭电头合并不同事件。

## 复用与边界

[离线脚本](../../scripts/cn_press_national.py) 接受官方地址与已有授权 UTF-8 HTML，输出单条 JSON。依赖本地 bs4、lxml。没有网络、自动授权或正文输出。仅以明确模板、首尾标志、报头日期、字数、段数、署名提示和句尾作初筛。无法通过静态 HTML 排除外部样式遮挡、源站删节或替代纸面核验。图像未下载，不能把配图判为缺正文，也不能当成已覆盖图表。

```sh
.venv/bin/python scripts/cn_press_national.py "$OFFICIAL_URL" "$AUTHORIZED_HTML"
.venv/bin/python -B -m pytest -q scripts/test_cn_press_national.py
```

本次回放的简化记录如下，日期仅为出版日。完整指纹由脚本现场生成。

```jsonl
{"carrier":"人民日报","issue_date":"2027-01-01","id":"30201509","status":"text_candidate","reason":"manual_review","analysis_allowed":false}
{"carrier":"人民日报","issue_date":"2027-01-01","id":"30201508","status":"text_candidate","reason":"manual_review","analysis_allowed":false}
{"carrier":"光明日报","issue_date":"2027-01-01","id":"34409","status":"text_candidate","reason":"manual_review","analysis_allowed":false}
{"carrier":"中国能源报","issue_date":"2026-12-28","id":"30201193","status":"hold","reason":"visual_review","analysis_allowed":false}
{"carrier":"中国城市报","issue_date":"2026-12-28","id":"30200274","status":"hold","reason":"visual_review","analysis_allowed":false}
{"url":"https://digitalpaper.stdaily.com/http_www.kjrb.com/ywtk/html/2027-01/01/node_2.htm","status":"hold","reason":"legacy_path_http_404","analysis_allowed":false}
{"url":"https://paper.ce.cn/robots.txt","status":"hold","reason":"robots_timeout_no_article_attempt","analysis_allowed":false}
```

人民网报系各页页脚与[人民日报电子版版权说明](https://paper.people.com.cn/rmrb/html/2023-09/04/nw.D110000renmrb_20230904_1-12.htm)、[光明日报版权声明](https://epaper.gmw.cn/gmrb/html/2016-02/06/nw.D110000gmrb_20160206_7-04.htm)均需按权利方核实。光明日报样本页另有覆盖标题的使用提示。逐报确认存储、展示、分析、转载稿和历史授权后，再按年月抽样核对版面与图说。科技日报[旧首页](https://digitalpaper.stdaily.com/)指向新站，旧路径单次 404 未证明停刊。经济日报待访问规则可读再评估。本轮没有验证 2000 年档案或自动化长期权限。
