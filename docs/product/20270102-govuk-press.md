# 英国政府公开新闻稿，2027-01-02 北京时间 18:45–18:52

[新闻与官方通讯订阅](https://www.gov.uk/search/news-and-communications.atom)共 20 项，其中 18 个近 7 日、符合新闻路径和唯一编号约束的候选。用生产同款限定域名、固定公网地址和 TLS 校验的读取器在开发机复核入口，同样为 18 个。用受控公开页读取器抽查其中 5 篇，逐篇重放到隔离数据库。此处没有生产写入、持续供稿或整站通过率结论。英国政府不计入中国 1,464 家媒体覆盖分母。

## 如何识别正文

- 只核 GOV.UK /government/news/ 的 Whitehall 政府新闻稿。Atom 仅作发现，核对站点、路径、标题与时间。页面主发布机构、可见署名及其机构链接必须和结构化作者一致。首发时间、公开更新时间、订阅更新时间、页面结构化时间一致，页面日期按英国当地时区核对。当前只收一次发布的稿件。未对旧稿做自动改写或修订跟踪。
- 取正文区可见导语、段落、小标题、引语、列表，逐段和页面 JSON-LD 的 description、articleBody 比对，不把同页的两种表示误算作两个不同信源。不取分享区、页脚、外部附件、图片、表格或通讯录。不完整或达到既有证据长度上限时，整篇留在待核回执中，只存对应标识与原因，不截短放行。
- 依据 [GOV.UK 站点条款](https://www.gov.uk/help/terms-conditions)和[开放政府许可 v3.0](https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/)，检查许可链接，遇权利人特殊声明暂停。标注主发布单位、官方原网址和许可，保留官方内容编号、页面和正文指纹。适用声明为 Contains public sector information licensed under the Open Government Licence v3.0. 不将网站托管的第三方材料、标志、图片或下载文件视为自动授权。

## 隔离回放

| 实际页面 | 结果 |
|---|---|
| [首相府 1 月 1 日电话会谈](https://www.gov.uk/government/news/pm-call-with-president-trump-of-the-united-states-1-january-2027) | 23:06:08 UTC，5 段含导语，568 字符，正文 SHA-256 前 12 位 a09047f2d4f9，合格 |
| [财政部 1 月 1 日家庭开支政策](https://www.gov.uk/government/news/support-to-give-millions-breathing-space-comes-into-force) | 10:22:54 UTC，23 段含导语，4,122 字符，3647a8eb5cbf，合格 |
| [卫生与社会保障部 1 月 1 日控烟政策](https://www.gov.uk/government/news/historic-day-in-fight-against-harms-of-smoking) | 两份正文表示完全一致，90 段 16,965 字符。evidence_limit，现有研究证据规则对 ≥10,000 字符一律按可能截断处理。本批在写入前隔离，后续应研究真正完整长文的单独证明 |
| [交通部 1 月 1 日铁路票价](https://www.gov.uk/government/news/biggest-great-british-rail-sale-yet-4-million-half-price-tickets-on-offer) | mixed，含表格与联络栏，不能只抓散文段落 |
| [内政部 12 月 31 日移民数据](https://www.gov.uk/government/news/2026-wraps-with-the-lowest-small-boat-arrivals-in-6-years) | identity，属于 News story 且含插图，超出首批 Press release 范围 |

5 篇按每轮最多 4 个新详情重放，未抽取的 13 个候选仅在回放中跳过。连续三轮检查 4、1、0，提交并读回新增 2、0、0。两篇内容均通过现有 Python 和 SQL 证据检查，详情为 article 且正文与数据库一致。/api/v1/news/stats/sources 返回英国政府 2 篇，/api/v1/news?source=uk_gov_news 按英文结合全球观察综合或宏观筛选均为 2 篇，中文及国际栏目均为 0。综合含英国国内政策，不能据来源国认定属于国际专栏。真实用户浏览器和 ECS 调度尚待发布后另验。

## 运行及验收

- news_uk_gov_news_6h 复用现有机构采集锁、冷却和入库流程，北京时间 01、07、13、19 时 47 分 10 秒。每轮最多 4 次新详情读取，拒访等原因服从原限速和暂停。UK_GOV_NEWS_ENABLED=0 单独停用。无新模型或付费接口。
- 看 press.checked、held 逐稿原因、stop、outcomes.written 和数据库读回。按来源编号及 URL 去重，再核同一机构渠道的 GOV.UK 内容编号与完整文本指纹，避免换链接重复。URL 已知的稿件不自动重抓。自然验收另记首发时点、首次入库时点、实际合格和翻译数。
- 回归命令 `.venv/bin/pytest -q app/tests/news/test_press*.py app/tests/news/test_news.py`。仓库 211 项及隔离实页 1 项通过。测试夹具为合成页面，未将实页正文或原始快照提交仓库。
